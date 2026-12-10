"""Read-only evidence collection for profiled systems: native hosts and Kubernetes pods.

A unit is a host (node_exporter), one JVM application (Spring Boot actuator) selected by exact labels from the
profile, or a Kubernetes workload's containers (cAdvisor), whatever runtime they use. Identity depends on the unit:

- host: the scrape instance. A change in node_boot_time_seconds or process_start_time_seconds is a restart.
- kubernetes_pod, JVM: the pod_uid label on the app's own series. A new pod_uid is a replacement; a change in
  process_start_time_seconds within one pod is a container restart.
- kubernetes_pod, container: the pod name, from container_start_time_seconds. A new pod is a replacement; a moved
  start time within one pod is a container restart.

The output feeds the same triage as the Boutique path, with this module's signal set.
"""
from __future__ import annotations

import base64
import functools
import hashlib
import http.client
import itertools
import json
import math
import socket
import ssl
import time
import urllib.parse
import urllib.request
from typing import Sequence

import numpy as np
import pandas as pd

from chaosgen.evaluation import http_evidence, pod_lifecycle, telemetry_evidence
from chaosgen.ingestion.live_evidence import Prometheus, _NoRedirect
from chaosgen.ingestion.system_profiles import AccessLog, EntryPoint, Profile, Source, Unit

CAPTURE_SCHEMA = "host-resource-capture/1"
MINUTE = 60
SUPPORT = 360
MAX_WINDOW = 24 * 3600
MAX_PODS_PER_UNIT = 64
# Heap pressure (Track A: -Xmx36m kept the heap full after every GC). Older Micrometer versions lack some of these,
# so a capture without them leaves the signal out instead of making the unit incomplete.
# A node_exporter without the conntrack collector (or a host without nf_conntrack loaded) likewise leaves it out.
OPTIONAL = frozenset({"jvm_heap_after_gc", "jvm_gc_per_minute", "jvm_heap_max", "host_conntrack_fill"})
UNITS = {
    "host_cpu_busy": "cores", "host_memory_used": "bytes",
    "host_rx_bytes": "bytes/second", "host_tx_bytes": "bytes/second", "host_conntrack_fill": "share",
    "jvm_cpu": "cores", "jvm_heap_used": "bytes", "jvm_nonheap_used": "bytes", "jvm_threads": "threads",
    "jvm_heap_after_gc": "share", "jvm_gc_per_minute": "runs/minute", "jvm_heap_max": "bytes",
    "container_cpu": "cores", "container_memory": "bytes", "container_throttled": "periods/second",
    "container_rx_bytes": "bytes/second", "container_tx_bytes": "bytes/second",
}


class _NamedHTTPSConnection(http.client.HTTPSConnection):
    """Connect to the tunnel address but verify the certificate against the observer's own name."""

    def __init__(self, *args, server_name: str | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self._server_name = server_name

    def connect(self):
        sock = socket.create_connection((self.host, self.port), self.timeout, self.source_address)
        self.sock = self._context.wrap_socket(sock, server_hostname=self._server_name or self.host)


class _NamedHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, context: ssl.SSLContext, server_name: str | None):
        super().__init__(context=context)
        self._context_for_tunnel, self._server_name = context, server_name

    def https_open(self, req):
        return self.do_open(functools.partial(_NamedHTTPSConnection, context=self._context_for_tunnel,
                                              server_name=self._server_name), req)


def _opener(source: Source, profile_id: str, password_for=None):
    """URL opener for a loopback tunnel, with the source's CA, server name and login."""
    handlers = [urllib.request.ProxyHandler({}), _NoRedirect()]
    if source.origin.startswith("https://"):
        context = ssl.create_default_context(cafile=source.ca_file) if source.ca_file else ssl.create_default_context()
        handlers.append(_NamedHTTPSHandler(context, source.tls_server_name))
    opener = urllib.request.build_opener(*handlers)
    if source.auth == "basic":
        if password_for is None:
            from chaosgen.config.secrets import read_profile_password as password_for
        password = password_for(profile_id)
        if not password:
            raise ValueError("No Prometheus password saved for this profile (Settings > Connect)")
        token = base64.b64encode(f"{source.username}:{password}".encode()).decode()
        opener.addheaders = [*opener.addheaders, ("Authorization", "Basic " + token)]
    return opener


def connect(profile: Profile, password_for=None) -> Prometheus:
    """A read-only Prometheus client for the profile's tunnel, with its CA, server name and login."""
    return Prometheus(profile.source.origin, _opener(profile.source, profile.id, password_for))


class Loki:
    """Read-only Loki client that runs only the aggregate count queries built in this module.

    Log lines never leave Loki: a query that is not a sum of count_over_time is refused before it is sent.
    """

    PATHS = ("/loki/api/v1/query", "/loki/api/v1/query_range")
    MAX_RESPONSE = 1 << 22

    def __init__(self, origin: str, opener=None):
        self.origin = origin.rstrip("/")
        self.opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def get(self, path: str, params: dict) -> dict:
        if path not in self.PATHS:
            raise ValueError("Only Loki query endpoints are allowed")
        if not str(params.get("query", "")).startswith("sum(count_over_time("):
            raise ValueError("Only aggregate log counts are allowed")
        url = self.origin + path + "?" + urllib.parse.urlencode(params)
        with self.opener.open(url, timeout=30) as reply:
            raw = reply.read(self.MAX_RESPONSE + 1)
        if len(raw) > self.MAX_RESPONSE:
            raise ValueError("Loki response exceeds the read bound")
        body = json.loads(raw)
        if body.get("status") != "success":
            raise ValueError("Loki query failed")
        return body

    def series(self, query: str, start: int, end: int, step: int = MINUTE) -> list[list]:
        """Counts at each step in (start, end] of one aggregated query (per minute unless asked otherwise)."""
        body = self.get("/loki/api/v1/query_range",
                        {"query": query, "start": start * 10**9, "end": end * 10**9, "step": step})
        if body["data"]["resultType"] != "matrix":
            raise ValueError("Expected a matrix result")
        rows = body["data"]["result"]
        if len(rows) > 1:
            raise ValueError("An aggregated log query returned more than one series")
        return _points(rows[0]["values"], start, end, step) if rows else []

    def total(self, query: str) -> float | None:
        body = self.get("/loki/api/v1/query", {"query": query})
        rows = body["data"]["result"]
        return float(rows[0]["value"][1]) if rows else None


def connect_logs(profile: Profile, password_for=None) -> Loki:
    if profile.log_source is None:
        raise ValueError("This profile has no Loki URL")
    return Loki(profile.log_source.origin, _opener(profile.log_source, profile.id, password_for))


def _sel(selector: dict, *extra: str) -> str:
    parts = [f"{key}={json.dumps(value)}" for key, value in sorted(selector.items())] + list(extra)
    return "{" + ",".join(parts) + "}"


def workload_pods(unit: Unit) -> str:
    """Pod names of a Deployment (name-<template hash>-<5 char id>) or StatefulSet (name-<ordinal>), as a pod=~ matcher.

    The fixed suffix shapes keep a sibling workload out: frontend-v2-0 is not a pod of frontend."""
    return "pod=~" + json.dumps(f"^{unit.workload}-([a-z0-9]{{6,10}}-[a-z0-9]{{5}}|[0-9]+)$")


def _containers(unit: Unit, metric: str, rate_window: str | None = None) -> str:
    """One series per container: max by (pod, container) drops duplicate scrapes (cAdvisor has one job per node);
    container!="" leaves out the pod cgroup and the sandbox."""
    series = f'{metric}{_sel(unit.selector, workload_pods(unit), "container!=" + json.dumps(""))}'
    if rate_window:
        series = f"rate({series}[{rate_window}])"
    return f"sum(max by (pod, container) ({series}))"


def resource_queries(unit: Unit, window: str) -> dict[str, str]:
    s = unit.selector
    if unit.resources == "container":
        # Pod network is counted once per pod and interface (the series has no container label).
        net = lambda metric: (f"sum(max by (pod, interface) (rate({metric}"
                              f"{_sel(s, workload_pods(unit))}[{window}])))")
        return {
            "container_cpu": _containers(unit, "container_cpu_usage_seconds_total", window),
            "container_memory": _containers(unit, "container_memory_working_set_bytes"),
            "container_throttled": _containers(unit, "container_cpu_cfs_throttled_periods_total", window),
            "container_rx_bytes": net("container_network_receive_bytes_total"),
            "container_tx_bytes": net("container_network_transmit_bytes_total"),
        }
    busy, nic = "mode!=" + json.dumps("idle"), "device!=" + json.dumps("lo")
    if unit.resources == "node_exporter":
        return {
            "host_cpu_busy": f"sum(rate(node_cpu_seconds_total{_sel(s, busy)}[{window}]))",
            "host_memory_used": f"sum(node_memory_MemTotal_bytes{_sel(s)} - node_memory_MemAvailable_bytes{_sel(s)})",
            "host_rx_bytes": f"sum(rate(node_network_receive_bytes_total{_sel(s, nic)}[{window}]))",
            "host_tx_bytes": f"sum(rate(node_network_transmit_bytes_total{_sel(s, nic)}[{window}]))",
            # S2 c50ed606: VM230's 8192-entry table filled and the kernel dropped new connections; rx/tx only rose
            "host_conntrack_fill": f"max(node_nf_conntrack_entries{_sel(s)} / node_nf_conntrack_entries_limit{_sel(s)})",
        }
    return {
        "jvm_cpu": f"max(process_cpu_usage{_sel(s)}) * max(system_cpu_count{_sel(s)})",
        "jvm_heap_used": f'sum(jvm_memory_used_bytes{_sel(s, "area=" + json.dumps("heap"))})',
        "jvm_nonheap_used": f'sum(jvm_memory_used_bytes{_sel(s, "area=" + json.dumps("nonheap"))})',
        "jvm_threads": f"sum(jvm_threads_live_threads{_sel(s)})",
        # share of the long-lived heap still used right after a collection: near 1 when the heap is too small
        "jvm_heap_after_gc": f"max(jvm_memory_usage_after_gc{_sel(s)})",
        "jvm_gc_per_minute": f"sum(rate(jvm_gc_pause_seconds_count{_sel(s)}[{window}])) * 60",
        # a pool without a limit reports -1 (G1 eden, survivor); the old generation then carries the heap limit
        "jvm_heap_max": f'sum(jvm_memory_max_bytes{_sel(s, "area=" + json.dumps("heap"))} > 0)',
    }


def identity_query(unit: Unit, identity: str = "host") -> str:
    if unit.resources == "container":
        return (f'max by (pod) (container_start_time_seconds'
                f'{_sel(unit.selector, workload_pods(unit), "container!=" + json.dumps(""))})')
    if identity == "kubernetes_pod":
        return f"max by (pod, pod_uid) (process_start_time_seconds{_sel(unit.selector)})"
    metric = "node_boot_time_seconds" if unit.resources == "node_exporter" else "process_start_time_seconds"
    return f"max({metric}{_sel(unit.selector)})"


def presence_query(unit: Unit) -> str:
    """What the profile Test reads for a unit: its scrape target's up, or for a container unit whether any of its
    containers report a start time (cAdvisor has no per-workload target)."""
    if unit.resources == "container":
        return f"(count({identity_query(unit)}) > bool 0)"
    return f"max(up{_sel(unit.selector)})"


NGINX_ALLOY = "loki_process_custom_nginx_api_"  # Alloy stage.metrics names (Plan12 cs_frontend.alloy)


def nginx_alloy_queries(entry: EntryPoint, window: str) -> dict[str, str]:
    """Same four signals from Alloy's access-log counters. The error counters add 0 or 1 on every request,
    so they exist from the first request and a single 502 shows in rate()."""
    s = _sel(entry.selector)
    request = f"sum(rate({NGINX_ALLOY}requests_total{s}[{window}]))"
    return {
        "request_rate": request,
        "error_rate": f"(sum(rate({NGINX_ALLOY}server_errors_total{s}[{window}])) or ({request} * 0))",
        "client_error_rate": f"(sum(rate({NGINX_ALLOY}client_errors_total{s}[{window}])) or ({request} * 0))",
        "latency_p95": f"histogram_quantile(0.95, sum by (le) (rate({NGINX_ALLOY}request_seconds_bucket{s}[{window}])))",
        # nginx $upstream_response_time; empty before the 2026-11-30 Alloy histogram, then network_paths ignores it.
        "upstream_latency_p95": f"histogram_quantile(0.95, sum by (le) (rate({NGINX_ALLOY}upstream_seconds_bucket{s}[{window}])))",
    }


def http_queries(entry: EntryPoint, window: str) -> dict[str, str]:
    if entry.kind == "nginx_alloy":
        return nginx_alloy_queries(entry, window)
    extra = ("uri!~" + json.dumps(entry.exclude_uri),) if entry.exclude_uri else ()
    count = f"http_server_requests_seconds_count{_sel(entry.selector, *extra)}"
    errors = f'http_server_requests_seconds_count{_sel(entry.selector, *extra, "outcome=" + json.dumps("SERVER_ERROR"))}'
    client = f'http_server_requests_seconds_count{_sel(entry.selector, *extra, "outcome=" + json.dumps("CLIENT_ERROR"))}'
    request = f"sum(rate({count}[{window}]))"
    return {
        "request_rate": request,
        # Zero-fill so a healthy minute is an explicit zero and not a missing sample.
        "error_rate": f"(sum(rate({errors}[{window}])) or ({request} * 0))",
        "client_error_rate": f"(sum(rate({client}[{window}])) or ({request} * 0))",
        # Empty until the histogram is enabled on the target; the report then lists latency as unavailable.
        "latency_p95": ("histogram_quantile(0.95, sum by (le) (rate(http_server_requests_seconds_bucket"
                        f"{_sel(entry.selector, *extra)}[{window}])))"),
    }


def access_log_queries(log: AccessLog) -> dict[str, str]:
    """Per-minute line counts of one access log: all requests, 5xx and 4xx. Lines that are not JSON are skipped."""
    base = f'{_sel(log.selector)} | json st="{log.status_field}" | __error__=""'
    return {"request_rate": f"sum(count_over_time({base} [1m]))",
            "error_rate": f'sum(count_over_time({base} | st=~"5.." [1m]))',
            "client_error_rate": f'sum(count_over_time({base} | st=~"4.." [1m]))'}


def clean_request_recovery(loki: Loki, profile: Profile, start: int, stopped: int, end: int) -> list[dict]:
    """Per access log, from per-second line counts in (start, end]: the last 5xx second and the first second after
    it with a request that was not a 5xx, both in seconds after the revert at ``stopped``. With no 5xx in the
    window the first clean request after the revert is given. Times are Loki line timestamps; at a low request
    rate the first clean request also waits for the next request to arrive."""
    rows = []
    for log in profile.access_logs:
        base = f'{_sel(log.selector)} | json st="{log.status_field}" | __error__=""'
        total = dict(loki.series(f"sum(count_over_time({base} [1s]))", start, end, step=1))
        errors = {t: n for t, n in loki.series(f'sum(count_over_time({base} | st=~"5.." [1s]))',
                                               start, end, step=1) if n > 0}
        anchor = max(errors) if errors else stopped
        clean = [t for t, n in sorted(total.items()) if t > anchor and n - errors.get(t, 0.0) > 0]
        rows.append({"access_log": log.name, "entry_point": log.entry_point, "error_lines": int(sum(errors.values())),
                     "last_error_after_revert_s": max(errors) - stopped if errors else None,
                     "first_clean_after_revert_s": clean[0] - stopped if clean else None})
    return rows


def collect_access_logs(loki: Loki, profile: Profile, start: int, end: int) -> dict:
    """{access log: {signal: [[minute end, per second]]}}; error counts are zero where requests were logged."""
    services = {}
    for log in profile.access_logs:
        counts = {name: dict(loki.series(query, start, end)) for name, query in access_log_queries(log).items()}
        minutes = sorted(counts["request_rate"])
        services[log.name] = {name: [[t, counts[name].get(t, 0.0) / MINUTE] for t in minutes] for name in counts}
    return services


def log_cross_check(profile: Profile, observed: dict) -> list[dict]:
    """Compare each access log with the metric entry point it fronts over the observation window.

    The useful disagreement is a gateway logging errors while the app's own metrics show none or are missing,
    as when the app is down and its metrics stop.
    """
    window = range(observed["start"] + MINUTE, observed["end"] + 1, MINUTE)
    empty = pd.Series(dtype=float)
    rows = []
    for log in profile.access_logs:
        logs = observed["series"].get(log.name, {})
        metric = observed["series"].get(log.entry_point, {}) if log.entry_point else {}
        log_rate = logs.get("request_rate", empty).reindex(window)
        # Loki returns no point for a minute without lines; once the log is seen in the window that minute is zero.
        log_rate = log_rate.fillna(0.0) if log_rate.notna().any() else log_rate.dropna()
        metric_rate = metric.get("request_rate", empty).reindex(window).dropna()
        row = {"access_log": log.name, "entry_point": log.entry_point,
               "log_requests_per_second": http_evidence.mean_rate(log_rate) if len(log_rate) else None,
               "metric_requests_per_second": http_evidence.mean_rate(metric_rate) if len(metric_rate) else None}
        for signal in ("error_rate", "client_error_rate"):
            seen = logs.get(signal, empty).reindex(window)
            known = metric.get(signal, empty).reindex(window)
            row[f"{signal}_minutes_only_in_logs"] = int(((seen > 0) & ~(known > 0)).sum()) if log.entry_point else None
        if not log.entry_point:
            row["status"] = "not_paired"
        elif row["log_requests_per_second"] is None:
            row["status"] = "logs_missing"
        elif row["metric_requests_per_second"] is None:
            row["status"] = "metrics_missing"
        else:
            low, high = sorted((row["log_requests_per_second"], row["metric_requests_per_second"]))
            row["status"] = "agree" if high == 0 or (high - low) / high <= http_evidence.WORKLOAD_RATIO_LIMIT else "disagree"
        rows.append(row)
    return rows


def _points(values, start: int, end: int, step: int = MINUTE) -> list[list]:
    points = []
    for stamp, value in values:
        tick, number = int(float(stamp)), float(value)
        # histogram_quantile yields NaN for idle minutes; leave those minutes as gaps.
        if tick % step == 0 and start < tick <= end and math.isfinite(number) and number >= 0:
            points.append([tick, number])
    return points


def _matrix(prom: Prometheus, expression: str, start: int, end: int) -> list[dict]:
    body = prom.get("/api/v1/query_range", {"query": expression, "start": start, "end": end, "step": MINUTE})
    if body["data"]["resultType"] != "matrix":
        raise ValueError("Expected a matrix result")
    return body["data"]["result"]


def _range(prom: Prometheus, expression: str, start: int, end: int) -> list[list]:
    rows = _matrix(prom, expression, start, end)
    if len(rows) > 1:
        raise ValueError("An aggregated profile query returned more than one series")
    return _points(rows[0]["values"], start, end) if rows else []


def _identities(prom: Prometheus, profile: Profile, unit: Unit, start: int, end: int) -> list[tuple[str, str, list]]:
    """(pod, uid, start-time points) per identity seen in (start, end]."""
    if profile.identity == "host":
        instance = unit.selector.get("instance", unit.name)
        points = _range(prom, identity_query(unit), start, end)
        return [(instance, instance, points)] if points else []   # a unit that is down has no identity
    rows = _matrix(prom, identity_query(unit, "kubernetes_pod"), start, end)
    if len(rows) > MAX_PODS_PER_UNIT:
        raise ValueError("Too many pods for one unit in this window")
    found = []
    for row in rows:
        pod = row["metric"].get("pod")
        # A container unit has no pod_uid label; a pod name is unique for the life of the pod, so it stands in.
        uid = pod if unit.resources == "container" else row["metric"].get("pod_uid")
        if not (isinstance(pod, str) and pod and isinstance(uid, str) and uid):
            raise ValueError("Kubernetes unit series need pod and pod_uid labels")
        points = _points(row["values"], start, end)
        if points:
            found.append((pod, uid, points))
    return sorted(found, key=lambda item: item[2][0][0])


def _bounds(start: int, end: int) -> None:
    if start % MINUTE or end % MINUTE or not 0 < end - start <= MAX_WINDOW:
        raise ValueError("Use a minute-aligned window of at most 24 hours per capture")


def collect_resources(prom: Prometheus, profile: Profile, digest: str, start: int, end: int) -> dict:
    _bounds(start, end)
    units = {}
    for unit in profile.units:
        signals = {name: _range(prom, expr, start, end)
                   for name, expr in resource_queries(unit, profile.rate_window).items()}
        serving = {}
        for _pod, uid, points in _identities(prom, profile, unit, start, end):
            for tick, _value in points:
                # Two pods in one minute (a rollout) leave that minute without a single identity.
                serving[tick] = None if tick in serving and serving[tick] != uid else uid
        units[unit.name] = {"resources": unit.resources, "instance": unit.selector.get("instance", unit.name),
                            "signals": signals, "identity": [[t, uid] for t, uid in sorted(serving.items()) if uid]}
    return {"schema": CAPTURE_SCHEMA, "profile_id": profile.id, "profile_sha256": digest,
            "source_provenance": profile.source_provenance, "analysis_start": start, "analysis_end": end,
            "units": units}


def collect_lifecycle(prom: Prometheus, profile: Profile, start: int, end: int) -> dict:
    """Every identity per unit and a restart wherever its boot or process start time moved."""
    if start % MINUTE or end % MINUTE or not 0 < end - start or (end - start) // MINUTE > http_evidence.MAX_POINTS:
        raise ValueError("Use a minute-aligned window within the bounded point count")
    container = {"host": None, "kubernetes_pod": "application"}[profile.identity]
    services = {}
    for unit in profile.units:
        row = {"pods": [], "restarts": []}
        for pod, uid, points in _identities(prom, profile, unit, start, end):
            row["pods"].append({"pod": pod, "uid": uid, "first_minute_end": points[0][0], "last_minute_end": points[-1][0]})
            kind = container or ("host" if unit.resources == "node_exporter" else "process")
            for (_, before), (tick, now) in itertools.pairwise(points):
                if now != before:
                    row["restarts"].append({"pod": pod, "container": kind, "minute_end": tick, "count": 1})
        row["pods"] = row["pods"][:pod_lifecycle.MAX_PODS]
        row["restarts"] = sorted(row["restarts"], key=lambda e: e["minute_end"])[:pod_lifecycle.MAX_RESTARTS]
        services[unit.name] = row
    return {"schema": pod_lifecycle.SCHEMA, "source_provenance": profile.source_provenance,
            "start": start, "end": end, "services": services}


def collect_http(prom: Prometheus, profile: Profile, start: int, end: int, loki: Loki | None = None) -> dict:
    _bounds(start, end)
    services = {}
    for entry in profile.entry_points:
        series = {name: _range(prom, expr, start - SUPPORT, end)
                  for name, expr in http_queries(entry, profile.rate_window).items()}
        services[entry.name] = {name: points for name, points in series.items() if points}
    if loki is not None:
        # Access logs are one more entry point: same impact rules, independent of the app's own metrics.
        for name, series in collect_access_logs(loki, profile, start - SUPPORT, end).items():
            services[name] = {signal: points for signal, points in series.items() if points}
    document = {"schema": http_evidence.SCHEMA, "source_provenance": profile.source_provenance,
                "support_start": start - SUPPORT, "analysis_start": start, "analysis_end": end,
                "services": services}
    http_evidence.load(document)  # fail here rather than in the report
    return document


def window(capture: dict, profile: Profile, digest: str) -> tuple:
    """Turn one capture into the (start, end, provenance, digest, frames) tuple the triage consumes."""
    if (capture.get("schema") != CAPTURE_SCHEMA or capture.get("profile_id") != profile.id
            or capture.get("profile_sha256") != digest or capture.get("source_provenance") != profile.source_provenance):
        raise ValueError("Capture was not taken with this system profile")
    start, end = capture["analysis_start"], capture["analysis_end"]
    _bounds(start, end)
    index = range(start + MINUTE, end + 1, MINUTE)
    frames = {}
    for unit in profile.units:
        row = capture["units"][unit.name]
        columns = {name: pd.Series({t: v for t, v in row["signals"].get(name, [])}, index=index, dtype=float)
                   for name in resource_queries(unit, profile.rate_window)
                   if name not in OPTIONAL or row["signals"].get(name)}
        frame = pd.DataFrame(columns, index=index).replace([np.inf, -np.inf], np.nan)
        if profile.identity == "host":
            frame["pod_uid"] = row["instance"]
        else:
            frame["pod_uid"] = pd.Series({t: uid for t, uid in row.get("identity", [])}, index=index, dtype=object)
        frames[(profile.id, unit.name)] = frame
    digest_capture = hashlib.sha256(json.dumps(capture, sort_keys=True).encode()).hexdigest()
    return start, end, capture["source_provenance"], digest_capture, frames


def build_report(profile: Profile, digest: str, observation: dict, baseline: dict, http: dict | None,
                 http_baseline: list[dict], lifecycle: dict, experiments: Sequence[dict] = ()) -> dict:
    windows = [window(observation, profile, digest)]
    reference = [window(baseline, profile, digest)]
    floor = profile.impact.error_floor_per_second
    impact, excluded, observed = None, [], None
    if http is not None:
        observed = http_evidence.load(http)
        past = [http_evidence.load(row) for row in http_baseline]
        if observed["provenance"] != windows[0][2] or (observed["start"], observed["end"]) != windows[0][:2]:
            raise ValueError("HTTP evidence must share the capture source and observation window")
        impact = http_evidence.evaluate(observed, past, floor, experiments, slo=profile.impact.slo())
        excluded = http_evidence.unhealthy_baseline_minutes(past, floor)
    scope = "host" if profile.identity == "host" else "pod"
    report = telemetry_evidence._report_from_windows(
        windows, reference, impact, excluded, pod_lifecycle.load(lifecycle), units=UNITS, resource_scope=scope,
        experiments=experiments)
    if profile.identity == "kubernetes_pod":
        # Rows are keyed by profile id; a fault drafted from one needs the unit's own Kubernetes namespace.
        namespaces = {u.name: u.selector["namespace"] for u in profile.units}
        for row in report["services"]:
            row["kubernetes_namespace"] = namespaces[row["service"]]
    if profile.identity == "host":
        # A host has no pods: its lifecycle events are restarts of the machine or the process.
        for row in report["services"]:
            for deviation in row["triage"]["deviations"]:
                if deviation["signal"] == "pod_lifecycle":
                    deviation["signal"] = "restarts"
    missing = [name for name in ("request_rate", "error_rate", "latency_p95")
               if http is None or not any(name in row for row in http["services"].values())]
    unavailable = set(report["unavailable_inputs"]) | set(missing)
    if profile.access_logs:
        report["log_cross_check"] = log_cross_check(profile, observed) if observed else []
        if any(http and http["services"].get(log.name) for log in profile.access_logs):
            unavailable.discard("logs")
    paths = [(e.name, e.upstream) for e in profile.entry_points if e.upstream]
    if paths:
        eligible = [(row["service"], row["triage"]["corroborating_impact"])
                    for row in report["services"] if row["triage"]["experiment_eligible"]]
        report["network_paths"] = (http_evidence.network_paths(observed, impact, paths, eligible)
                                   if impact and impact["status"] == "evaluated" else [])
    report["unavailable_inputs"] = sorted(unavailable)
    report["system_profile"] = {"id": profile.id, "sha256": digest, "architecture": profile.architecture,
                                "identity": profile.identity, "calibration": profile.calibration,
                                "blind_spots": list(profile.blind_spots)}
    return report


def collect(profile: Profile, digest: str, observation_minutes: int, baseline_hours: int,
            observation_start: int | None, settle_seconds: int, prom: Prometheus | None = None,
            loki: Loki | None = None, baseline_end: int | None = None,
            experiments: Sequence[dict] = ()) -> tuple[dict, dict]:
    """Collect observation, baseline, entry-point, access-log and lifecycle evidence and build the report.

    baseline_end pins the baseline to the baseline_hours before that time instead of right before the observation.
    """
    if observation_start is None:
        end = (int(time.time()) - settle_seconds) // MINUTE * MINUTE
        start = end - observation_minutes * MINUTE
    else:
        start, end = observation_start, observation_start + observation_minutes * MINUTE
    base_end = start if baseline_end is None else baseline_end
    if base_end % MINUTE or base_end > start:
        raise ValueError("The fixed baseline must end on a whole minute, no later than the window start")
    base_start = base_end - baseline_hours * 3600
    prom = prom or connect(profile)
    if loki is None and profile.access_logs:
        loki = connect_logs(profile)
    observation = collect_resources(prom, profile, digest, start, end)
    baseline = collect_resources(prom, profile, digest, base_start, base_end)
    has_http = bool(profile.entry_points or profile.access_logs)
    http = collect_http(prom, profile, start, end, loki) if has_http else None
    http_baseline = [collect_http(prom, profile, base_start, base_end, loki)] if has_http else []
    lifecycle = collect_lifecycle(prom, profile, base_start, end)
    report = build_report(profile, digest, observation, baseline, http, http_baseline, lifecycle, experiments)
    live_window = {"observation_start": start, "observation_end": end, "baseline_start": base_start,
                   "baseline_end": base_end, "source": profile.id, "mode": "read-only queries",
                   "window_kind": "lookback" if observation_start is None else "specific",
                   "baseline_kind": "lookback" if baseline_end is None else "fixed"}
    return report, live_window
