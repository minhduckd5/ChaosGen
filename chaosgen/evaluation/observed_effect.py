"""Did the fault visibly do anything to its target? Read-only Prometheus."""

from __future__ import annotations

import math
import re
from typing import Any, Callable

import requests

NETWORK_FAULTS = {"network_latency", "packet_loss", "packet_corrupt", "packet_duplicate", "bandwidth_limit", "network_partition"}
# duplicated packets add traffic; every other network fault throttles it
TRAFFIC_RISES = {"packet_duplicate"}
BEFORE_SECONDS = 2 * 3600  # the same baseline as triage
MIN_POINTS = 2
_NAME = re.compile(r"[a-z0-9]([-a-z0-9]*[a-z0-9])?")
MIB = 2 ** 20


def _read_range(url: str, query: str, start: float, end: float, *, session=None) -> list[tuple[float, float]]:
    response = (session or requests).get(f"{url.rstrip('/')}/api/v1/query_range", timeout=5,
                            params={"query": query, "start": start, "end": end, "step": 15})
    response.raise_for_status()
    series = response.json()["data"]["result"]
    return [(float(t), float(v)) for t, v in series[0]["values"] if math.isfinite(float(v))] if series else []


def _app_signals(pods: str) -> dict[str, str]:
    """What the target's own scrape shows, for observers without kube-state-metrics, cAdvisor or client spans.

    Server errors are Micrometer's http_server_requests; without a request in the window they read 0
    while the target is scraped, and nothing when it is not."""
    return {"errors": (f'sum(rate(http_server_requests_seconds_count{{{pods},status=~"5.."}}[1m])) or '
                       f"0 * sum(up{{{pods}}})")}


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
        # Pods that answer the scrape; 0 rather than nothing while the observer is up and sees none of them.
        "scrape": f"sum(up{{{pods}}}) or 0 * count(up)",
        # Micrometer's CPU of the system the app runs in; a cgroup-aware JVM reports its container.
        "app_cpu": f"max(system_cpu_usage{{{pods}}})",
        **_app_signals(pods),
    }


def network_queries(namespace: str, name: str, fault_types: list[str] | None = None) -> dict[str, str]:
    pods = f'namespace="{namespace}",pod=~"{name}-[a-z0-9]+-[a-z0-9]{{5}}|{name}-[0-9]+"'
    signals = {direction: f"sum(rate(container_network_{direction}_bytes_total{{{pods}}}[1m]))"
               for direction in ("receive", "transmit")}
    if "network_latency" in (fault_types or []):
        signals["caller_latency"] = caller_latency_query(name)
    # The observer is itself a client of the pod: delayed or lost packets slow its scrape.
    signals["scrape_latency"] = f"max(scrape_duration_seconds{{{pods}}})"
    return {**signals, **_app_signals(pods)}


def caller_latency_query(name: str) -> str:
    """Mean time callers wait on the target's gRPC methods, from their OpenTelemetry client spans.

    Added delay barely moves traffic volume, but every call to the target waits for it. The method is
    "<package>.<Service>/<Method>" (hipstershop.EmailService/SendOrderConfirmation for emailservice)."""
    method = f'rpc_method=~"(?i)([^/]*[.])?{name}/.*"'
    return (f"sum(rate(rpc_client_call_duration_seconds_sum{{{method}}}[1m])) / "
            f"sum(rate(rpc_client_call_duration_seconds_count{{{method}}}[1m]))")


def caller_call_rate(url: str, name: str, window: str = "30m", *, session=None) -> float | None:
    """Calls per second the target's callers made over the window, or None when no caller records it."""
    if not _NAME.fullmatch(name):
        return None
    method = f'rpc_method=~"(?i)([^/]*[.])?{name}/.*"'
    response = (session or requests).get(f"{url.rstrip('/')}/api/v1/query", timeout=5,
                            params={"query": f"sum(rate(rpc_client_call_duration_seconds_count{{{method}}}[{window}]))"})
    response.raise_for_status()
    result = response.json()["data"]["result"]
    return float(result[0]["value"][1]) if result else None


def _band(before: list[float]) -> tuple[float, float, float]:
    ordered = sorted(before)
    p05, center, p95 = (ordered[round(q * (len(ordered) - 1))] for q in (0.05, 0.5, 0.95))
    return p05, center, p95


def _longest(after: list[float], beyond) -> int:
    run = longest = 0
    for value in after:
        run = run + 1 if beyond(value) else 0
        longest = max(longest, run)
    return longest


def measure_effect(url: str, namespace: str, name: str, fault_types: list[str], since: float, until: float,
                   read: Callable[[str, str, float, float], list[tuple[float, float]]] = _read_range) -> dict[str, Any]:
    if not (_NAME.fullmatch(name) and _NAME.fullmatch(namespace)):
        return {"status": "not_measured", "detail": "target name cannot be queried"}
    from chaosgen.evaluation.telemetry_evidence import MATERIAL_FLOOR, MATERIAL_MARGIN

    # CPU or memory moving during a network fault would not show that the network fault worked;
    # added latency or loss throttles the target's traffic instead.
    network = bool(fault_types) and set(fault_types) <= NETWORK_FAULTS
    signals = network_queries(namespace, name, fault_types) if network else queries(namespace, name)
    found, measured = [], []
    for signal, query in signals.items():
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
        elif signal == "scrape":
            if low <= 0:
                measured.remove(signal)  # the observer does not scrape this target's pods
            elif min(after) < low:
                found.append(f"pods answering the metrics scrape fell from {low:.0f} to {min(after):.0f}")
        elif signal in ("caller_latency", "scrape_latency"):
            p05, center, p95 = _band(before)
            limit = max(p95 + MATERIAL_MARGIN * (p95 - p05), center * (1 + MATERIAL_FLOOR))
            if _longest(after, lambda value: value > limit) >= MIN_POINTS:
                who = f"callers' latency to {name}" if signal == "caller_latency" else f"the observer's scrape of {name}"
                found.append(f"{who} rose from {center * 1000:.0f} to {high * 1000:.0f} ms")
        elif signal == "errors":
            p05, center, p95 = _band(before)
            limit = max(p95 + MATERIAL_MARGIN * (p95 - p05), center * (1 + MATERIAL_FLOOR))
            if _longest(after, lambda value: value > limit) >= MIN_POINTS:
                found.append(f"server errors rose from {center:.2f} to {high:.2f} per second")
        elif signal == "app_cpu":
            p05, center, p95 = _band(before)
            limit = max(p95 + MATERIAL_MARGIN * (p95 - p05), center * (1 + MATERIAL_FLOOR))
            if _longest(after, lambda value: value > limit) >= MIN_POINTS:
                found.append(f"CPU the app reports rose from {center:.1%} to {high:.1%}")
        elif signal in ("receive", "transmit"):
            p05, center, p95 = _band(before)
            if center <= 0:
                measured.remove(signal)  # no baseline traffic, so a drop cannot show
                continue
            if set(fault_types) <= TRAFFIC_RISES:
                limit = max(p95 + MATERIAL_MARGIN * (p95 - p05), center * (1 + MATERIAL_FLOOR))
                if _longest(after, lambda value: value > limit) >= MIN_POINTS:
                    found.append(f"network {signal} rose from {center / 1024:.1f} to {max(after) / 1024:.1f} KiB/s")
                continue
            limit = min(p05 - MATERIAL_MARGIN * (p95 - p05), center * (1 - MATERIAL_FLOOR))
            if _longest(after, lambda value: value < limit) >= MIN_POINTS:
                found.append(f"network {signal} fell from {center / 1024:.1f} to {min(after) / 1024:.1f} KiB/s")
        elif signal in ("cpu", "memory"):
            p05, center, p95 = _band(before)
            limit = max(p95 + MATERIAL_MARGIN * (p95 - p05), center * (1 + MATERIAL_FLOOR))
            longest = _longest(after, lambda value: value > limit)
            if longest >= MIN_POINTS and signal == "cpu":
                found.append(f"CPU rose from {center:.4f} to {high:.4f} cores")
            elif longest >= MIN_POINTS:
                found.append(f"memory rose from {center / MIB:.0f} to {high / MIB:.0f} MiB")
    if found:
        return {"status": "observed", "detail": "; ".join(found), "measured": measured}
    if not measured:
        return {"status": "not_measured", "detail": "Prometheus returned no target signals"}
    traffic = [signal for signal in measured if signal in ("receive", "transmit")]
    parts = [f"{', '.join(traffic)} traffic"] if traffic else []
    if "caller_latency" in measured:
        parts.append(f"callers' latency to {name}")
    if "scrape_latency" in measured:
        parts.append(f"the observer's scrape time of {name}")
    detail = f"no change in {' or '.join(parts) or ', '.join(measured)}"
    if "network_latency" in fault_types and not {"caller_latency", "scrape_latency"} & set(measured):
        detail += " (no caller latency metric for this service, and added latency may not reduce traffic)"
    return {"status": "none", "detail": detail, "measured": measured}


PEER_RATE_WINDOW = "2m"  # the lab scrapes every 30 s; a 1m rate of a rare call is mostly zeros
TRANSPORT_FAILURES = "UNAVAILABLE|DEADLINE_EXCEEDED"  # gRPC codes of a call that never reached its server


def _peer_failures(caller: str | None, callee: str) -> str:
    """Failed calls one service made to the other, from the caller's OpenTelemetry client spans.

    Only that link is counted, so a peer whose calls are a sliver of either pod's traffic still shows.
    caller None: calls into callee from any service that emits client spans (a dependent link).
    The status label is required: a series without it would otherwise match != "OK"."""
    method = f'rpc_method=~"(?i)([^/]*[.])?{callee}/.*"'
    status = 'rpc_response_status_code=~".+",rpc_response_status_code!="OK"'
    if not caller:
        # Calls into a service also fail for business reasons (Boutique: payment CODE(400) declines and the
        # checkout INTERNAL they cause, 1.5% of quiet windows 11-26..28); a cut link fails in transport only.
        status = f'rpc_response_status_code=~"{TRANSPORT_FAILURES}"'
    who = f'service_name="{caller}",' if caller else ""
    return f'rpc_client_call_duration_seconds_count{{{who}{method},{status}}}'


def peer_failure_query(caller: str | None, callee: str) -> str:
    return f"sum(rate({_peer_failures(caller, callee)}[{PEER_RATE_WINDOW}]))"


def peer_failure_count_query(caller: str | None, callee: str) -> str:
    return f"sum({_peer_failures(caller, callee)})"


def measure_peer_failures(url: str, target: str, other: str, since: float, until: float,
                          read: Callable[[str, str, float, float], list[tuple[float, float]]] = _read_range
                          ) -> dict[str, Any] | None:
    """Observed when calls across the partitioned link start failing in either direction, else None.

    When neither side emits client spans for the link (only frontend and checkoutservice do in Boutique),
    calls into either side from any instrumented caller are read next: a partition between
    recommendationservice and productcatalogservice fails frontend's calls to recommendationservice.
    That is a dependent link, reported as such; pairs with no traffic between them show nothing here."""
    if not (_NAME.fullmatch(target) and _NAME.fullmatch(other)):
        return None
    from chaosgen.evaluation.telemetry_evidence import MATERIAL_FLOOR, MATERIAL_MARGIN

    # The link itself first (both directions), then calls into either side from any instrumented caller.
    for caller, callee in ((other, target), (target, other), (None, target), (None, other)):
        def found(how: str) -> dict[str, Any]:
            if caller:
                return {"status": "observed", "measured": ["peer_call_failures"],
                        "detail": f"{caller}'s calls to {callee} {how}"}
            return {"status": "observed", "measured": ["dependent_call_failures"],
                    "detail": (f"calls into {callee} {how}; the link between {target} and {other} carries no "
                               f"client metric, so this is a dependent link breaking")}

        try:
            points = read(url, peer_failure_query(caller, callee), since - BEFORE_SECONDS, until)
        except Exception:
            continue
        before = [v for t, v in points if t < since] or [0.0]  # no failure series before means none failed
        after = [v for t, v in points if t >= since]
        p05, center, p95 = _band(before)
        limit = max(p95 + MATERIAL_MARGIN * (p95 - p05), center * (1 + MATERIAL_FLOOR))
        if after and _longest(after, lambda value: value > limit) >= MIN_POINTS:
            return found(f"failed ({max(after):.3f}/s, before {center:.3f}/s)")
        # rate() skips a counter's first sample, so the first failure ever on this link reads as zero
        # (live 2026-11-24 02:44:54: the series was born at count 1 inside the partition)
        try:
            counts = read(url, peer_failure_count_query(caller, callee), since - BEFORE_SECONDS, until)
        except Exception:
            continue
        born = [v for t, v in counts if t >= since]
        if not any(t < since for t, _ in counts) and born and max(born) > 0:
            return found(f"started failing ({max(born):.0f} failed, none before)")
    return None


def container_restarts(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any] | None:
    """Containers of the injected pods that restarted during the step, from the Kubernetes API (no Prometheus needed:
    the school observers have no kube-state-metrics). School monolith 8ab966a46042 (2026-12-11): a memory stress
    OOM-killed the app, and no Prometheus signal of the step could show it. None when nothing restarted."""
    found = []
    for pod, containers in sorted(before.items()):
        now = after.get(pod)
        if containers is None:
            continue
        if now is None:
            found.append(f"pod {pod} was replaced")
            continue
        for name, was in sorted(containers.items()):
            state = now.get(name)
            if state and state["restarts"] > was["restarts"]:
                why = f" ({state['reason']}, exit {state['exit_code']})" if state.get("reason") else ""
                found.append(f"container {name} in {pod} restarted {was['restarts']} -> {state['restarts']}{why}")
    if not found:
        return None
    return {"status": "observed", "measured": ["container_status"],
            "detail": "the target crashed: " + "; ".join(found)}


def _owns(name: str, pod: str) -> bool:
    return bool(re.fullmatch(rf"{re.escape(name)}-([a-z0-9]+-[a-z0-9]{{5}}|[0-9]+)", pod))


def partition_confirmed(namespace: str, target: str, other: str, pods: list[str]) -> dict[str, Any] | None:
    """A partition is total by construction: once Chaos Mesh confirms it on pods of both sides, the traffic
    between them is dropped even when whole-pod traffic hides it (the link may carry little of it).
    Only for a partition; a confirmed latency or loss can still be too small to matter."""
    local = [pod.split("/", 1)[1] for pod in pods if pod.startswith(f"{namespace}/")]
    near, far = [p for p in local if _owns(target, p)], [p for p in local if _owns(other, p)]
    if not (near and far):
        return None
    return {"status": "observed", "measured": ["chaos_mesh_injection"],
            "detail": (f"Chaos Mesh confirmed the partition on {', '.join(near + far)}; traffic between "
                       f"{target} and {other} was dropped (their total traffic did not show it)")}
