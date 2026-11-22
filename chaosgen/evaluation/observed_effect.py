"""Did the fault visibly do anything to its target? Read-only Prometheus."""

from __future__ import annotations

import math
import re
from typing import Any, Callable

import requests

NETWORK_FAULTS = {"network_latency", "packet_loss"}
BEFORE_SECONDS = 2 * 3600  # the same baseline as triage
MIN_POINTS = 2
_NAME = re.compile(r"[a-z0-9]([-a-z0-9]*[a-z0-9])?")
MIB = 2 ** 20


def _read_range(url: str, query: str, start: float, end: float) -> list[tuple[float, float]]:
    response = requests.get(f"{url.rstrip('/')}/api/v1/query_range", timeout=5,
                            params={"query": query, "start": start, "end": end, "step": 15})
    response.raise_for_status()
    series = response.json()["data"]["result"]
    return [(float(t), float(v)) for t, v in series[0]["values"] if math.isfinite(float(v))] if series else []


def queries(namespace: str, name: str) -> dict[str, str]:
    ns = f'namespace="{namespace}"'
    pods = f'{ns},pod=~"{name}-[a-z0-9]+-[a-z0-9]{{5}}|{name}-[0-9]+"'
    cgroup = f'{pods},container="",id=~".*pod[^/]+[.]slice"'
    return {
        "readiness": (f'max(kube_deployment_status_replicas_ready{{{ns},deployment="{name}"}} or '
                      f'kube_statefulset_status_replicas_ready{{{ns},statefulset="{name}"}})'),
        "restart": f"max(kube_pod_container_status_restarts_total{{{pods}}})",
        "replaced": f"max(kube_pod_created{{{pods}}})",
        "cpu": f"max(rate(container_cpu_usage_seconds_total{{{cgroup}}}[1m]))",
        "memory": f"max(container_memory_working_set_bytes{{{cgroup}}})",
    }


def measure_effect(url: str, namespace: str, name: str, fault_types: list[str], since: float, until: float,
                   read: Callable[[str, str, float, float], list[tuple[float, float]]] = _read_range) -> dict[str, Any]:
    if not (_NAME.fullmatch(name) and _NAME.fullmatch(namespace)):
        return {"status": "not_measured", "detail": "target name cannot be queried"}
    if fault_types and set(fault_types) <= NETWORK_FAULTS:
        # CPU or memory moving during a network fault would not show that the network fault worked
        return {"status": "not_measured", "detail": "no effect signal exists yet for network faults"}

    from chaosgen.evaluation.telemetry_evidence import MATERIAL_FLOOR, MATERIAL_MARGIN

    found, measured = [], []
    for signal, query in queries(namespace, name).items():
        try:
            points = read(url, query, since - BEFORE_SECONDS, until)
        except Exception:
            continue
        before = [v for t, v in points if t < since]
        after = [v for t, v in points if t >= since]
        if not before or not after:
            continue
        measured.append(signal)
        # events compare with the last value, resources with the triage reference
        low, high = before[-1], max(after)
        if signal == "readiness" and min(after) < low:
            found.append(f"ready replicas fell from {low:.0f} to {min(after):.0f}")
        elif signal == "restart" and high > low:
            found.append(f"container restarts rose from {low:.0f} to {high:.0f}")
        elif signal == "replaced" and high > low and high >= since - 1:
            found.append("the pod was replaced")
        elif signal in ("cpu", "memory"):
            ordered = sorted(before)
            p05, center, p95 = (ordered[round(q * (len(ordered) - 1))] for q in (0.05, 0.5, 0.95))
            limit = max(p95 + MATERIAL_MARGIN * (p95 - p05), center * (1 + MATERIAL_FLOOR))
            run = longest = 0
            for value in after:
                run = run + 1 if value > limit else 0
                longest = max(longest, run)
            if longest >= MIN_POINTS and signal == "cpu":
                found.append(f"CPU rose from {center:.4f} to {high:.4f} cores")
            elif longest >= MIN_POINTS:
                found.append(f"memory rose from {center / MIB:.0f} to {high / MIB:.0f} MiB")
    if found:
        return {"status": "observed", "detail": "; ".join(found), "measured": measured}
    if not measured:
        return {"status": "not_measured", "detail": "Prometheus returned no target signals"}
    return {"status": "none", "detail": f"no change in {', '.join(measured)}", "measured": measured}
