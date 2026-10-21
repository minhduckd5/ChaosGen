"""Bounded numeric-only public testbed adapters; no training or source discovery.

RCAEval/Eadro mappings require reviewed physical semantics supplied by the caller.
Nothing imports the legacy RCAEval log parser or the generic zero-fill transformer.
"""

from __future__ import annotations

import csv
from dataclasses import asdict, dataclass
from datetime import datetime
import hashlib
import io
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from chaosgen.ml.feature_contract import (
    SIGNALS, FeatureContract, project_required_features,
    rolling_feature_frame, scoped_entity_key,
)

VERSION = "public-numeric-adapters/1"
APPLICATIONS = frozenset({"online_boutique", "train_ticket", "sock_shop", "social_network", "open5gs"})
SOURCE_APPLICATIONS = {
    "rcaeval": {"online_boutique", "train_ticket", "sock_shop"},
    "eadro": {"train_ticket", "social_network"}, "open5gs": {"open5gs"},
}
FORBIDDEN_COLUMNS = frozenset({"message", "line", "trace_id", "span_id", "password", "token",
                                "authorization", "api_key", "secret", "request_body"})
OPEN5GS_EXCLUDED = frozenset({
    "beyla_cpu_usage_rate", "beyla_memory_working_set", "open5gs_upf_session_nbr",
    "open5gs_upf_qos_flows", "open5gs_smf_session_nbr", "open5gs_gtp_node_failed",
})
# No percent-to-cores conversion without a separately established capacity contract.
UNITS = {
    ("cpu", "gauge", "cores"): ("cores", 1.0),
    ("cpu", "counter", "cpu_seconds"): ("cores", 1.0),
    ("memory", "gauge", "bytes"): ("bytes", 1.0),
    ("memory", "gauge", "MiB"): ("bytes", 1048576.0),
    ("network", "counter", "bytes"): ("bytes_per_second", 1.0),
    ("network", "gauge", "bytes_per_second"): ("bytes_per_second", 1.0),
    ("disk", "counter", "bytes"): ("bytes_per_second", 1.0),
    ("disk", "gauge", "bytes_per_second"): ("bytes_per_second", 1.0),
    ("request_rate", "counter", "requests"): ("requests_per_second", 1.0),
    ("request_rate", "gauge", "requests_per_second"): ("requests_per_second", 1.0),
    ("latency", "gauge", "seconds"): ("seconds", 1.0),
    ("latency", "gauge", "milliseconds"): ("seconds", 0.001),
    ("latency", "quantile", "seconds"): ("seconds", 1.0),
    ("latency", "quantile", "milliseconds"): ("seconds", 0.001),
    ("errors", "gauge", "ratio"): ("ratio", 1.0),
    ("availability", "gauge", "ratio"): ("ratio", 1.0),
    ("saturation", "gauge", "ratio"): ("ratio", 1.0),
}


@dataclass(frozen=True)
class Budget:
    bytes: int = 32 * 1024 * 1024
    rows: int = 250_000
    series: int = 10_000
    bins: int = 100_000
    cells: int = 1_000_000

    def __post_init__(self):
        if any(type(value) is not int or value <= 0 for value in asdict(self).values()):
            raise ValueError("Positive integer adapter budgets required")


@dataclass(frozen=True)
class Scope:
    source: str
    application: str
    run: str
    start: float
    end: float

    def __post_init__(self):
        if (self.application not in SOURCE_APPLICATIONS.get(self.source, set()) or not self.run
                or not all(math.isfinite(x) and x % 60 == 0 for x in (self.start, self.end))
                or self.end <= self.start):
            raise ValueError("Explicit source/application/run and aligned half-open window required")

    @property
    def source_key(self):
        return json.dumps([self.source, self.application, self.run], separators=(",", ":"))


@dataclass(frozen=True)
class Entity:
    namespace: str
    kind: str
    name: str

    def __post_init__(self):
        if not self.namespace or not self.name or self.kind not in {"service", "pod", "container", "node"}:
            raise ValueError("Explicit complete entity identity required")


@dataclass(frozen=True)
class MetricRule:
    signal: str
    unit: str
    temporality: str
    native_seconds: int
    evidence: str
    meaning: str
    quantile: float | None = None
    merge: str = "reject"

    def __post_init__(self):
        if ((self.signal, self.temporality, self.unit) not in UNITS or not self.evidence or not self.meaning
                or type(self.native_seconds) is not int or self.native_seconds <= 0
                or 60 % self.native_seconds or self.merge not in {"reject", "sum"}):
            raise ValueError("Reviewed units/meaning, native cadence and explicit merge policy required")
        if self.temporality == "quantile":
            if self.quantile is None or not 0 < self.quantile < 1 or self.merge != "reject":
                raise ValueError("Source quantiles cannot be pooled across series")
        elif self.quantile is not None:
            raise ValueError("Quantile only applies to a reported percentile")
        if self.merge == "sum" and self.signal not in {"cpu", "memory", "disk", "network", "request_rate"}:
            raise ValueError("Ratios and quantiles cannot be summed")

    @property
    def canonical_unit(self):
        return UNITS[self.signal, self.temporality, self.unit][0]


@dataclass
class NumericSeries:
    entity: Entity
    rule: MetricRule
    points: list[tuple[float, float]]
    identity: str


@dataclass
class AdapterResult:
    raw: pd.DataFrame
    features: pd.DataFrame
    report: dict

    def project(self, required: tuple[str, ...]):
        projected, quality = project_required_features(self.features, required)
        signals = {column.split("__")[0] for column in required}
        contract = projected.attrs["feature_contract"]
        contract["signal_semantics"] = {name: meaning for name, meaning in contract["signal_semantics"].items()
                                         if name in signals}
        return projected, quality


def _read(path: Path, sha256: str, budget: Budget, suffix: str) -> bytes:
    path = Path(path)
    if (path.suffix.lower() != suffix or any(part.lower() in {
            "logs", "loki", "traces", "jaeger", "business", "secrets", "backups"
    } for part in path.parts) or path.is_symlink()):
        raise ValueError("Only explicit numeric metric files are supported")
    if not isinstance(sha256, str) or len(sha256) != 64:
        raise ValueError("Pinned input SHA256 required")
    with path.open("rb") as stream:
        payload = stream.read(budget.bytes + 1)
    if len(payload) > budget.bytes:
        raise ValueError("Adapter byte budget exceeded")
    if hashlib.sha256(payload).hexdigest() != sha256:
        raise ValueError("Adapter input hash mismatch")
    return payload


def _timestamp(value, unit):
    if unit == "iso8601":
        try:
            stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if stamp.utcoffset() is None:
                raise ValueError("Timezone required")
            result = stamp.timestamp()
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Explicit timezone-aware timestamp required") from exc
    else:
        if unit not in {"seconds", "milliseconds", "microseconds", "nanoseconds"}:
            raise ValueError("Explicit timestamp unit required")
        try:
            result = float(value) / {"seconds": 1, "milliseconds": 1e3,
                                     "microseconds": 1e6, "nanoseconds": 1e9}[unit]
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Malformed metric timestamp") from exc
    if not math.isfinite(result):
        raise ValueError("Finite metric timestamp required")
    return result


def _number(value):
    try:
        number = float(value)
        return number if math.isfinite(number) else math.nan
    except (TypeError, ValueError, OverflowError):
        return math.nan


def _csv(payload, budget):
    reader = csv.DictReader(io.StringIO(payload.decode("utf-8-sig")))
    names = reader.fieldnames or []
    if (not names or len(names) > 128 or len(set(names)) != len(names)
            or FORBIDDEN_COLUMNS.intersection(name.lower() for name in names)):
        raise ValueError("Unique numeric/identity CSV columns required; raw logs/traces excluded")
    rows = []
    for row in reader:
        if len(rows) >= budget.rows or (len(rows) + 1) * len(names) > budget.cells:
            raise ValueError("Adapter row/cell budget exceeded")
        if None in row or any(value is None for value in row.values()):
            raise ValueError("Malformed CSV row")
        rows.append(row)
    return names, rows


def _bins(series: NumericSeries, scope: Scope):
    """Full native support per bin; no ffill, reset smoothing or quantile pooling."""
    rule = series.rule
    samples = {}
    duplicates = 0
    for stamp, value in series.points:
        if stamp in samples:
            if samples[stamp] != value and not (math.isnan(samples[stamp]) and math.isnan(value)):
                raise ValueError("Conflicting duplicate numeric observation")
            duplicates += 1
        samples[stamp] = value
    ordered = sorted(samples.items())
    times = np.asarray([row[0] for row in ordered], dtype=float)
    values = np.asarray([row[1] for row in ordered], dtype=float)
    relative_ticks = (times - times[0]) / rule.native_seconds if len(times) else times
    if len(times) and (not np.isfinite(times).all() or not np.allclose(
            relative_ticks, np.round(relative_ticks), rtol=0, atol=0.001)):
        raise ValueError("Observed timestamps do not match declared native grid")
    invalid = ~np.isfinite(values) | (values < 0)
    if rule.unit == "ratio" and rule.signal in {"errors", "availability"}:
        invalid |= values > 1
    resets = 0
    if rule.temporality == "counter" and len(values):
        delta = np.diff(values, prepend=np.nan)
        elapsed = np.diff(times, prepend=np.nan)
        resets = int((delta < 0).sum())
        invalid |= (np.r_[True, invalid[:-1]] | (delta < 0)
                    | ~np.isclose(elapsed, rule.native_seconds, rtol=0, atol=0.001))
        values = np.divide(delta, elapsed, out=np.full_like(delta, np.nan), where=elapsed > 0)
    values[invalid] = np.nan
    with np.errstate(over="ignore", invalid="ignore"):
        values *= UNITS[rule.signal, rule.temporality, rule.unit][1]
    invalid |= ~np.isfinite(values)
    values[~np.isfinite(values)] = np.nan
    in_window = (times >= scope.start) & (times < scope.end)
    native = pd.Series(values[in_window], index=pd.to_datetime(times[in_window], unit="s", utc=True))
    expected = int(60 / rule.native_seconds)
    resampled = native.resample("60s")
    result = resampled.max() if rule.temporality == "quantile" else resampled.mean()
    result = result.where(resampled.count() == expected)
    grid = pd.to_datetime(np.arange(scope.start, scope.end, 60), unit="s", utc=True)
    return result.reindex(grid), {"invalid_samples": int(invalid.sum()), "counter_resets": resets,
                                 "duplicate_samples": duplicates}


def assemble(scope: Scope, series: list[NumericSeries], *, budget: Budget = Budget(), inputs=()) -> AdapterResult:
    if (not series or len(series) > budget.series
            or len(series) * (scope.end - scope.start) / 60 > budget.bins):
        raise ValueError("Nonempty bounded series/window required")
    if sum(len(item.points) for item in series) > budget.rows:
        raise ValueError("Adapter total point budget exceeded")
    groups, semantics, quality = {}, {}, []
    identities = set()
    for item in series:
        identity = (item.entity, item.rule.signal, item.identity)
        if identity in identities:
            raise ValueError("Duplicate input series")
        identities.add(identity)
        key = scoped_entity_key(source=scope.source_key, **{
            "namespace": item.entity.namespace, "kind": item.entity.kind, "name": item.entity.name})
        binned, outcome = _bins(item, scope)
        semantic = asdict(item.rule)
        previous = semantics.setdefault(item.rule.signal, semantic)
        if previous != semantic:
            raise ValueError("Incompatible signal meanings cannot share a feature frame")
        groups.setdefault((key, item.rule.signal), []).append(binned)
        quality.append({"entity": key, "signal": item.rule.signal,
                        "series_identity": item.identity, **outcome})
    raw_frames, feature_frames = [], []
    contract = FeatureContract(reset_on_missing=True)
    for entity in sorted({key[0] for key in groups}):
        columns = {}
        for (key, signal), members in groups.items():
            if key != entity:
                continue
            if len(members) > 1 and semantics[signal]["merge"] != "sum":
                raise ValueError("Multiple source series require an explicit additive mapping")
            columns[signal] = pd.concat(members, axis=1).sum(axis=1, min_count=len(members))
        raw = pd.DataFrame(columns).reindex(columns=SIGNALS).replace([np.inf, -np.inf], np.nan)
        features = rolling_feature_frame(raw, contract)
        for frame in (raw, features):
            frame.index.name = "timestamp"
            frame["entity"] = entity
        raw_frames.append(raw.set_index("entity", append=True))
        feature_frames.append(features.set_index("entity", append=True))
    raw, features = pd.concat(raw_frames).sort_index(), pd.concat(feature_frames).sort_index()
    rules = {"version": VERSION, "cadence_seconds": 60, "native_support": "all native slots required",
             "bin_interval": "left closed, right open; labelled by start; available at start + 60s",
             "dependency_horizon_seconds": 360 + max(item.rule.native_seconds for item in series
                                                      if item.rule.temporality == "counter")
             if any(item.rule.temporality == "counter" for item in series) else 360,
             "gauge": "arithmetic mean of complete native grid", "counter": "mean valid delta/elapsed rates",
             "quantile": "maximum reported source quantile; never a pooled request percentile",
             "signals": semantics}
    # Source evidence/native scrape cadence belong in provenance, not in the
    # logical compatibility key used for cross-source projected feature frames.
    output_semantics = {item.rule.signal: {
        "meaning": item.rule.meaning, "unit": item.rule.canonical_unit,
        "bin_aggregation": "max_reported_quantile" if item.rule.temporality == "quantile" else "mean",
        "quantile": item.rule.quantile, "entity_aggregation": item.rule.merge,
    } for item in series}
    features.attrs["feature_contract"] = {**contract.as_dict(), "adapter_version": VERSION,
                                           "signal_semantics": output_semantics,
                                           "units": {item.rule.signal: item.rule.canonical_unit for item in series}}
    return AdapterResult(raw, features, {"schema": VERSION, "scope": asdict(scope), "rules": rules,
                                        "quality": quality, "inputs": list(inputs), "rows": len(features),
                                        "training_started": False, "labels_inferred": False,
                                        "mapping_status": "caller-declared; not dataset certification"})


def adapt_rcaeval(path: Path, *, sha256: str, scope: Scope,
                  mappings: dict[str, tuple[Entity, MetricRule]], time_unit: str,
                  budget: Budget = Budget()) -> AdapterResult:
    """Read only explicitly mapped metrics.json pairs; never opens logs.csv."""
    if scope.source != "rcaeval" or not mappings or Path(path).name != "metrics.json":
        raise ValueError("Explicit RCAEval metric mappings required")
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate JSON metric key")
            result[key] = value
        return result
    payload = json.loads(_read(path, sha256, budget, ".json"), object_pairs_hook=unique)
    if not isinstance(payload, dict) or len(payload) > budget.series or set(mappings) - set(payload):
        raise ValueError("Mapped RCAEval series missing or malformed")
    total = 0
    series = []
    for name, points in payload.items():
        if not isinstance(points, list):
            raise ValueError("RCAEval pair-list schema required")
        total += len(points)
        if total > budget.rows:
            raise ValueError("Adapter point budget exceeded")
        if name not in mappings:
            continue
        entity, rule = mappings[name]
        parsed = []
        for point in points:
            if not isinstance(point, list) or len(point) != 2:
                raise ValueError("RCAEval timestamp/value pairs required")
            parsed.append((_timestamp(point[0], time_unit), _number(point[1])))
        series.append(NumericSeries(entity, rule, parsed, name))
    result = assemble(scope, series, budget=budget, inputs=[{"path": str(path), "sha256": sha256}])
    result.report["unmapped_series"] = sorted(set(payload) - set(mappings))
    return result


def adapt_eadro_csv(path: Path, *, sha256: str, scope: Scope, entity: Entity,
                     timestamp_column: str, time_unit: str, mappings: dict[str, MetricRule],
                     budget: Budget = Budget()) -> AdapterResult:
    """Explicit wide metric CSV schema; no guessed time column, units or service."""
    if scope.source != "eadro" or not mappings or timestamp_column in mappings:
        raise ValueError("Explicit Eadro metric schema required")
    names, rows = _csv(_read(path, sha256, budget, ".csv"), budget)
    if set(names) != {timestamp_column, *mappings}:
        raise ValueError("Eadro metric headers do not match the declared schema")
    if len(rows) * len(mappings) > budget.rows:
        raise ValueError("Adapter total point budget exceeded before column expansion")
    series = [NumericSeries(entity, rule, [(_timestamp(row[timestamp_column], time_unit), _number(row[column]))
                                          for row in rows], column) for column, rule in mappings.items()]
    return assemble(scope, series, budget=budget, inputs=[{"path": str(path), "sha256": sha256}])


def adapt_open5gs_csv(path: Path, *, sha256: str, scope: Scope, rule: MetricRule,
                       identity_fields: tuple[str, ...], namespace: str, kind: str,
                       entity_bindings: dict[str, Entity] | None = None,
                       budget: Budget = Budget()) -> AdapterResult:
    """Documented timestamp/value/label CSV; retain every label in entity identity."""
    name = Path(path).stem
    if (scope.source != "open5gs" or name in OPEN5GS_EXCLUDED or name.startswith("monitoring_")
            or not identity_fields or len(set(identity_fields)) != len(identity_fields)):
        raise ValueError("Excluded metric or missing explicit Open5GS identity")
    names, rows = _csv(_read(path, sha256, budget, ".csv"), budget)
    if set(names) != {"timestamp", "value", *identity_fields}:
        raise ValueError("Every source label must be retained in explicit identity fields")
    grouped = {}
    for row in rows:
        labels = {field: row[field] for field in identity_fields}
        if not all(labels.values()):
            raise ValueError("Incomplete Open5GS entity identity")
        if "namespace" in labels and labels["namespace"] != namespace:
            raise ValueError("Namespace mapping mismatch")
        key = json.dumps(labels, sort_keys=True, separators=(",", ":"))
        grouped.setdefault(key, []).append((_timestamp(row["timestamp"], "seconds"), _number(row["value"])))
    if entity_bindings is not None and set(entity_bindings) != set(grouped):
        raise ValueError("Exact reviewed Open5GS entity bindings required")
    series = []
    for key, points in grouped.items():
        entity = entity_bindings[key] if entity_bindings is not None else Entity(namespace, kind, key)
        if entity.namespace != namespace or entity.kind != kind:
            raise ValueError("Entity binding changes declared namespace or kind")
        series.append(NumericSeries(entity, rule, points, name + ":" + key))
    return assemble(scope, series, budget=budget, inputs=[{"path": str(path), "sha256": sha256}])
