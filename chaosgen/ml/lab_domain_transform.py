"""Stateless lab-domain v2 source transform; no I/O, fitting or runtime activation.

Prepared source responses must already pass source/hash/identity checks. The offline
replay adapter is responsible for that boundary. Test/holdout are not replay inputs.
"""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from itertools import pairwise

import numpy as np
import pandas as pd

from chaosgen.ml.entity_corpus_features import FEATURE_COLUMNS, SIGNALS, VALUE_COLUMNS

FIELDS = (
    "__name__",
    "namespace",
    "pod",
    "node",
    "container",
    "id",
    "interface",
    "device",
    "cpu",
)
COUNTERS = {
    "cpu": ("container_cpu_usage_seconds_total",),
    "network": (
        "container_network_receive_bytes_total",
        "container_network_transmit_bytes_total",
    ),
    "memory": ("container_memory_working_set_bytes",),
}


def actual_rate(previous, current, lower):
    """A reset/gap or invalid source clock is missing, never a healthy zero."""
    pg, pv, pt = previous
    cg, cv, ct = current
    if not all(math.isfinite(x) for x in (*previous, *current)):
        return None
    if (
        abs(cg - pg - 60) > 0.001
        or pv < 0
        or cv < pv
        or ct <= pt
        or pt < lower
        or pt > pg + 0.001
        or ct > cg + 0.001
    ):
        return None
    return float(np.float32((cv - pv) / (ct - pt)))


def resource_observations(responses, segments, ownership):
    """Join clocks to exact runtime counters before strict entity aggregation."""
    samples = defaultdict(dict)
    for ref, item in responses:
        sid = ref["segment"]
        if sid not in segments:
            raise ValueError("Unregistered segment")
        for series in item["response"]["data"]["result"]:
            labels = dict(series["metric"])
            labels["__name__"] = labels.pop("source_metric")
            if (
                labels["__name__"] == "container_cpu_usage_seconds_total"
                and labels.get("cpu") != "total"
            ):
                continue
            pod = labels.get("pod")
            if pod not in ownership or ownership[pod]["deployment"] == "loadgenerator":
                continue
            identity_key = json.dumps(
                {k: labels.get(k) for k in FIELDS}, sort_keys=True
            )
            for stamp, value in series["values"]:
                key = (sid, identity_key, round(float(stamp), 3))
                numeric = float(value)
                if ref["kind"] in samples[key] and samples[key][ref["kind"]] != numeric:
                    raise ValueError("Ambiguous runtime duplicate")
                samples[key][ref["kind"]] = numeric
    runtime = defaultdict(list)
    for (sid, identity_key, stamp), values in samples.items():
        if set(values) != {"raw", "clock"}:
            raise ValueError("Missing raw or matching clock")
        runtime[(sid, identity_key)].append((stamp, values["raw"], values["clock"]))
    resource, expected = defaultdict(dict), defaultdict(set)
    for (sid, identity_key), rows in runtime.items():
        labels = json.loads(identity_key)
        metric = labels["__name__"]
        entity = ownership[labels["pod"]]["deployment"]
        signal = next(s for s, metrics in COUNTERS.items() if metric in metrics)
        expected[(sid, entity, signal)].add(identity_key)
        rows.sort()
        for index, current in enumerate(rows):
            grid, value, source = current
            lower = segments[sid]["start"]
            if signal == "memory":
                valid = math.isfinite(value) and lower <= source <= grid + 0.001
                corrected, support = (
                    (float(np.float32(value)), source) if valid else (None, None)
                )
            elif index:
                corrected = actual_rate(rows[index - 1], current, lower)
                support = rows[index - 1][2] if corrected is not None else None
            else:
                corrected, support = None, None
            resource[(sid, entity, signal, grid)][identity_key] = (corrected, support)
    return resource, expected


def correct_resource_frame(base, sid, entity, resource, expected, capacities):
    """Preserve pinned float32-per-runtime and float64 pooling/order semantics."""
    base = base.sort_values("timestamp").copy().set_index("timestamp", drop=False)
    support = pd.DataFrame(
        np.nan, index=base.index, columns=["cpu", "network", "memory", "saturation"]
    )
    usage = {
        (json.loads(i)["pod"], json.loads(i)["container"])
        for i in expected[(sid, entity, "cpu")]
    }
    for grid in base.index:
        for signal in ["cpu", "network", "memory"]:
            members = resource.get((sid, entity, signal, grid), {})
            valid = (
                members
                and set(members) == expected[(sid, entity, signal)]
                and all(v[0] is not None for v in members.values())
            )
            base.loc[grid, signal] = (
                sum(v[0] for v in members.values()) if valid else np.nan
            )
            if valid:
                support.loc[grid, signal] = min(v[1] for v in members.values())
        limits = capacities.get((sid, round(grid * 1000), entity), {})
        cpu_keys = {(p, c, "cpu") for p, c in usage}
        mem_keys = {(p, c, "memory") for p, c in usage}
        if cpu_keys and cpu_keys.issubset(limits) and mem_keys.issubset(limits):
            cp, mp = sum(limits[k] for k in cpu_keys), sum(limits[k] for k in mem_keys)
            cpu, mem = base.loc[grid, ["cpu", "memory"]]
            if cp > 0 and mp > 0 and math.isfinite(cpu) and math.isfinite(mem):
                base.loc[grid, "saturation"] = max(cpu / cp, mem / mp)
                support.loc[grid, "saturation"] = min(
                    support.loc[grid, "cpu"], support.loc[grid, "memory"]
                )
            else:
                base.loc[grid, "saturation"] = np.nan
        else:
            base.loc[grid, "saturation"] = np.nan
    return base, support


def segment_features(base, support, lower, *, evaluation_context=None):
    """Six-bin statistics remain within one approved raw segment and split."""
    if base["segment_id"].nunique() != 1 or base["entity_uid"].nunique() != 1:
        raise ValueError("One UID-bound segment required")
    if evaluation_context is None:
        if set(base["split"]) - {"train", "validation"}:
            raise ValueError("Replay permits train/validation only")
    elif evaluation_context not in ("fixture", "read_only_demo", "demo_fault") or set(
        base["split"]
    ) != {"evaluation"}:
        raise ValueError("Explicit registered evaluation context required")
    feature = rolling_features(base[list(SIGNALS)])
    for signal in support:
        earliest = support[signal].rolling(6, min_periods=3).min()
        bound = feature.index.to_series() - earliest
        valid = earliest.notna() & (bound <= 420.001) & (earliest >= lower)
        for stat in ["mean", "std", "roc", "p95"]:
            col = signal + "__" + stat
            feature.loc[~valid, col] = np.nan
            feature[col + "__missing"] = feature[col].isna().astype(float)
    feature = feature.loc[base["candidate"].astype(bool)].copy()
    for column in [
        c
        for c in base.columns
        if c not in SIGNALS and c not in ("candidate", "timestamp")
    ]:
        feature[column] = base.loc[feature.index, column]
    feature["timestamp"] = feature.index
    feature["fit_certified"] = False
    entity = base.entity.iloc[0]
    required = required_signals(entity)
    feature["retained_features_qualified"] = (
        feature[
            [
                s + "__" + stat
                for s in required
                for stat in ("mean", "std", "roc", "p95")
            ]
        ]
        .notna()
        .all(axis=1)
    )
    return feature.reset_index(drop=True)


def required_signals(entity):
    """Pinned entity projection shared with the independent raw validity gate."""
    return [
        s
        for s in SIGNALS
        if s != "disk"
        and (entity == "frontend" or s not in ("latency", "errors", "request_rate"))
        and (
            entity not in ("productcatalogservice", "redis-cart")
            or not s.startswith("log_")
        )
    ]


# MODIFIED: Extract pinned v2 numerical semantics for reuse by offline replay and serving adapters.
UNITS = dict(
    zip(
        SIGNALS,
        (
            "cores",
            "bytes",
            "bytes_per_second",
            "bytes_per_second",
            "seconds",
            "ratio",
            "requests_per_second",
            "ratio",
            "ratio",
            "lines_per_second",
            "lines_per_second",
        ),
    )
)

RESOURCE = {
    "cpu": ("container_cpu_usage_seconds_total",),
    "memory": ("container_memory_working_set_bytes",),
    "disk": ("container_fs_reads_bytes_total", "container_fs_writes_bytes_total"),
    "network": (
        "container_network_receive_bytes_total",
        "container_network_transmit_bytes_total",
    ),
}


def strict_sum(values: list[float]) -> float:
    """A missing runtime member cannot disappear into a partial deployment sum."""
    return (
        float(sum(values))
        if values and all(math.isfinite(v) for v in values)
        else math.nan
    )


def rolling_features(raw: pd.DataFrame) -> pd.DataFrame:
    if not raw.index.is_unique or not raw.index.is_monotonic_increasing:
        raise ValueError("Unique chronological raw bins required")
    if len(raw) > 1 and (not np.allclose(np.diff(raw.index), 60, rtol=0, atol=0.001)):
        raise ValueError("Rolling history cannot bridge a gap")
    columns = {}
    for signal in SIGNALS:
        values = raw[signal].astype(float)
        roll = values.rolling(6, min_periods=3)
        columns.update(
            {
                f"{signal}__mean": roll.mean(),
                f"{signal}__std": roll.std(ddof=0),
                f"{signal}__roc": values.diff().where(roll.count() >= 3),
                f"{signal}__p95": roll.quantile(0.95),
            }
        )
    frame = pd.DataFrame(columns).reindex(columns=VALUE_COLUMNS)
    mask = frame.isna().astype(float)
    mask.columns = [f"{c}__missing" for c in mask]
    return pd.concat([frame, mask], axis=1).reindex(columns=FEATURE_COLUMNS)


def pooled_segment(
    frame: pd.DataFrame,
    segment: dict,
    entities: list[str],
    capacities: dict,
    readiness: dict,
    ownership: dict,
    http: dict,
) -> dict[str, pd.DataFrame]:
    times = [
        round((segment["start"] + i * 60) * 1000) / 1000
        for i in range(round(segment["duration_seconds"] / 60))
    ]
    result = {}
    for entity in entities:
        member = frame[frame.entity == entity]
        raw = pd.DataFrame(np.nan, index=times, columns=SIGNALS)
        expected_pods = {p for p, o in ownership.items() if o["deployment"] == entity}
        usage_containers = set()
        for identity in member[
            member.metric == RESOURCE["cpu"][0]
        ].runtime_identity.unique():
            labels = json.loads(identity)
            if labels.get("container") in (None, "", "POD"):
                raise ValueError("Unnamed container in named-container CPU mapping")
            usage_containers.add((labels["pod"], labels["container"]))
        for signal, metrics in RESOURCE.items():
            grouped = member[member.metric.isin(metrics)]
            expected = set(zip(grouped.metric, grouped.runtime_identity))
            for stamp, slot in grouped.groupby("timestamp"):
                actual = set(zip(slot.metric, slot.runtime_identity))
                if (
                    actual == expected
                    and set(slot.metric) == set(metrics)
                    and (not slot.duplicated(["metric", "runtime_identity"]).any())
                ):
                    raw.loc[stamp, signal] = strict_sum(slot.value.tolist())
        for signal in ("log_volume", "log_error_rate"):
            observations = {}
            for stamp, slot in member[member.metric == signal].groupby("timestamp"):
                if len(slot) != 1:
                    raise ValueError("Ambiguous entity log aggregation")
                observations[stamp] = float(slot.value.iloc[0])
            log_stamps = np.array(sorted(observations))
            for stamp in times:
                before = np.searchsorted(log_stamps, stamp, side="right") - 1
                if before >= 0:
                    source_time = log_stamps[before]
                    if (
                        stamp - source_time < 60
                        and source_time - 60 >= segment["start"]
                    ):
                        raw.loc[stamp, signal] = observations[source_time]
        for stamp in times:
            key = (segment["id"], round(stamp * 1000), entity)
            limits = capacities.get(key, {})
            cpu_keys = {(p, c, "cpu") for p, c in usage_containers}
            mem_keys = {(p, c, "memory") for p, c in usage_containers}
            if cpu_keys and cpu_keys.issubset(limits) and mem_keys.issubset(limits):
                cpu_limit = strict_sum([limits[k] for k in cpu_keys])
                mem_limit = strict_sum([limits[k] for k in mem_keys])
                cpu, mem = raw.loc[stamp, ["cpu", "memory"]]
                if (
                    cpu_limit > 0
                    and mem_limit > 0
                    and math.isfinite(cpu)
                    and math.isfinite(mem)
                ):
                    raw.loc[stamp, "saturation"] = max(cpu / cpu_limit, mem / mem_limit)
            ready = readiness.get((round(stamp * 1000), entity), {})
            if set(ready) == expected_pods and ready:
                raw.loc[stamp, "availability"] = sum(ready.values()) / len(ready)
            if entity == "frontend":
                observation = http.get((segment["id"], round(stamp * 1000)))
                if observation:
                    for signal in ("latency", "errors", "request_rate"):
                        raw.loc[stamp, signal] = observation[signal]
        result[entity] = raw
    return result


def identity(labels: dict, *, bucket: bool = False) -> tuple:
    return tuple(
        sorted(
            (
                (k, v)
                for k, v in labels.items()
                if k != "__name__" and (not (bucket and k == "le"))
            )
        )
    )


def quantile95(buckets: dict[float, float], count: float) -> float | None:
    if (
        count <= 0
        or math.inf not in buckets
        or (not math.isclose(buckets[math.inf], count, abs_tol=1e-07, rel_tol=1e-09))
    ):
        return None
    ordered = sorted(buckets.items())
    if len(ordered) < 2 or any((b < a for (_, a), (_, b) in pairwise(ordered))):
        return None
    rank, lower_bound, lower_count = (0.95 * count, 0.0, 0.0)
    for bound, cumulative in ordered:
        if cumulative >= rank:
            if math.isinf(bound):
                return None
            if cumulative <= lower_count:
                return None
            return lower_bound + (bound - lower_bound) * (rank - lower_count) / (
                cumulative - lower_count
            )
        lower_bound, lower_count = (bound, cumulative)
    return None


def delta(
    previous: tuple | None,
    current: tuple | None,
    segment_start: float,
    segment_end: float,
) -> tuple[float | None, str, float | None]:
    if previous is None or current is None:
        return (None, "missing_adjacent_sample", None)
    old, old_time = previous
    new, new_time = current
    if (
        not all(math.isfinite(v) for v in (old, new, old_time, new_time))
        or min(old, new) < 0
    ):
        return (None, "nonfinite_or_negative", None)
    if old_time < segment_start or new_time >= segment_end or new_time <= old_time:
        return (None, "source_sample_outside_segment_or_nonincreasing", None)
    if new < old:
        return (None, "counter_reset", new_time - old_time)
    return (new - old, "accepted", new_time - old_time)


def counter_delta(
    previous: float | None, current: float | None, elapsed: float
) -> float | None:
    if (
        previous is None
        or current is None
        or (not math.isfinite(previous))
        or (not math.isfinite(current))
        or (previous < 0)
        or (current < previous)
        or (abs(elapsed - 60) > 0.001)
    ):
        return None
    return (current - previous) / elapsed


def resolve_log_error(
    error: float | None, volume: float | None, queries_succeeded: bool
) -> float | None:
    if (
        not queries_succeeded
        or volume is None
        or (not math.isfinite(volume))
        or (volume <= 0)
    ):
        return None
    if error is None:
        return 0.0
    return error if math.isfinite(error) and error >= 0 else None


def normalize_responses(responses, ownership):
    rows_by_segment = defaultdict(dict)
    labels_by_key = {}
    observations = defaultdict(dict)
    log_points = defaultdict(dict)
    duplicate_conflicts = set()
    for ref, item in responses:
        kind, segment = (ref["request"]["query_id"], ref["request"]["segment_id"])
        for series in item["response"]["data"]["result"]:
            labels = series["metric"]
            if kind.startswith("log_"):
                key = (segment, kind, labels["app"])
                for stamp, raw in series["values"]:
                    value, stamp = (float(raw), round(float(stamp), 3))
                    value = value if math.isfinite(value) else None
                    if stamp in log_points[key] and log_points[key][stamp] != value:
                        raise ValueError("Conflicting cached log observation")
                    log_points[key][stamp] = value
                continue
            if kind not in ("container_raw", "network_raw"):
                continue
            metric = labels["__name__"]
            if (
                metric == "container_cpu_usage_seconds_total"
                and labels.get("cpu") != "total"
            ):
                continue
            pod = labels.get("pod")
            if pod not in ownership:
                continue
            if ownership[pod]["matched_owner_slots"] <= 0:
                raise ValueError("Ownership proof required")
            identity = {
                k: labels.get(k)
                for k in (
                    "__name__",
                    "namespace",
                    "pod",
                    "node",
                    "container",
                    "id",
                    "interface",
                    "device",
                    "cpu",
                )
            }
            key = (segment, json.dumps(identity, sort_keys=True))
            labels_by_key[key] = identity
            for stamp, raw in series["values"]:
                value, stamp = (float(raw), round(float(stamp), 3))
                value = value if math.isfinite(value) else None
                if stamp in observations[key] and observations[key][stamp] != value:
                    duplicate_conflicts.add((key, stamp))
                observations[key][stamp] = value
    reasons, delta_rows = (Counter(), 0)
    for key, points in observations.items():
        labels = labels_by_key[key]
        previous_stamp, previous_value = (None, None)
        metric = labels["__name__"]
        counter = metric != "container_memory_working_set_bytes"
        for stamp, raw in sorted(points.items()):
            current = None if (key, stamp) in duplicate_conflicts else raw
            value = (
                counter_delta(previous_value, current, stamp - previous_stamp)
                if counter and previous_stamp is not None
                else None
                if counter
                else current
            )
            reason = "present"
            if value is None:
                reason = (
                    "counter_initial_gap_reset_or_ambiguous"
                    if counter
                    else "invalid_gauge"
                )
            if (
                counter
                and previous_value is not None
                and (current is not None)
                and (current < previous_value)
            ):
                reasons["counter_reset"] += 1
            if value is not None and abs(value) > 3.402823466e38:
                value, reason = (None, "float32_overflow")
            reasons[reason] += 1
            entity = ownership[labels["pod"]]["deployment"]
            rows_by_segment[key[0]][key[1], stamp] = {
                "segment_id": key[0],
                "timestamp": stamp,
                "entity": entity,
                "namespace": labels["namespace"],
                "metric": metric,
                "runtime_identity": key[1],
                "value": value,
                "missing": value is None,
                "reason": reason,
                "unit": "bytes"
                if not counter
                else "cores"
                if "cpu" in metric
                else "bytes_per_second",
            }
            delta_rows += 1
            previous_stamp, previous_value = (stamp, current)
    log_zeros = 0
    for key, volume_points in log_points.items():
        segment, kind, entity = key
        if kind != "log_volume":
            continue
        error_points = log_points.get((segment, "log_error_rate", entity), {})
        for stamp, volume in volume_points.items():
            error = error_points.get(stamp)
            resolved = resolve_log_error(error, volume, True)
            log_zeros += error is None and resolved == 0
            for signal, value in (("log_volume", volume), ("log_error_rate", resolved)):
                rows_by_segment[segment][signal + "/" + entity, stamp] = {
                    "segment_id": segment,
                    "timestamp": stamp,
                    "entity": entity,
                    "namespace": "default",
                    "metric": signal,
                    "runtime_identity": entity,
                    "value": value,
                    "missing": value is None,
                    "reason": "observed_stream_only"
                    if value is not None
                    else "log_support_missing",
                    "unit": "lines_per_second",
                }
    result = {}
    for segment, rows in sorted(rows_by_segment.items()):
        records = [row for _, row in sorted(rows.items())]
        frame = pd.DataFrame(records)
        frame["value"] = frame["value"].astype(np.float32)
        result[segment] = frame
    return result


def http_observations(responses, segments, source, complete):
    raw_sink = []
    groups = defaultdict(lambda: defaultdict(dict))
    duplicates = 0
    for ref, item in responses:
        for row in item["response"]["data"]["result"]:
            labels = row["metric"]
            if any((labels.get(k) != v for k, v in source["labels"].items())):
                raise ValueError("Native HTTP response label mismatch")
            key = identity(labels)
            points = groups[ref["segment_id"], ref["query_id"]][key]
            for stamp, value in row["values"]:
                slot, number = (round(stamp * 1000), float(value))
                if slot in points:
                    duplicates += 1
                    if points[slot] != number:
                        raise ValueError("Conflicting duplicated chunk point")
                points[slot] = number
    missing, status_series, elapsed_values, lags = Counter(), set(), [], []
    for segment in segments:
        sid = segment["id"]
        counts, count_times = (
            groups[sid, "count"],
            groups[sid, "count_sample_timestamp"],
        )
        buckets, bucket_times = (
            groups[sid, "buckets"],
            groups[sid, "bucket_sample_timestamp"],
        )
        bucket_by_counter = defaultdict(dict)
        for key in buckets:
            labels = dict(key)
            bound = float(labels.pop("le"))
            bucket_by_counter[tuple(sorted(labels.items()))][bound] = key
        valid = {}
        support_start = {}
        slot_count = round(segment["duration_seconds"] / 60)
        for index in range(slot_count):
            t = round((segment["start"] + index * 60) * 1000)
            previous = t - 60000
            reasons, total, errors, combined, earliest = (
                set(),
                0.0,
                0.0,
                defaultdict(float),
                math.inf,
            )
            counter_intervals = set()
            if not complete.get(t):
                reasons.add("pinned_pipeline_completeness_missing")
            if not counts:
                reasons.add("raw_count_series_missing")
            for key, points in counts.items():
                labels = dict(key)
                status_series.add(labels.get(source["http_status_label"], ""))
                times = count_times.get(key, {})
                old_pair = (
                    (points[previous], times[previous])
                    if previous in points and previous in times
                    else None
                )
                new_pair = (points[t], times[t]) if t in points and t in times else None
                if (
                    new_pair is not None
                    and new_pair[1] > t / 1000
                    or (old_pair is not None and old_pair[1] > previous / 1000)
                ):
                    reasons.add("source_sample_after_evaluation_time")
                    continue
                value, reason, elapsed = delta(
                    old_pair, new_pair, segment["start"], segment["end"]
                )
                if value is None:
                    reasons.add(reason)
                    continue
                if elapsed is not None:
                    elapsed_values.append(elapsed)
                    lags.append(t / 1000 - times[t])
                earliest = min(earliest, times[previous])
                counter_intervals.add((times[previous], times[t]))
                total += value
                if labels.get(source["http_status_label"], "").startswith("5"):
                    errors += value
                counter_buckets = bucket_by_counter.get(key, {})
                deltas = {}
                for bound, bucket_key in counter_buckets.items():
                    raw, bt = (buckets[bucket_key], bucket_times.get(bucket_key, {}))
                    before = (
                        (raw[previous], bt[previous])
                        if previous in raw and previous in bt
                        else None
                    )
                    now = (raw[t], bt[t]) if t in raw and t in bt else None
                    diff, b_reason, _ = delta(
                        before, now, segment["start"], segment["end"]
                    )
                    if diff is None:
                        reasons.add(b_reason)
                    elif (bt[previous], bt[t]) != (times[previous], times[t]):
                        reasons.add("bucket_count_source_time_mismatch")
                    else:
                        deltas[bound] = diff
                        combined[bound] += diff
                if math.inf not in deltas or not math.isclose(
                    deltas[math.inf], value, abs_tol=1e-07, rel_tol=1e-09
                ):
                    reasons.add("bucket_inf_count_mismatch")
                ordered = sorted(deltas.items())
                if any((b < a for (_, a), (_, b) in pairwise(ordered))):
                    reasons.add("nonmonotonic_bucket_delta")
            if total <= 0:
                reasons.add("no_positive_requests")
            if errors > total:
                reasons.add("error_count_exceeds_total")
            if quantile95(combined, total) is None:
                reasons.add("unsupported_histogram_quantile")
            if len(counter_intervals) != 1:
                reasons.add("counter_source_intervals_disagree")
            valid[t] = not reasons
            if raw_sink is not None:
                interval = (
                    next(iter(counter_intervals))
                    if len(counter_intervals) == 1
                    else None
                )
                raw_sink.append(
                    {
                        "segment_id": sid,
                        "timestamp": t / 1000,
                        "source_support_start": earliest
                        if math.isfinite(earliest)
                        else None,
                        "request_rate": total / (interval[1] - interval[0])
                        if not reasons
                        else None,
                        "errors": errors / total if not reasons else None,
                        "latency": quantile95(combined, total) if not reasons else None,
                        "missing_reasons": sorted(reasons),
                    }
                )
            support_start[t] = earliest
            missing.update(reasons)
    return {(r["segment_id"], round(r["timestamp"] * 1000)): r for r in raw_sink}


def capacities(responses, ownership):
    points = defaultdict(dict)
    for ref, item in responses:
        if ref["request"]["query_id"] != "capacity_raw":
            continue
        sid = ref["request"]["segment_id"]
        for row in item["response"]["data"]["result"]:
            labels = row["metric"]
            if labels.get("__name__") != "kube_pod_container_resource_limits":
                continue
            pod = labels.get("pod")
            if pod not in ownership or labels.get("namespace") != "default":
                continue
            if labels.get("uid") != ownership[pod]["binding"]["pod_uid"]:
                raise ValueError("Capacity UID mismatch")
            resource = labels["resource"]
            if labels.get("unit") != {"cpu": "core", "memory": "byte"}.get(resource):
                raise ValueError("Capacity unit mismatch")
            key_id = (pod, labels["container"], resource)
            for stamp, value in row["values"]:
                key = (sid, round(stamp * 1000), ownership[pod]["deployment"])
                numeric = float(value)
                if key_id in points[key] and points[key][key_id] != numeric:
                    raise ValueError("Conflicting capacity duplicate")
                points[key][key_id] = numeric
    return points


def readiness(supplement, ownership, allowed_slots):
    points = defaultdict(dict)
    for row in supplement["metrics"]:
        if row["query_id"] != "baseline_workload_ready":
            continue
        labels = row["labels"]
        pod = labels.get("pod")
        if pod not in ownership:
            continue
        if labels.get("uid") != ownership[pod]["binding"]["pod_uid"]:
            raise ValueError("Historical readiness UID mismatch")
        for sample in row["samples"]:
            slot = round(sample["timestamp"] * 1000)
            if slot not in allowed_slots:
                continue
            value = float(sample["value"])
            if value not in (0, 1):
                raise ValueError("Readiness is not binary")
            key = (slot, ownership[pod]["deployment"])
            if pod in points[key] and points[key][pod] != value:
                raise ValueError("Readiness duplicate conflict")
            points[key][pod] = value
    return points


def frozen_projection(frame, group, scalers):
    eligible = frame[frame.entity.isin(group["entities"])].copy()
    finite = np.isfinite(
        eligible[group["required_input_columns"]].to_numpy(dtype=np.float64)
    ).all(axis=1)
    unmasked = (
        ~eligible[group["required_missing_masks"]].astype(bool).any(axis=1).to_numpy()
    )
    matrices, metadata = ([], [])
    for entity in group["entities"]:
        part = eligible[(eligible.entity == entity) & finite & unmasked]
        for _, rows in part.groupby("entity_uid", sort=True):
            row = rows.iloc[0]
            key = json.dumps(
                [
                    str(row[k])
                    for k in ("cluster_fingerprint", "namespace", "entity_uid")
                ],
                separators=(",", ":"),
            )
            entry = scalers.get(key)
            if (
                entry is None
                or entry["entity"] != entity
                or entry["columns"] != group["ml_columns"]
            ):
                raise ValueError("Frozen scaler UID/projection mismatch")
            x = (
                rows[group["ml_columns"]].to_numpy(dtype=np.float64)
                - np.array(entry["median"])
            ) / np.array(entry["denominator"])
            if not np.isfinite(x).all():
                raise ValueError("Nonfinite frozen projection")
            matrices.append(x)
            metadata.append(rows[["entity", "entity_uid", "segment_id", "timestamp"]])
    return (np.concatenate(matrices), pd.concat(metadata, ignore_index=True))
