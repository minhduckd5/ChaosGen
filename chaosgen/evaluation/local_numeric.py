"""Opaque Eadro numeric channels for one local domain; no physical-unit claims.

This representation cannot be projected through the physical feature adapter.
No file access, inference fitting, unit conversion or counter interpretation.
"""

from __future__ import annotations

import csv
from dataclasses import asdict, dataclass
import hashlib
import io
import math
import re

import numpy as np
import pandas as pd

from chaosgen.evaluation.corpus_contract import Window
from chaosgen.evaluation.public_metric_adapters import Scope
from chaosgen.ml.feature_contract import STATS, scoped_entity_key

CHANNELS = ("cpu_usage_system", "cpu_usage_total", "cpu_usage_user", "memory_usage",
            "memory_working_set", "rx_bytes", "tx_bytes")
NATIVE_VALUE_COLUMNS = tuple(f"native__{channel}__{stat}" for channel in CHANNELS for stat in STATS)
NATIVE_COLUMNS = NATIVE_VALUE_COLUMNS + tuple(f"{c}__missing" for c in NATIVE_VALUE_COLUMNS)
DOMAIN = "eadro-tt-2022-native-v1"


@dataclass
class LocalNumericResult:
    raw: pd.DataFrame
    features: pd.DataFrame
    report: dict

    def project(self, required: tuple[str, ...]):
        if (not required or len(set(required)) != len(required)
                or set(required) - set(NATIVE_VALUE_COLUMNS)
                or tuple(self.features.columns) != NATIVE_COLUMNS):
            raise ValueError("Native values only; no physical alias or mask predictor")
        values = self.features[list(required)].astype(float)
        masks = self.features[[c + "__missing" for c in required]].to_numpy(dtype=float)
        if not np.isin(masks, [0, 1]).all():
            raise ValueError("Invalid native quality mask")
        valid = np.isfinite(values.to_numpy()).all(axis=1) & (masks == 0).all(axis=1)
        quality = pd.DataFrame({"status": np.where(valid, "SCOREABLE", "UNKNOWN"),
                                "reason": np.where(valid, "native support present", "missing native support")},
                               index=values.index)
        result = values.loc[valid].copy()
        contract = dict(self.features.attrs["feature_contract"])
        groups = {c.rsplit("__", 1)[0] for c in required}
        contract["signal_semantics"] = {k: v for k, v in contract["signal_semantics"].items() if k in groups}
        contract["units"] = {k: v for k, v in contract["units"].items() if k in groups}
        contract["projection"] = list(required)
        result.attrs["feature_contract"] = contract
        return result, quality


def rolling_native(raw: pd.DataFrame):
    """Same six-bin arithmetic on distinctly named opaque numeric channels."""
    if (tuple(raw.columns) != CHANNELS or not raw.index.is_unique
            or not raw.index.is_monotonic_increasing
            or not isinstance(raw.index, pd.DatetimeIndex) or raw.index.hasnans
            or (len(raw) > 1 and not (np.diff(raw.index.as_unit("ns").asi8) == 60 * 10**9).all())):
        raise ValueError("Complete chronological native 60-second grid required")
    columns = {}
    for channel in CHANNELS:
        values = raw[channel].astype(float).replace([np.inf, -np.inf], np.nan)
        stats = {stat: pd.Series(np.nan, index=raw.index, dtype=float) for stat in STATS}
        for _, part in values.groupby(values.isna().cumsum()):
            roll = part.rolling(6, min_periods=3)
            for stat, result in {"mean": roll.mean(), "std": roll.std(ddof=0),
                                 "roc": part.diff().where(roll.count() >= 3), "p95": roll.quantile(0.95)}.items():
                stats[stat].loc[part.index] = result
        columns.update({f"native__{channel}__{stat}": stats[stat] for stat in STATS})
    values = pd.DataFrame(columns).reindex(columns=NATIVE_VALUE_COLUMNS)
    masks = values.isna().astype(float)
    masks.columns = [c + "__missing" for c in values.columns]
    return pd.concat([values, masks], axis=1)


def _decode(payload: bytes, scope: Scope):
    if not payload or len(payload) > 2 * 2**20:
        raise ValueError("Native CSV byte budget exceeded")
    reader = csv.reader(io.StringIO(payload.decode("utf-8-sig")))
    if next(reader, None) != ["timestamp", *CHANNELS]:
        raise ValueError("Native header differs from predeclared exported schema")
    timestamps, values, malformed, duplicates = [], [], 0, 0
    previous = None
    for count, row in enumerate(reader, 1):
        if count > 10000 or len(row) != 8:
            raise ValueError("Native CSV row/width budget exceeded")
        tick = float(row[0])
        if not math.isfinite(tick) or tick % 1:
            raise ValueError("Native stored timestamps must be finite integer seconds")
        parsed = []
        for value in row[1:]:
            try:
                numeric = float(value)
            except ValueError:
                numeric = float("nan")
            if not math.isfinite(numeric):
                numeric = float("nan")
                malformed += 1
            parsed.append(numeric)
        if previous is not None and tick <= previous:
            if tick != previous or not np.array_equal(parsed, values[-1], equal_nan=True):
                raise ValueError("Conflicting duplicate or nonchronological native timestamp")
            duplicates += 1
            continue
        timestamps.append(tick)
        values.append(parsed)
        previous = tick
    if not timestamps:
        raise ValueError("Empty native metric input")
    frame = pd.DataFrame(values, index=pd.to_datetime(timestamps, unit="s", utc=True), columns=CHANNELS)
    in_scope = frame.loc[(frame.index >= pd.to_datetime(scope.start, unit="s", utc=True))
                         & (frame.index < pd.to_datetime(scope.end, unit="s", utc=True))]
    resampler = in_scope.resample("60s")
    binned = resampler.mean().where(resampler.count() == 60)
    grid = pd.to_datetime(np.arange(scope.start, scope.end, 60), unit="s", utc=True)
    return binned.reindex(grid), {"stored_rows": len(timestamps), "malformed_cells": malformed,
        "exact_duplicates": duplicates, "missing_native_seconds": int(sum(max(0, b - a - 1)
            for a, b in zip(timestamps, timestamps[1:]))), "first_tick": timestamps[0], "last_tick": timestamps[-1]}


def assemble_local(scope: Scope, metrics: dict[str, bytes], *, local_scope: str = DOMAIN,
                   observation: Window | None = None) -> LocalNumericResult:
    if (scope.source != "eadro" or scope.application != "train_ticket" or not local_scope
            or not metrics or len(metrics) > 40 or len(metrics) * (scope.end - scope.start) / 60 > 100000
            or sum(len(p) for p in metrics.values()) > 64 * 2**20):
        raise ValueError("Bounded local Eadro TT acquisition required")
    raw_frames, feature_frames, inputs = [], [], []
    for service, payload in sorted(metrics.items()):
        if not re.fullmatch(r"ts-[a-z0-9-]+-service", service):
            raise ValueError("Explicit dataset service filename required")
        raw, quality = _decode(payload, scope)
        identity = scoped_entity_key(source=scope.source_key, namespace="eadro-dataset", kind="service", name=service)
        features = rolling_native(raw)
        for frame in (raw, features):
            frame.index.name = "timestamp"
            frame["entity"] = identity
        raw_frames.append(raw.set_index("entity", append=True))
        feature_frames.append(features.set_index("entity", append=True))
        inputs.append({"service": service, "sha256": hashlib.sha256(payload).hexdigest(), **quality})
    if sum(item["stored_rows"] for item in inputs) > 300000:
        raise ValueError("Acquisition native row budget exceeded")
    features = pd.concat(feature_frames).sort_index()
    contract = {"version": "local-native-rolling/1", "lane": "local_only_unknown", "local_scope": local_scope,
        "columns": list(NATIVE_COLUMNS), "cadence_seconds": 60, "window_samples": 6, "minimum_samples": 3,
        "reset_on_missing": True, "std_ddof": 0, "roc": "one-bin exported-value difference, not counter conversion",
        "missing": "NaN with binary quality masks", "native_seconds": 1,
        "bin_aggregation": "mean of all 60 distinct stored seconds", "unit_conversion": "none",
        "units": {"native__" + channel: "unknown_local_exported_unit" for channel in CHANNELS},
        "signal_semantics": {"native__" + channel: {"exported_column": channel,
            "meaning": "opaque exported local numeric observation", "unit": "unknown_local_exported_unit"}
            for channel in CHANNELS}}
    features.attrs["feature_contract"] = contract
    observed_start = min(item["first_tick"] for item in inputs)
    observed_end = min(item["last_tick"] + 1 for item in inputs)
    if observation:
        if any(abs(item["first_tick"] - observation.start) > 60
               or abs(item["last_tick"] + 1 - observation.end) > 60 for item in inputs):
            raise ValueError("Metric clocks do not match acquisition label bounds")
        observed_start = max(observed_start, observation.start)
        observed_end = min(observed_end, observation.end)
    return LocalNumericResult(pd.concat(raw_frames).sort_index(), features,
        {"schema": "eadro-local-native/1", "scope": asdict(scope), "local_scope": local_scope,
         "lane": "local_only_unknown", "inputs": inputs, "observation_start_seconds": observed_start,
         "observation_end_seconds": observed_end, "physical_units_verified": False,
         "shared_training_transfer_or_calibration_allowed": False})
