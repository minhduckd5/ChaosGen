"""Pod restarts and replacements per service, from kube-state-metrics captured beside the resources.

The resource capture is pinned to the pod running at capture time, so an earlier pod is invisible to it.
On 2026-11-25 cartservice went through nine pods with restarts while the report only showed a gap.
"""
from __future__ import annotations

SCHEMA = "lab-pod-lifecycle/1"
MINUTE = 60
MAX_SERVICES = 16
MAX_PODS = 200
MAX_RESTARTS = 2000
_FIELDS = {"schema", "source_provenance", "start", "end", "services"}


def load(document: dict) -> dict:
    if not isinstance(document, dict) or document.get("schema") != SCHEMA or set(document) != _FIELDS:
        raise ValueError("Pod lifecycle evidence must match the supported schema")
    start, end = document["start"], document["end"]
    if type(start) is not int or type(end) is not int or start % MINUTE or end % MINUTE or not start < end:
        raise ValueError("Pod lifecycle evidence needs ordered minute-aligned bounds")
    provenance = document["source_provenance"]
    if not isinstance(provenance, str) or not provenance.strip():
        raise ValueError("Pod lifecycle source provenance is required")
    services = document["services"]
    if not isinstance(services, dict) or len(services) > MAX_SERVICES:
        raise ValueError("Pod lifecycle evidence must name at most 16 services")
    tick = lambda v: type(v) is int and v % MINUTE == 0 and start < v <= end
    for name, row in services.items():
        if not isinstance(name, str) or not isinstance(row, dict) or set(row) != {"pods", "restarts"}:
            raise ValueError("Pod lifecycle service rows are invalid")
        pods, restarts = row["pods"], row["restarts"]
        if not isinstance(pods, list) or len(pods) > MAX_PODS or not isinstance(restarts, list) or len(restarts) > MAX_RESTARTS:
            raise ValueError("Pod lifecycle lists must be bounded")
        for pod in pods:
            if (not isinstance(pod, dict) or set(pod) != {"pod", "uid", "first_minute_end", "last_minute_end"}
                    or not all(isinstance(pod[k], str) and pod[k] for k in ("pod", "uid"))
                    or not tick(pod["first_minute_end"]) or not tick(pod["last_minute_end"])
                    or pod["first_minute_end"] > pod["last_minute_end"]):
                raise ValueError("Pod lifecycle pod entries are invalid")
        for event in restarts:
            if (not isinstance(event, dict) or set(event) != {"pod", "container", "minute_end", "count"}
                    or not isinstance(event["pod"], str) or not isinstance(event["container"], str)
                    or not tick(event["minute_end"]) or type(event["count"]) is not int or event["count"] < 1):
                raise ValueError("Pod lifecycle restart entries are invalid")
    return {"provenance": provenance, "start": start, "end": end, "services": services}


def events(lifecycle: dict, service: str, lower: int, upper: int) -> list[dict]:
    """Restarts and replacement pods first seen in (lower, upper]. A pod already running at the capture
    start is not a replacement."""
    row = lifecycle["services"].get(service, {"pods": [], "restarts": []})
    found = [{"kind": "replacement", "minute_end": pod["first_minute_end"], "pod": pod["pod"]}
             for pod in row["pods"] if pod["first_minute_end"] > lifecycle["start"] + MINUTE]
    found += [{"kind": "restart", "minute_end": e["minute_end"], "pod": e["pod"], "container": e["container"],
               "count": e["count"]} for e in row["restarts"]]
    return sorted((e for e in found if lower < e["minute_end"] <= upper), key=lambda e: (e["minute_end"], e["kind"]))


def other_pod_minutes(lifecycle: dict, service: str, bound_uid: str) -> set[int]:
    """Minutes in which a pod of the service other than the bound one was running."""
    row = lifecycle["services"].get(service, {"pods": []})
    return {t for pod in row["pods"] if pod["uid"] != bound_uid
            for t in range(pod["first_minute_end"], pod["last_minute_end"] + 1, MINUTE)}


def summary(lifecycle: dict | None, service: str, start: int, end: int,
            baseline_bounds: tuple[int, int] | None = None) -> dict:
    """baseline_bounds is the baseline's (start, end]. A fixed baseline ends before the observation, so events in
    the gap between them (often our own earlier faults) are not baseline events."""
    if lifecycle is None:
        return {"status": "not_collected"}
    observed = events(lifecycle, service, start, end)
    lower, upper = baseline_bounds or (lifecycle["start"], start)
    baseline = events(lifecycle, service, lower, upper)
    pods = lifecycle["services"].get(service, {"pods": []})["pods"]
    return {"status": "evaluated", "pods_seen": len({p["uid"] for p in pods}),
            "events": observed[:50], "event_count": len(observed),
            "baseline_events": baseline[:50], "baseline_event_count": len(baseline)}


def deviation(observed: list[dict]) -> dict | None:
    """One triage deviation for the observation's lifecycle events. A restart is material on its own."""
    if not observed:
        return None
    minutes = sorted({e["minute_end"] for e in observed})
    return {"signal": "pod_lifecycle", "outside_minutes": len(minutes), "episodes": len(observed),
            "longest_episode_minutes": 1, "first_minute_end": minutes[0], "last_minute_end": minutes[-1],
            "below_p05_by": 0.0, "above_p95_by": float(len(observed)), "unit": "events",
            "event_minutes": minutes}

