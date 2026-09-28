"""Explicit, missingness-preserving feature contract for pretraining corpus review."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math

import numpy as np
import pandas as pd

from chaosgen.schemas.entities import identity_from_labels
from chaosgen.schemas.telemetry import TelemetryDataset
from chaosgen.telemetry.log_signal_contract import log_signal_contract


# --- START MODIFICATION ---
# Corpus transformation is stateless: no scaler, imputer or estimator fitting.
SIGNALS = ("cpu", "memory", "disk", "network", "latency", "errors", "request_rate",
           "saturation", "availability", "log_volume", "log_error_rate")
STATS = ("mean", "std", "roc", "p95")
VALUE_COLUMNS = tuple(f"{signal}__{stat}" for signal in SIGNALS for stat in STATS)
FEATURE_COLUMNS = VALUE_COLUMNS + tuple(f"{name}__missing" for name in VALUE_COLUMNS)
CONTRACT_VERSION = "entity-corpus-v2/2"


@dataclass(frozen=True)
class SignalMapping:
    signal: str
    unit: str
    multiplier: float = 1.0

    def __post_init__(self):
        if self.signal not in SIGNALS or not self.unit or not math.isfinite(self.multiplier) or self.multiplier <= 0:
            raise ValueError("Explicit signal, unit and positive finite multiplier required")


class EntityCorpusTransformer:
    def __init__(self, mapping: dict[str, SignalMapping], *, cadence_seconds: int = 60,
                 window_samples: int = 5, minimum_samples: int = 3):
        if cadence_seconds <= 0 or not 2 <= minimum_samples <= window_samples:
            raise ValueError("Invalid feature window support")
        units: dict[str, set[str]] = {}
        for item in mapping.values():
            units.setdefault(item.signal, set()).add(item.unit)
        if any(len(values) > 1 for values in units.values()):
            raise ValueError("Incompatible units cannot be pooled in one signal")
        self.mapping = dict(mapping)
        self.cadence = cadence_seconds
        self.window = window_samples
        self.minimum = minimum_samples

    @property
    def contract(self) -> dict:
        # MODIFIED: Publish the raw dependency horizon used by reconciliation and holdout embargoes.
        payload = {"version": CONTRACT_VERSION, "layout": "entity_keyed",
                   "columns": FEATURE_COLUMNS, "cadence_seconds": self.cadence,
                   "window_samples": self.window, "minimum_samples": self.minimum,
                   "dependency_horizon_seconds": self.cadence * self.window,
                   "mapping": {name: vars(item) for name, item in sorted(self.mapping.items())},
                   "pooling": "equal-series-mean-after-unit-conversion",
                   "missing_values": "nan plus explicit mask; train-only imputer required",
                   "log_signal_contract": log_signal_contract()}
        return {**payload, "hash": hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()}

    def transform(self, dataset: TelemetryDataset) -> tuple[pd.DataFrame, dict]:
        grouped: dict[tuple[str, str], list[pd.Series]] = {}
        excluded = []
        identities = {}
        for ts in dataset.metrics:
            rule = self.mapping.get(ts.metric_name)
            if rule is None:
                excluded.append({"metric": ts.metric_name, "reason": "unmapped_signal_or_unit"})
                continue
            identity = identity_from_labels(ts.labels, source=dataset.source_cluster)
            scope = {"cluster": dataset.source_fingerprint or dataset.source_cluster,
                     "namespace": identity.namespace, "kind": identity.kind.value, "name": identity.name}
            key = json.dumps(scope, sort_keys=True)
            identities[key] = scope
            valid = [(s.timestamp, s.value * rule.multiplier) for s in ts.samples
                     if math.isfinite(s.timestamp) and math.isfinite(s.value)
                     and dataset.collection_start.timestamp() <= s.timestamp <= dataset.collection_end.timestamp()]
            if not valid:
                continue
            times, values = zip(*valid)
            raw = pd.Series(values, index=pd.to_datetime(times, unit="s", utc=True), dtype=float)
            # Repeated timestamps count as one observation, never extra support.
            raw = raw.groupby(level=0).mean().sort_index().resample(f"{self.cadence}s").mean()
            grouped.setdefault((key, rule.signal), []).append(raw)
        frames = []
        for entity in sorted({key[0] for key in grouped}):
            columns = {}
            for (key, signal), members in grouped.items():
                if key != entity:
                    continue
                values = pd.concat(members, axis=1).mean(axis=1)
                rolling = values.rolling(self.window, min_periods=self.minimum)
                stats = {"mean": rolling.mean(), "std": rolling.std(ddof=0),
                         "p95": rolling.quantile(0.95), "roc": values.diff()}
                stats["roc"] = stats["roc"].where(rolling.count() >= self.minimum)
                columns.update({f"{signal}__{stat}": series for stat, series in stats.items()})
            frame = pd.DataFrame(columns).reindex(columns=VALUE_COLUMNS)
            masks = frame.isna().astype(float)
            masks.columns = [f"{column}__missing" for column in masks.columns]
            frame = pd.concat([frame, masks], axis=1)
            frame["entity"] = entity
            frame.index.name = "timestamp"
            frames.append(frame.set_index("entity", append=True))
        matrix = pd.concat(frames).sort_index() if frames else pd.DataFrame(columns=FEATURE_COLUMNS)
        return matrix, {"contract": self.contract, "excluded": excluded, "identities": identities,
                        "raw_logs": "require a versioned log-to-metric adapter; never silently fitted",
                        "rows": len(matrix), "training_started": False}
# --- END MODIFICATION ---
