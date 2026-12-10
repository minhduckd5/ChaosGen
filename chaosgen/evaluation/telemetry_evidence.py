"""Build reproducible evidence from saved numeric pod-resource captures."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Sequence

import pandas as pd
import numpy as np

from chaosgen.evaluation import cpu_throttling, http_evidence, pod_lifecycle
from chaosgen.ml.frozen_capture import capture_matrices, physical_channels, read_capture


MINUTE = 60
MAX_CAPTURES = 7
MIN_BASELINE_SAMPLES = 60
MAX_GAP_DETAILS = 20
MAX_DETAIL_MINUTES = 60
MAX_SERIES_POINTS = 240
# A reference range is p05-p95 of earlier samples. Used alone it is exceeded about one minute in ten by
# construction (87% of healthy lab service-windows flagged). The gate is built for precision:
#   - only increases count. In seven real lab days almost every unexplained flag was a memory drop or a
#     tiny blip on a flat series, and neither is a resource-stress or kill signature;
#   - the rise must be at least MATERIAL_MARGIN spreads beyond p95 and MATERIAL_FLOOR above the reference median.
# Measured over seven real days against 18 labeled faults and objective evidence (restarts, shared events,
# nearby faults), 2 h baseline: 26 flags, 24 explained, 1 unexplained (96% precision excluding the ambiguous
# bucket), 14 of 18 faults found. The old up-and-down 5% rule gave 65 flags and 19 unexplained.
MATERIAL_MARGIN = 2.0
MATERIAL_FLOOR = 0.20
# Absolute floors for signals whose healthy range is flat: a small wobble must not count as a rise. Calibrated on
# plan12 petclinic, 7 days without incidents: heap after GC at most 0.081, GC at most 1.14 runs per minute;
# Track A (-Xmx36m) held 1.0 and 3.4.
# Conntrack fill: the kernel drops new connections at 1.0; half the table is the provisional floor (not calibrated
# over clean days; S2 c50ed606 reached 1.0 on VM230 at 50 requests per second).
SIGNAL_FLOORS = {"jvm_heap_after_gc": 0.5, "jvm_gc_per_minute": 2.0, "host_conntrack_fill": 0.5}
MIN_PERSISTENCE = 2        # consecutive minutes before triage treats it as a deviation
MAX_EPISODE_SPANS = 200      # persistent episodes kept per signal for impact overlap and ranking
CHRONIC_MIN_DAYS = 2          # UTC days with user impact that make a real anomaly chronic: it recurs over time, not
                              # within one episode (a JVM warm-up that crosses the limit three times is one episode)
CORRELATED_MIN_SERVICES = 4   # and at least this many services (and half of them) deviating on one signal
UNITS = {
    "cpu_usage_system": "cores", "cpu_usage_total": "cores", "cpu_usage_user": "cores",
    "memory_usage": "bytes", "memory_working_set": "bytes",
    "rx_bytes": "bytes/second", "tx_bytes": "bytes/second",
}


def _load_windows(paths: Sequence[Path], identity: tuple[str, str] | None = None):
    if not 1 <= len(paths) <= MAX_CAPTURES:
        raise ValueError("Supply between one and seven captures per observation or baseline")
    windows = []
    for path in paths:
        capture = read_capture(path)
        provenance = capture["source_provenance"]
        if not isinstance(provenance, str) or not provenance.strip():
            raise ValueError("Capture source provenance is required")
        bindings = capture["bindings"]
        if not isinstance(bindings, dict) or len(bindings) > 64:
            raise ValueError("Capture must declare at most 64 service bindings")
        pods = set()
        for service, binding in bindings.items():
            keys = ("namespace", "pod", "uid", "node", "pod_cgroup_id")
            if (not service.strip() or not isinstance(binding, dict)
                    or any(not isinstance(binding.get(k), str) or not binding[k].strip() for k in keys)):
                raise ValueError("Incomplete service or pod identity in capture")
            if binding["pod"] in pods:
                raise ValueError("A capture cannot share a pod binding between services")
            pods.add(binding["pod"])
        data = capture_matrices(capture)
        start, end = capture["analysis_start"], capture["analysis_end"]
        frames = {}
        for service, binding in bindings.items():
            key = binding["namespace"], service
            if identity is not None and key != identity:
                continue
            frame = physical_channels(data, binding, capture["support_start"], end)
            frame = frame.replace([np.inf, -np.inf], np.nan)
            # The frozen adapter labels bins by start. Evidence uses the sample endpoint.
            frame.index = frame.index.map(lambda tick: int(tick.timestamp()) + MINUTE)
            frame = frame.loc[frame.index > start]
            frame["pod_uid"] = binding["uid"]
            frames[key] = frame
        digest = hashlib.sha256(json.dumps(capture, sort_keys=True).encode()).hexdigest()
        windows.append((start, end, provenance, digest, frames))
    windows.sort(key=lambda row: row[0])
    if len({row[2] for row in windows}) != 1:
        raise ValueError("Captures must use the same telemetry source")
    if any(left[1] > right[0] for left, right in zip(windows, windows[1:])):
        raise ValueError("Capture analysis intervals must not overlap")
    return windows


def _stitch(windows, index=None):
    by_service = {}
    for _, _, _, _, frames in windows:
        for service, frame in frames.items():
            by_service.setdefault(service, []).append(frame)
    return {
        service: pd.concat(frames).reindex(index) if index is not None else pd.concat(frames)
        for service, frames in sorted(by_service.items())
    }


# Bind citations to the normalized metric series and the ordered capture contents.
def _series_id(capture_hashes: list[str], namespace: str, service: str, signal: str) -> str:
    identity = json.dumps(["pod-minute/1", capture_hashes, namespace, service, signal])
    return hashlib.sha256(identity.encode()).hexdigest()


# MODIFIED: Share detail validation and citation construction with saved-capture inspection.
def _validate_detail(signal: str, start: int, end: int) -> None:
    if signal not in UNITS:
        raise ValueError("Unsupported detail signal")
    if (any(type(tick) is not int or tick % MINUTE for tick in (start, end))
            or not 0 < end - start <= MAX_DETAIL_MINUTES * MINUTE):
        raise ValueError("Detail requires a minute-aligned window of one to 60 minutes")


def _detail_page(windows, identity: tuple[str, str], signal: str, start: int, end: int) -> dict:
    _validate_detail(signal, start, end)
    observation_start, observation_end = _observation_bounds(windows)
    if start < observation_start or end > observation_end:
        raise ValueError("Detail window must be inside the observation")
    parts = [frames[identity][signal] for _, _, _, _, frames in windows if identity in frames]
    if not parts:
        raise ValueError("Unknown namespace and service in observation")

    namespace, service = identity
    capture_hashes = [window[3] for window in windows]
    series_id = _series_id(capture_hashes, namespace, service, signal)
    samples = pd.concat(parts).reindex(range(start + MINUTE, end + 1, MINUTE))
    points = [
        {"minute_end": int(tick), "value": float(value), "evidence_id": f"{series_id}:{tick}"}
        if pd.notna(value) else {"minute_end": int(tick), "value": None, "evidence_id": None}
        for tick, value in samples.items()
    ]
    return {"schema": "chaosgen-telemetry-detail/1", "series_id": series_id,
            "namespace": namespace, "service": service, "signal": signal, "unit": UNITS[signal],
            "detail_start": start, "detail_end": end, "points": points}


def inspect_detail(observations: Sequence[Path], *, namespace: str, service: str,
                   signal: str, start: int, end: int) -> dict:
    """Return a single bounded series page on the analysis grid (start, end]."""
    _validate_detail(signal, start, end)
    if any(not isinstance(name, str) or not 1 <= len(name) <= 512 for name in (namespace, service)):
        raise ValueError("Detail requires bounded namespace and service names")
    identity = namespace, service
    return _detail_page(_load_windows(observations, identity), identity, signal, start, end)


def _runs(states: pd.Series, pod_uids: pd.Series | None = None) -> list[dict]:
    """Group adjacent nonempty states, breaking at gaps and changes of pod identity."""
    runs = []
    current = None
    previous_uid = None
    for endpoint, state in states.items():
        if not state:
            current = None
            continue
        uid = pod_uids.at[endpoint] if pod_uids is not None else None
        if (current is None or current["state"] != state or previous_uid != uid
                or endpoint != current["last_minute_end"] + MINUTE):
            current = {"state": state, "first_minute_end": int(endpoint),
                       "last_minute_end": int(endpoint), "minutes": 1}
            runs.append(current)
        else:
            current["last_minute_end"] = int(endpoint)
            current["minutes"] += 1
        previous_uid = uid
    return runs


def _extrema(valid: pd.Series) -> dict:
    if valid.empty:
        return {"minimum": None, "median": None, "peak": None}
    low, high = valid.idxmin(), valid.idxmax()
    return {
        "minimum": {"value": float(valid.at[low]), "minute_end": int(low)},
        "median": float(valid.median()),
        "peak": {"value": float(valid.at[high]), "minute_end": int(high)},
    }


def _series(samples: pd.Series) -> dict:
    """Chart series of at most MAX_SERIES_POINTS buckets, each at its last minute.

    A bucket keeps its highest sample because the gate counts increases only, so no flagged peak is
    averaged away. A bucket with no usable minute is null and draws as a gap.
    """
    step = max(1, -(-len(samples) // MAX_SERIES_POINTS))
    buckets = samples.groupby(np.arange(len(samples)) // step)
    return {"bucket_minutes": step, "aggregation": "max", "points": [
        [int(group.index[-1]), None if group.isna().all() else float(group.max())]
        for _, group in buckets
    ]}


def _compare(samples: pd.Series, history: pd.Series, pod_uids: pd.Series | None, floor: float = 0.0) -> dict:
    """floor: an absolute level below which nothing counts, for signals whose healthy history is flat zero."""
    if len(history) < MIN_BASELINE_SAMPLES:
        return {"status": "insufficient_baseline", "baseline_samples": len(history)}
    low, center, high = map(float, history.quantile([.05, .5, .95]))
    spread = high - low
    reference_high = max(high + MATERIAL_MARGIN * spread, center * (1 + MATERIAL_FLOOR) if center > 0 else high, floor)
    states = pd.Series("", index=samples.index)
    states.loc[samples > reference_high] = "above"
    runs = _runs(states, pod_uids)
    return {
        "status": "historical_reference" if samples.notna().any() else "no_observations",
        "baseline_samples": len(history), "workload_match": "unverified",
        "p05": low, "median": center, "p95": high, "constant_reference_range": low == high,
        "reference_low": None, "reference_high": reference_high, "direction": "increase_only",
        "peak_minus_p95": float(samples.max()) - high if samples.notna().any() else None,
        "outside_minutes": sum(run["minutes"] for run in runs),
        "outside_episode_count": len(runs),
        "longest_outside_episode": max(runs, key=lambda run: run["minutes"], default=None),
        # shortcut: spans past MAX_EPISODE_SPANS are not checked for impact; raise it if a week shows more.
        "persistent_episodes": [[run["first_minute_end"], run["last_minute_end"]]
                                for run in runs if run["minutes"] >= MIN_PERSISTENCE][:MAX_EPISODE_SPANS],
    }


def _observation_bounds(windows) -> tuple[int, int]:
    start, end = windows[0][0], windows[-1][1]
    if end - start > 7 * 24 * 60 * MINUTE:
        raise ValueError("Observation span exceeds seven days")
    return start, end


IMPACT_LEAD = 2 * MINUTE    # impact may start slightly before the resource run is detected
IMPACT_LAG = 5 * MINUTE     # or follow it, as in the five-minute confirmation window


def _overlapping_impact(deviations: list[dict], impact: dict) -> list[dict]:
    """Impact windows that overlap any resource deviation. Overlap in time is not attribution."""
    # A lifecycle deviation spans its first to last event; each event is checked on its own minute.
    # A resource deviation checks every persistent episode, so recurrences on other days count too.
    spans = [(t, t) for d in deviations for t in d.get("event_minutes", ())] + [
        tuple(span) for d in deviations if "event_minutes" not in d
        for span in d.get("spans") or [(d["first_minute_end"], d["last_minute_end"])]]
    return [w for w in impact["windows"] if any(
        w["first_minute_end"] <= last + IMPACT_LAG and w["last_minute_end"] >= first - IMPACT_LEAD
        for first, last in spans)]


def _triage_service(signals: dict, pod_binding: str, impact: dict | None = None,
                    lifecycle: dict | None = None) -> dict:
    """Classify numeric evidence for operator review without requiring a cluster."""
    comparable = {
        name: row for name, row in signals.items()
        if row["baseline_comparison"]["status"] == "historical_reference"
    }
    deviations, isolated = [], []
    for name, row in comparable.items():
        comparison = row["baseline_comparison"]
        if not comparison["outside_minutes"]:
            continue
        entry = {
            "signal": name,
            "outside_minutes": comparison["outside_minutes"],
            "episodes": comparison["outside_episode_count"],
            "longest_episode_minutes": comparison["longest_outside_episode"]["minutes"],
            "first_minute_end": comparison["longest_outside_episode"]["first_minute_end"],
            "last_minute_end": comparison["longest_outside_episode"]["last_minute_end"],
            "below_p05_by": max(0.0, comparison["p05"] - row["minimum"]["value"]),
            "above_p95_by": max(0.0, row["peak"]["value"] - comparison["p95"]),
            "unit": row["unit"],
            "spans": comparison.get("persistent_episodes", []),
        }
        (deviations if entry["longest_episode_minutes"] >= MIN_PERSISTENCE else isolated).append(entry)
    if lifecycle is not None:
        deviations.append(lifecycle)
    corroborating, observed_impact = [], "unknown"
    if deviations:
        verdict, reason = "transient", "deviation_needs_corroboration"
        if impact is not None and impact["status"] == "evaluated":
            corroborating = _overlapping_impact(deviations, impact)
            if corroborating:
                # The gatekeeper: REAL, or CHRONIC when the impact recurred; both may lead to an experiment.
                recurring = _incident_days(_incidents(corroborating)) >= CHRONIC_MIN_DAYS
                verdict, observed_impact = ("chronic" if recurring else "real"), "observed"
                reason = "deviation_with_recurring_user_impact" if recurring else "deviation_with_user_impact"
            else:
                reason, observed_impact = "deviation_without_user_impact", "none_observed"
    elif not comparable or pod_binding != "same_pod" or any(
        (row["usable_minutes"] or row["baseline_comparison"]["status"] == "no_observations")
        and (name not in comparable or row["gap_count"])
        for name, row in signals.items()
    ):
        verdict, reason = "unknown", "incomplete_comparison"
    else:
        verdict, reason = ("noise", "isolated_excursions_only") if isolated else (
            "noise", "comparable_samples_within_range")
    return {
        "verdict": verdict,
        "reason": reason,
        "baseline_pod_binding": pod_binding,
        "workload_match": impact["workload"]["status"] if impact is not None else "unverified",
        "impact": observed_impact,
        # Eligibility only admits experiment drafting. Execution still needs operator approval.
        "experiment_eligible": verdict in ("real", "chronic"),
        "attribution": "temporal_overlap_only" if corroborating else "not_established",
        "corroborating_impact": corroborating,
        "deviations": deviations,
        "isolated_excursions": isolated,
    }


def _incidents(windows: list[dict]) -> list[tuple[int, int]]:
    """Merge overlapping impact windows, so frontend and checkout latency in one minute are one incident."""
    merged: list[list[int]] = []
    for w in sorted(windows, key=lambda w: w["first_minute_end"]):
        if merged and w["first_minute_end"] <= merged[-1][1] + MINUTE:
            merged[-1][1] = max(merged[-1][1], w["last_minute_end"])
        else:
            merged.append([w["first_minute_end"], w["last_minute_end"]])
    return [tuple(span) for span in merged]


def _incident_days(incidents: list[tuple[int, int]]) -> int:
    """UTC days on which an incident started (minute ends, so the minute's own start decides the day)."""
    return len({(first - MINUTE) // 86400 for first, _ in incidents})


def _evidence_strength(row: dict) -> dict:
    """Frequency (recurrence over days, then incidents) and severity (impact, then the service's own) of an eligible row."""
    triage = row["triage"]
    incidents = _incidents(triage["corroborating_impact"])
    resource = [row["signals"][d["signal"]] for d in triage["deviations"] if d["signal"] in row["signals"]]
    ratios = [s["peak"]["value"] / s["baseline_comparison"]["reference_high"] for s in resource
              if s["peak"] and (s["baseline_comparison"].get("reference_high") or 0) > 0]
    return {
        "days": _incident_days(incidents),
        "incidents": len(incidents),
        "impact_overshoot": max(w["peak"] / w["material_limit"] for w in triage["corroborating_impact"]),
        "lifecycle_events": sum(d["episodes"] for d in triage["deviations"] if d["signal"] == "pod_lifecycle"),
        "resource_overshoot": max(ratios, default=None),
    }


def _strength_key(strength: dict) -> tuple:
    # Lexicographic: frequency before severity, and a restart or replacement before a resource-only step.
    return (strength["days"], strength["incidents"], strength["impact_overshoot"],
            strength["lifecycle_events"] > 0, strength["resource_overshoot"] or 0.0)


def _rank_eligible(services: list[dict]) -> list[dict]:
    eligible = [row for row in services if row["triage"]["experiment_eligible"]]
    for row in eligible:
        row["triage"]["evidence_strength"] = _evidence_strength(row)
    eligible.sort(key=lambda row: (tuple(-v for v in _strength_key(row["triage"]["evidence_strength"])),
                                   row["namespace"], row["service"]))
    return [{"rank": rank, "namespace": row["namespace"], "service": row["service"],
             "common_cause_suspected": row["triage"]["common_cause_suspected"],
             **row["triage"]["evidence_strength"]} for rank, row in enumerate(eligible, 1)]


def _correlated(services: list[dict]) -> dict:
    """Signals that deviate together on many services. That points at a shared cause, not one fault."""
    counts: dict[str, list[str]] = {}
    for row in services:
        for deviation in row["triage"]["deviations"]:
            counts.setdefault(deviation["signal"], []).append(row["service"])
    need = max(CORRELATED_MIN_SERVICES, (len(services) + 1) // 2)
    return {signal: {"services": sorted(names), "of": len(services)}
            for signal, names in sorted(counts.items()) if len(names) >= need}


# MODIFIED: Reuse the validated observation snapshot for report and detail evidence.
def _throttling_signal(throttling: dict, service: str, capture_hashes: list[str], namespace: str, start: int, end: int,
                       reference, dropped: Sequence[int]) -> dict:
    """The share of CPU periods throttled, judged like a resource signal but with an absolute floor. It is per
    service (any of its pods), so a replacement leaves no gap."""
    every = cpu_throttling.series(throttling, service)
    samples = every.reindex(range(start + MINUTE, end + 1, MINUTE))
    valid = samples.dropna()
    lower, upper = (reference[0][0], reference[-1][1]) if reference else (start, start)
    past = every[(every.index > lower) & (every.index <= upper)].drop(index=list(dropped), errors="ignore")
    gaps = _runs(pd.Series(np.where(samples.isna(), "unusable", ""), index=samples.index))
    daily = [{"utc_day_start": int(day), "expected_minutes": len(group), "usable_minutes": int(group.count()),
              **_extrema(group.dropna())} for day, group in samples.groupby((samples.index - MINUTE) // 86400 * 86400)]
    return {"series_id": _series_id(capture_hashes, namespace, service, cpu_throttling.SIGNAL),
            "unit": cpu_throttling.UNIT, "expected_minutes": len(samples), "usable_minutes": len(valid),
            "gap_count": len(gaps), "gaps": gaps[:MAX_GAP_DETAILS], **_extrema(valid), "daily": daily,
            "series": _series(samples), "baseline_comparison": _compare(samples, past, None, cpu_throttling.FLOOR)}


def _report_from_windows(windows, reference, impact: dict | None = None, excluded: Sequence[int] = (),
                         lifecycle: dict | None = None, units: dict | None = None,
                         resource_scope: str = "pod", experiments: Sequence[dict] = (),
                         throttling: dict | None = None) -> dict:
    # A system profile passes its own signal set; each unit is triaged on the signals it actually has.
    selected = UNITS if units is None else units
    start, end = _observation_bounds(windows)
    if lifecycle is not None and (lifecycle["provenance"] != windows[0][2] or lifecycle["end"] < end
                                  or lifecycle["start"] > (reference[0][0] if reference else start)):
        raise ValueError("Pod lifecycle evidence must share the source and cover the baseline and observation")
    if throttling is not None and (throttling["provenance"] != windows[0][2] or throttling["end"] < end
                                   or throttling["start"] > (reference[0][0] if reference else start)):
        raise ValueError("CPU throttling evidence must share the source and cover the baseline and observation")
    capture_hashes = [window[3] for window in windows]
    if reference and (reference[0][2] != windows[0][2] or reference[-1][1] > start):
        raise ValueError("Baseline must come from the same source and end before observation minutes begin")
    # Minutes the HTTP screen found unhealthy, or our own experiments touched, are not the service's normal range.
    from_runs, runs = http_evidence.screen_experiments(experiments, [(w[0], w[1]) for w in reference])
    dropped = sorted(set(excluded) | from_runs)
    history = {identity: frame.drop(index=dropped, errors="ignore") for identity, frame in _stitch(reference).items()}
    services = []
    for identity, frame in _stitch(windows, range(start + MINUTE, end + 1, MINUTE)).items():
        namespace, service = identity
        signals = {}
        historical = history.get(identity)
        bound_uid = next(iter(frame["pod_uid"].dropna()), None)
        replaced = pod_lifecycle.other_pod_minutes(lifecycle, service, bound_uid) if lifecycle else set()
        for name, unit in selected.items():
            if units is not None and name not in frame.columns:
                continue
            samples = frame[name]
            valid = samples.dropna()
            states = pd.Series(np.where(samples.isna(), "unusable", ""), index=samples.index)
            # A minute served by another pod of the service is a replacement, not missing telemetry.
            states.loc[states.index.isin(replaced) & (states == "unusable")] = "pod_replaced"
            gaps = _runs(states)
            daily = []
            for day, group in samples.groupby((samples.index - MINUTE) // 86400 * 86400):
                daily.append({"utc_day_start": int(day), "expected_minutes": len(group),
                              "usable_minutes": int(group.count()), **_extrema(group.dropna())})
            past = historical[name].dropna() if historical is not None and name in historical.columns else valid.iloc[:0]
            signals[name] = {
                "series_id": _series_id(capture_hashes, namespace, service, name),
                "unit": unit, "expected_minutes": len(samples), "usable_minutes": len(valid),
                "gap_count": len(gaps), "gaps": gaps[:MAX_GAP_DETAILS], **_extrema(valid), "daily": daily, "series": _series(samples),
                "baseline_comparison": _compare(samples, past, frame["pod_uid"], SIGNAL_FLOORS.get(name, 0.0)),
            }
        if throttling is not None and throttling["services"].get(service):
            signals[cpu_throttling.SIGNAL] = _throttling_signal(throttling, service, capture_hashes, namespace,
                                                                start, end, reference, dropped)
        observed_pods = set(frame["pod_uid"].dropna())
        # The bound UID is stamped on every captured row; only rows with samples prove the reference pod.
        columns = [name for name in selected if units is None or name in historical.columns] if historical is not None else []
        reference_pods = set(historical.loc[historical[columns].notna().any(axis=1), "pod_uid"].dropna()
                             ) if historical is not None else set()
        if len(observed_pods) == 1 and observed_pods == reference_pods:
            pod_binding = "same_pod"
        else:
            pod_binding = "different_or_unverified"
        life = pod_lifecycle.summary(lifecycle, service, start, end,
                                     (reference[0][0], reference[-1][1]) if reference else None)
        events = pod_lifecycle.events(lifecycle, service, start, end) if lifecycle else []
        services.append({"namespace": namespace, "service": service, "signals": signals, "pod_lifecycle": life,
                         "triage": _triage_service(signals, pod_binding, impact, pod_lifecycle.deviation(events))})
    correlated = _correlated(services)
    for row in services:
        row["triage"]["common_cause_suspected"] = any(
            d["signal"] in correlated for d in row["triage"]["deviations"])
    return {
        "schema": "chaosgen-telemetry-evidence/1", "source_provenance": windows[0][2],
        "resource_scope": resource_scope, "observation_start": start, "observation_end": end,
        "observation_capture_sha256": capture_hashes,
        "baseline_capture_sha256": [row[3] for row in reference],
        "baseline_experiments": {"minutes": len(from_runs), "runs": runs[:20]},
        "unavailable_inputs": ["logs", "traces"] if impact is not None and impact["status"] == "evaluated" else
        ["traffic", "latency", "errors", "logs", "traces"],
        "user_impact": impact,
        "correlated_deviations": correlated,
        "eligible_ranking": _rank_eligible(services),
        "services": services,
    }


def _impact(windows, http: dict | None, http_baseline: Sequence[dict], experiments: Sequence[dict] = ()) -> dict | None:
    if http is None:
        if http_baseline:
            raise ValueError("An HTTP baseline needs HTTP evidence for the observation")
        return None
    observation = http_evidence.load(http)
    start, end = _observation_bounds(windows)
    if observation["provenance"] != windows[0][2] or (observation["start"], observation["end"]) != (start, end):
        raise ValueError("HTTP evidence must share the capture source and observation window")
    return http_evidence.evaluate(observation, [http_evidence.load(row) for row in http_baseline],
                                  experiments=experiments)


def _excluded(http_baseline: Sequence[dict]) -> list[int]:
    return http_evidence.unhealthy_baseline_minutes([http_evidence.load(row) for row in http_baseline])


def build_report(observations: Sequence[Path], baseline: Sequence[Path] = (), *,
                 http: dict | None = None, http_baseline: Sequence[dict] = (), lifecycle: dict | None = None,
                 experiments: Sequence[dict] = (), throttling: dict | None = None) -> dict:
    windows = _load_windows(observations)
    reference = _load_windows(baseline) if baseline else []
    return _report_from_windows(windows, reference, _impact(windows, http, http_baseline, experiments),
                                _excluded(http_baseline),
                                pod_lifecycle.load(lifecycle) if lifecycle is not None else None,
                                experiments=experiments,
                                throttling=cpu_throttling.load(throttling) if throttling is not None else None)


def _audited(path: Path | None) -> list[dict]:
    from chaosgen.storage.audit import AuditStore, experiment_windows

    if path is not None and not path.is_file():
        raise ValueError(f"Audit log not found: {path}")
    return experiment_windows(AuditStore(path).iter_events())


def main(argv: Sequence[str] | None = None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", action="append", required=True, type=Path)
    parser.add_argument("--baseline", action="append", default=[], type=Path)
    parser.add_argument("--http", type=Path, help="Entry-point error, latency and traffic evidence for the observation")
    parser.add_argument("--http-baseline", action="append", default=[], type=Path,
                        help="Earlier entry-point evidence from the same source")
    parser.add_argument("--lifecycle", type=Path, help="Pod restarts and replacements covering baseline and observation")
    parser.add_argument("--audit-log", type=Path,
                        help="Audit log whose experiment runs leave the baseline (default: this machine's AIO audit log)")
    parser.add_argument("--no-audit-log", action="store_true",
                        help="Keep audited experiment minutes in the baseline, e.g. for captures from another lab")
    parser.add_argument("--detail", nargs=5, metavar=("NAMESPACE", "SERVICE", "SIGNAL", "START", "END"),
                        help="Read up to 60 minutes of one signal between UTC epoch-second bounds")
    args = parser.parse_args(argv)
    if args.audit_log and args.no_audit_log:
        parser.error("--audit-log and --no-audit-log cannot be combined")
    try:
        if args.detail is None:
            read = lambda path: json.loads(Path(path).read_bytes())
            report = build_report(args.capture, args.baseline,
                                  http=read(args.http) if args.http else None,
                                  http_baseline=[read(path) for path in args.http_baseline],
                                  lifecycle=read(args.lifecycle) if args.lifecycle else None,
                                  experiments=[] if args.no_audit_log else _audited(args.audit_log))
        else:
            if args.baseline:
                parser.error("--detail uses observation captures only")
            namespace, service, signal, start, end = args.detail
            report = inspect_detail(args.capture, namespace=namespace, service=service,
                                    signal=signal, start=int(start), end=int(end))
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.error(str(error))
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
