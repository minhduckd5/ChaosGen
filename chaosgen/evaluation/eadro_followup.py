"""Predeclared local-only diagnostic measurements; no file or network access."""
from __future__ import annotations

import json
import math

import numpy as np

from chaosgen.evaluation import adaptive_benchmark as benchmark

PROTOCOL_SHA256 = "28706349c05d3597cbe7ec445afdf1d89284f62ef91338a400ff2b42af8d5a6b"
TARGETS = (0.005, 0.01, 0.02, 0.05)
WINDOWS = 5000


def cutoff(scores, target):
    """Threshold-only calibration with an explicitly frozen row budget."""
    scores = np.asarray(scores, dtype=float)
    if (target not in TARGETS or scores.ndim != 1 or not len(scores)
            or not np.isfinite(scores).all()):
        raise ValueError("Finite calibration scores and a predeclared budget required")
    value = float(np.sort(scores)[len(scores) - math.floor(len(scores) * target) - 1])
    return {"value": value, "comparison": "score > threshold", "target": target,
            "rows": len(scores), "exceedances": int((scores > value).sum()),
            "observed_exceedance": float((scores > value).mean())}


def service_name(entity):
    value = json.loads(entity)
    if (not isinstance(value, dict) or value.get("namespace") != "eadro-dataset"
            or value.get("kind") != "service" or not isinstance(value.get("name"), str)):
        raise ValueError("Explicit scoped Eadro service identity required")
    return value["name"]


def matching_rows(rows, injected_service):
    identities = {r["entity"] for r in rows if service_name(r["entity"]) == injected_service}
    if len(identities) != 1:
        raise ValueError("Injected service must map to exactly one scoped entity")
    return [r for r in rows if r["entity"] in identities]


def group_incidents(events):
    """Merge exactly simultaneous confirmations; never chain adjacent minutes."""
    grouped = {}
    for event in events:
        tick = event["confirmed_at"]
        if not math.isfinite(tick) or tick % 60:
            raise ValueError("Aligned finite confirmation required")
        grouped.setdefault(tick, set()).add(event["entity"])
    return [{"confirmed_at": tick, "services": sorted(grouped[tick])}
            for tick in sorted(grouped)]


def sample_plan(start, end, injected_services, *, count=WINDOWS):
    if (not math.isfinite(start) or not math.isfinite(end) or end - start <= 300
            or not injected_services or type(count) is not int or not 1 <= count <= WINDOWS):
        raise ValueError("Observed healthy span and bounded labeled service sample required")
    rng = np.random.default_rng(42)
    onsets = rng.uniform(start, end - 300, count)
    services = rng.choice(injected_services, count)
    samples = [{"onset_seconds": float(t), "assigned_service": str(s)}
               for t, s in zip(onsets, services, strict=True)]
    return {"seed": 42, "count": count, "observed_start": start, "observed_end": end,
            "onset_distribution": "uniform continuous; full 300-second follow-up",
            "service_distribution": "empirical injected-label frequency, with replacement",
            "samples": samples, "samples_sha256": benchmark.digest(samples)}


def coincidence(rows, plan):
    """Vectorized replay of the same fully post-onset two-bin indication rule."""
    if not rows:
        return {"status": "UNAVAILABLE_NO_HEALTHY_ROWS"}
    entities = sorted({r["entity"] for r in rows})
    names = [service_name(e) for e in entities]
    if len(set(names)) != len(names):
        raise ValueError("Healthy acquisition must have one identity per service")
    ticks = np.arange(plan["observed_start"], plan["observed_end"], 60)
    positions = {float(t): i for i, t in enumerate(ticks)}
    columns = {e: i for i, e in enumerate(entities)}
    support = np.zeros((len(ticks), len(entities)), dtype=bool)
    exceeds = support.copy()
    seen = set()
    for row in rows:
        key = row["bin_start"], row["entity"]
        if key in seen or key[0] not in positions:
            raise ValueError("Unique in-scope healthy rows required")
        seen.add(key)
        i, j = positions[key[0]], columns[key[1]]
        support[i, j] = row["exceeds"] is not None
        exceeds[i, j] = row["exceeds"] is True
    onsets = np.array([s["onset_seconds"] for s in plan["samples"]])
    if not np.isfinite(onsets).all() or ((onsets < ticks[0]) | (onsets + 300 > plan["observed_end"])).any():
        raise ValueError("Pseudo-onsets must have full observed follow-up")
    requested = np.ceil(onsets[:, None] / 60) * 60 + np.arange(5)[None, :] * 60
    required = requested + 60 <= onsets[:, None] + 300
    indices = np.rint((requested - ticks[0]) / 60).astype(int)
    in_range = (indices >= 0) & (indices < len(ticks))
    safe = np.clip(indices, 0, len(ticks) - 1)
    eligible = np.all(~required | (in_range & support[safe].all(axis=2)), axis=1)
    active = exceeds[safe] & required[:, :, None] & in_range[:, :, None]
    hits = (active[:, 1:] & active[:, :-1]).any(axis=1)
    try:
        assigned = np.array([names.index(s["assigned_service"]) for s in plan["samples"]])
    except ValueError as exc:
        raise ValueError("Assigned service is absent from healthy acquisition") from exc
    denominator = int(eligible.sum())
    any_hits = int((hits.any(axis=1) & eligible).sum())
    matched_hits = int((hits[np.arange(len(hits)), assigned] & eligible).sum())
    return {"status": "AVAILABLE" if denominator else "UNAVAILABLE_INSUFFICIENT_SUPPORT",
            "sampled_windows": len(onsets), "eligible_windows": denominator,
            "unavailable_windows": len(onsets) - denominator,
            "any_service_hits": any_hits, "assigned_service_hits": matched_hits,
            "any_service_rate": any_hits / denominator if denominator else None,
            "assigned_service_rate": matched_hits / denominator if denominator else None,
            "uncertainty": "UNAVAILABLE_ONE_RECORDING_OVERLAPPING_WINDOWS"}


def _summary(metrics):
    return {**{k: v for k, v in metrics.items() if k != "events"},
            "event_count": len(metrics["events"])}


def _recall(portions, key):
    windows = [p[key]["windows"]["300"] for p in portions]
    eligible = [w for w in windows if w["status"] == "AVAILABLE"]
    hits = sum(w["detected"] for w in eligible)
    return {"detected": hits, "eligible": len(eligible), "unavailable": len(windows) - len(eligible),
            "value": hits / len(eligible) if eligible else None}


def run_followup(acquisitions, profile, recipe, manifest, original):
    """Re-use frozen evaluation scores; fit the same recipe only for calibration scores."""
    benchmark._validate(acquisitions, profile, recipe)
    if (profile.lane != "local_only_unknown" or original["lane"] != profile.lane
            or original["local_scope"] != profile.local_scope):
        raise ValueError("Follow-up is restricted to the approved native local lane")
    declarations = {i["acquisition"]: i for i in manifest["inputs"]}
    labels = {}
    injected = []
    for acq in sorted(acquisitions, key=lambda a: a.key):
        declaration = declarations[acq.scope["run"]]
        for i, fault in enumerate(declaration["labels"]["faults"], 1):
            service = declaration["exact_container_service_aliases"][fault["name"]]
            labels[acq.scope["run"] + f"/fault-{i}"] = (service, fault["start"])
            injected.append(service)
    originals = [r for r in original["results"] if r["experiment"] == "C" and r["status"] == "COMPLETE"]
    if {r["detector"] for r in originals} != {"isolation_forest", "median_iqr"}:
        raise ValueError("Both completed original local detectors required")
    healthy_parts = [p for a in originals[0]["runs"] for p in a["portions"] if p["purpose"] == "healthy"]
    if len(healthy_parts) != 1 or not healthy_parts[0]["rows"]:
        raise ValueError("Exactly one declared healthy evaluation recording required")
    healthy_rows = healthy_parts[0]["rows"]
    start = min(r["bin_start"] for r in healthy_rows)
    end = max(r["bin_start"] for r in healthy_rows) + 60
    plan = sample_plan(start, end, injected)
    fit, fit_support = benchmark._matrix(acquisitions, profile, "target_fit", "train_ticket", recipe)
    cal, cal_support = benchmark._matrix(acquisitions, profile, "target_calibration", "train_ticket", recipe)
    results = []
    for base in originals:
        detector = benchmark.fit_detector(base["detector"], fit, profile, recipe)
        if (detector.identifier != base["model_id"]
                or not np.array_equal(detector.center, base["preprocessing"]["center"])
                or not np.array_equal(detector.denominator, base["preprocessing"]["denominator"])):
            raise ValueError("Follow-up changed the predeclared fitting representation")
        calibration_scores = detector.scores(cal, local_scope=profile.local_scope)
        for target in TARGETS:
            threshold = cutoff(calibration_scores, target)
            if target == 0.02 and threshold["value"] != base["threshold"]["value"]:
                raise ValueError("Original 2% calibration parity failed")
            faults, healthy = [], None
            for run in base["runs"]:
                for part in run["portions"]:
                    rows = [{**r, "exceeds": r["score"] > threshold["value"] if r["score"] is not None else None}
                            for r in part["rows"]]
                    if part["purpose"] == "healthy":
                        metrics = benchmark.measure_bins(rows)
                        if target == 0.02 and metrics != part["metrics"]:
                            raise ValueError("Original 2% healthy replay failed")
                        incidents = group_incidents(metrics["events"])
                        hours = (max(r["bin_start"] for r in rows) + 60 - min(r["bin_start"] for r in rows)) / 3600
                        healthy = {**_summary(metrics), "wall_clock_hours": hours,
                            "incidents": incidents, "incident_count": len(incidents),
                            "incidents_per_wall_clock_hour": len(incidents) / hours,
                            "service_events_per_wall_clock_hour": len(metrics["events"]) / hours,
                            "coincidence": coincidence(rows, plan)}
                    else:
                        episode = part["metrics"]["episode"]
                        service, onset = labels[episode]
                        if onset != part["exact_onset_seconds"]:
                            raise ValueError("Episode and exact label onset disagree")
                        kwargs = {"episode": episode, "onset": onset, "end": part["followup_censor_seconds"]}
                        any_metrics = benchmark.measure_bins(rows, **kwargs)
                        matched = benchmark.measure_bins(matching_rows(rows, service), **kwargs)
                        # Preserve the original runner's explicit observation-completeness gate.
                        for seconds, window in part["metrics"]["windows"].items():
                            if window["status"] != "AVAILABLE":
                                any_metrics["windows"][seconds] = dict(window)
                                matched["windows"][seconds] = dict(window)
                        if target == 0.02 and any_metrics != part["metrics"]:
                            raise ValueError("Original 2% episode replay failed")
                        faults.append({"episode": episode, "injected_service": service,
                            "prior_fault_dependency_overlap": part["prior_fault_dependency_overlap"],
                            "any_service": _summary(any_metrics), "injected_service_only": _summary(matched)})
            if healthy is None:
                raise ValueError("Healthy evaluation required")
            results.append({"detector": base["detector"], "calibration_target": target,
                "threshold": threshold, "fit_support": fit_support, "calibration_support": cal_support,
                "any_service_recall_300": _recall(faults, "any_service"),
                "injected_service_recall_300": _recall(faults, "injected_service_only"),
                "healthy": healthy, "faults": faults})
    return {"schema": "eadro-local-followup/1", "protocol_sha256": PROTOCOL_SHA256,
            "sample_plan": plan, "results": results, "original_two_percent_parity": True,
            "limitations": ["Diagnostic follow-up on reused final recordings; not fresh held-out evidence",
                "Service matching is not causal attribution; previous-fault dependencies remain",
                "Equal calibration row budgets do not imply equal evaluation incident rates",
                "Random windows overlap within one healthy recording; no independent-trial interval"],
            "unavailable": {"A": "local-only unknown units; no verified shared source bundle",
                "B": "local-only unknown units; no verified shared source bundle",
                "neighbor_match": "no verified dependency graph",
                "between_recording_false_alert_uncertainty": "one healthy evaluation recording"}}
