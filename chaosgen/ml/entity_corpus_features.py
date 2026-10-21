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
from chaosgen.ml.feature_contract import (
    SIGNALS, STATS, VALUE_COLUMNS, FEATURE_COLUMNS, FeatureContract, scoped_entity_key,
    rolling_feature_frame,
)


# --- START MODIFICATION ---
# Corpus transformation is stateless: no scaler, imputer or estimator fitting.
CONTRACT_VERSION = "entity-corpus-v2/3"


@dataclass(frozen=True)
class SignalMapping:
    signal: str
    unit: str
    multiplier: float = 1.0
    temporality: str = "gauge"

    def __post_init__(self):
        if self.signal not in SIGNALS or not self.unit or not math.isfinite(self.multiplier) or self.multiplier <= 0:
            raise ValueError("Explicit signal, unit and positive finite multiplier required")
        if self.temporality not in {"gauge", "counter"}:
            raise ValueError("Explicit gauge or counter temporality required")


class EntityCorpusTransformer:
    def __init__(self, mapping: dict[str, SignalMapping], *, cadence_seconds: int = 60,
                 window_samples: int = 6, minimum_samples: int = 3):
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
                   "feature_contract": FeatureContract(self.cadence, self.window, self.minimum,
                                                        reset_on_missing=True).as_dict(),
                   "log_signal_contract": log_signal_contract()}
        return {**payload, "hash": hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()}

    def transform(self, dataset: TelemetryDataset) -> tuple[pd.DataFrame, dict]:
        grouped: dict[tuple[str, str], list[pd.Series]] = {}
        excluded = []
        invalid_observations = 0
        identities = {}
        for ts in dataset.metrics:
            rule = self.mapping.get(ts.metric_name)
            if rule is None:
                excluded.append({"metric": ts.metric_name, "reason": "unmapped_signal_or_unit"})
                continue
            identity = identity_from_labels(ts.labels, source=dataset.source_cluster)
            scope = {"cluster": dataset.source_fingerprint or dataset.source_cluster,
                     "namespace": identity.namespace, "kind": identity.kind.value, "name": identity.name}
            key = scoped_entity_key(source=scope["cluster"], namespace=scope["namespace"],
                                    kind=scope["kind"], name=scope["name"])
            identities[key] = scope
            valid = [(s.timestamp, s.value * rule.multiplier) for s in ts.samples
                     if math.isfinite(s.timestamp) and math.isfinite(s.value)
                     and dataset.collection_start.timestamp() <= s.timestamp <= dataset.collection_end.timestamp()]
            invalid_observations += sum(not math.isfinite(s.timestamp) or not math.isfinite(s.value)
                                        or not math.isfinite(s.value * rule.multiplier) for s in ts.samples)
            if not valid:
                continue
            times, values = zip(*valid)
            raw = pd.Series(values, index=pd.to_datetime(times, unit="s", utc=True), dtype=float)
            # Repeated timestamps count as one observation, never extra support.
            raw = raw.groupby(level=0).mean().sort_index()
            if rule.temporality == "counter":
                elapsed = raw.index.to_series().diff().dt.total_seconds()
                change = raw.diff()
                raw = (change / elapsed).where((elapsed > 0) & (elapsed <= self.cadence) & (change >= 0))
            raw = raw.resample(f"{self.cadence}s").mean()
            grouped.setdefault((key, rule.signal), []).append(raw)
        frames = []
        for entity in sorted({key[0] for key in grouped}):
            columns = {}
            for (key, signal), members in grouped.items():
                if key != entity:
                    continue
                values = pd.concat(members, axis=1).mean(axis=1)
                columns[signal] = values
            raw = pd.DataFrame(columns).reindex(columns=SIGNALS)
            raw = raw.reindex(pd.date_range(raw.index.min(), raw.index.max(), freq=f"{self.cadence}s"))
            frame = rolling_feature_frame(raw, FeatureContract(self.cadence, self.window, self.minimum,
                                                               reset_on_missing=True))
            frame["entity"] = entity
            frame.index.name = "timestamp"
            frames.append(frame.set_index("entity", append=True))
        matrix = pd.concat(frames).sort_index() if frames else pd.DataFrame(columns=FEATURE_COLUMNS)
        matrix.attrs["feature_contract"] = {
            **self.contract["feature_contract"],
            "units": {item.signal: item.unit for item in self.mapping.values()},
            "pooling": self.contract["pooling"],
        }
        return matrix, {"contract": self.contract, "excluded": excluded, "identities": identities,
                        "invalid_observations": invalid_observations,
                        "raw_logs": "require a versioned log-to-metric adapter; never silently fitted",
                        "rows": len(matrix), "training_started": False}
# --- END MODIFICATION ---
