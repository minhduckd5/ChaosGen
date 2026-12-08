"""Read-only live collection from the approved lab Prometheus for the evidence pipeline.

collect_resources: a lab-pod-resource-capture/1 file for the 12 Online Boutique services. Pods are bound
to services through kube-state-metrics (Ready pod -> ReplicaSet -> Deployment) and to a pod-level cgroup.
Identity is read before and after the range queries, and the capture is refused if it changed.

collect_lifecycle: a lab-pod-lifecycle/1 file of every pod per service and its container restarts.

collect_throttling: a lab-cpu-throttling/1 file (share of CFS periods throttled per service and minute).

collect_http: a lab-http-evidence/1 file (request rate, error rate, p95 latency) for the frontend HTTP
and checkoutservice RPC entry points.

Only /api/v1/query and /api/v1/query_range are used. Nothing here changes lab state.
"""
from __future__ import annotations

import json
import math
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass

from chaosgen.evaluation.cpu_throttling import MAX_POINTS as THROTTLE_MAX_POINTS, SCHEMA as THROTTLE_SCHEMA
from chaosgen.evaluation.http_evidence import MAX_POINTS, MINUTE, SCHEMA as HTTP_SCHEMA, load as load_http
from chaosgen.evaluation.pod_lifecycle import SCHEMA as LIFECYCLE_SCHEMA
from chaosgen.ml.frozen_capture import MAX_BINS, METRICS, SCHEMA

PROVENANCE = "verified-synthetic-lab-live-aggregate"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


@dataclass(frozen=True)
class LabSystem:
    """The built-in Boutique lab: the one system analyzed without a Connect profile, read through the pinned source.

    Kept on purpose while the thesis evidence (Pack C, 12d, 12f) depends on this exact path; other Kubernetes
    apps are analyzed through a Connect profile with container units instead."""
    id: str
    name: str
    namespace: str
    roster: tuple[str, ...]
    http_service: str   # the HTTP entry point (OpenTelemetry service_name)
    rpc_service: str    # the gRPC entry point


BOUTIQUE = LabSystem(
    id="boutique-lab", name="Boutique lab", namespace="default",
    roster=("adservice", "cartservice", "checkoutservice", "currencyservice", "emailservice", "frontend",
            "loadgenerator", "paymentservice", "productcatalogservice", "recommendationservice",
            "redis-cart", "shippingservice"),
    http_service="frontend", rpc_service="checkoutservice")
ROSTER = BOUTIQUE.roster
NAMESPACE = BOUTIQUE.namespace
MAX_RESPONSE = 6 * 1024 * 1024
RESOURCE_METRICS = tuple(m for m in METRICS if not m.startswith("container_network"))
NETWORK_METRICS = tuple(m for m in METRICS if m.startswith("container_network"))


class Prometheus:
    def __init__(self, origin: str, opener=None):
        self.origin = origin.rstrip("/")
        self.opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def get(self, path: str, params: dict, cap: int = MAX_RESPONSE) -> dict:
        if path not in ("/api/v1/query", "/api/v1/query_range"):
            raise ValueError("Only read-only query endpoints are allowed")
        url = self.origin + path + "?" + urllib.parse.urlencode({**params, "timeout": "10s"})
        with self.opener.open(url, timeout=15) as reply:
            raw = reply.read(cap + 1)
        if len(raw) > cap:
            raise ValueError("Prometheus response exceeds the read bound")
        body = json.loads(raw)
        if body.get("status") != "success" or body.get("warnings") or body.get("infos"):
            raise ValueError("Prometheus query failed or warned")
        return body

    def vector(self, expression: str, at: int | None = None) -> list:
        params = {"query": expression} if at is None else {"query": expression, "time": at}
        data = self.get("/api/v1/query", params, 1 << 20)["data"]
        if data["resultType"] != "vector":
            raise ValueError("Expected a vector result")
        return data["result"]


def inventory(prom: Prometheus, roster=ROSTER, at: int | None = None) -> dict:
    """Ready pods bound to exactly one service and one pod-level cgroup at `at` (default now).

    Ambiguity is an error. A past window must be bound at its own end: binding today's pod left services
    replaced since then with no samples (12d, 2026-11-26: 143 unknown verdicts in 30 quiet windows).
    """
    pods = "^(" + "|".join(map(re.escape, roster)) + ")-[a-z0-9]+-[a-z0-9]+$"
    flt = f'namespace="{NAMESPACE}",pod=~{json.dumps(pods)}'
    deployments = "^(" + "|".join(map(re.escape, roster)) + ")$"
    kube = prom.vector(f'max by(namespace,pod,uid,node)(kube_pod_info{{{flt}}}) and on(namespace,pod) '
                       f'(max by(namespace,pod)(kube_pod_status_ready{{{flt},condition="true"}}) == 1)', at)
    owners = prom.vector(f'max by(namespace,pod,owner_name)(kube_pod_owner{{{flt},owner_kind="ReplicaSet",owner_is_controller="true"}})', at)
    controllers = prom.vector('max by(namespace,replicaset,owner_name)(kube_replicaset_owner{namespace="%s",'
                              'owner_kind="Deployment",owner_is_controller="true",owner_name=~%s})' % (NAMESPACE, json.dumps(deployments)), at)
    roots = prom.vector(f'max by(namespace,pod,node,id)(container_memory_working_set_bytes{{{flt},container="",'
                        'job=~"k3s-cadvisor.*",id=~".*pod[^/]+[.]slice"})', at)
    bindings = {}
    for row in kube:
        label = row["metric"]
        if not all(isinstance(label.get(k), str) and label[k] for k in ("namespace", "pod", "uid", "node")):
            continue
        replicasets = {x["metric"].get("owner_name") for x in owners if x["metric"].get("pod") == label["pod"]}
        services = {x["metric"].get("owner_name") for x in controllers if x["metric"].get("replicaset") in replicasets}
        cgroups = {x["metric"].get("id") for x in roots if x["metric"].get("pod") == label["pod"]
                   and x["metric"].get("node") == label["node"]}
        if len(replicasets) != 1 or len(services) != 1 or len(cgroups) != 1 or None in cgroups:
            continue
        service, root = next(iter(services)), next(iter(cgroups))
        uid = label["uid"]
        if service not in roster or service in bindings or not any(u in root for u in (uid, uid.replace("-", "_"))):
            raise ValueError("Ambiguous service or cgroup identity")
        bindings[service] = {"namespace": label["namespace"], "pod": label["pod"], "uid": uid,
                             "node": label["node"], "pod_cgroup_id": root}
    return bindings


def _resource_expression(metric: str, bindings: dict, clock: bool) -> str:
    parts = []
    for b in bindings.values():
        exact = ",".join(f"{k}={json.dumps(b[k])}" for k in ("namespace", "node", "pod"))
        parts.append(f'{metric}{{{exact},job=~"k3s-cadvisor.*",container="",id={json.dumps(b["pod_cgroup_id"])}}}')
    union = " or ".join(parts)
    group = "job,instance,namespace,pod,node,id"
    if clock:
        body = " or ".join(f'label_replace(timestamp({p}),"source_metric","{metric}","",".*")' for p in parts)
        return f"min by ({group},source_metric) ({body})"
    return f'max by ({group},source_metric) (label_replace(({union}),"source_metric","{metric}","__name__",".*"))'


def _network_expression(metric: str, bindings: dict, clock: bool) -> str:
    parts = []
    for b in bindings.values():
        exact = ",".join(f"{k}={json.dumps(b[k])}" for k in ("namespace", "node", "pod"))
        parts.append(f'{metric}{{{exact},job=~"k3s-cadvisor.*"}}')
    group = "namespace,pod,node,source_metric"
    if clock:
        body = " or ".join(f'label_replace(timestamp({p}),"source_metric","{metric}","",".*")' for p in parts)
        return f"min by ({group}) ({body})"
    union = " or ".join(parts)
    return f'sum by ({group}) (label_replace(({union}),"source_metric","{metric}","__name__",".*"))'


def collect_resources(prom: Prometheus, start: int, end: int, roster=ROSTER) -> dict:
    if start % 60 or end % 60 or not 0 < end - start <= MAX_BINS * 60:
        raise ValueError("Use a minute-aligned window of at most 24 hours per capture")
    before = inventory(prom, roster, at=end)
    missing = sorted(set(roster) - set(before))
    if missing:
        raise ValueError("Ready identity missing for: " + ", ".join(missing))
    items, by_pod = [], {b["pod"]: b for b in before.values()}
    plan = [("resources", _resource_expression, RESOURCE_METRICS), ("network", _network_expression, NETWORK_METRICS)]
    for role, build, metrics in plan:
        for clock in (False, True):
            for metric in metrics:
                query = {"query": build(metric, before, clock), "start": start - 360, "end": end, "step": 60}
                body = prom.get("/api/v1/query_range", query)
                if body["data"]["resultType"] != "matrix":
                    raise ValueError("Expected a matrix result")
                for row in body["data"]["result"]:
                    labels = row["metric"]
                    keep = {k: labels[k] for k in ("namespace", "pod", "node", "source_metric", *(("id",) if role == "resources" else ()))}
                    ident = by_pod[keep["pod"]]
                    if (keep["namespace"], keep["node"]) != (ident["namespace"], ident["node"]) or keep["source_metric"] != metric:
                        raise ValueError("Series identity differs from the bound pod")
                    if role == "resources" and keep["id"] != ident["pod_cgroup_id"]:
                        raise ValueError("Series cgroup differs from the bound pod")
                    row["metric"] = keep
                items.append({"role": role + ("_clock" if clock else ""), "response": body})
    if inventory(prom, roster, at=end) != before:
        raise ValueError("Pod identity changed during the capture. Nothing was written.")
    return {"schema": SCHEMA, "bindings": before, "source_provenance": PROVENANCE,
            "support_start": start - 360, "analysis_start": start, "analysis_end": end, "items": items}



HTTP = f'service_name="{BOUTIQUE.http_service}"'
RPC = f'service_name="{BOUTIQUE.rpc_service}"'
HC, HB = "http_server_request_duration_seconds_count", "http_server_request_duration_seconds_bucket"
RC, RB = "rpc_server_call_duration_seconds_count", "rpc_server_call_duration_seconds_bucket"
# Lab scrape interval is 30 s: a 1m rate window holds two samples and drops whole minutes of
# 5xx to zero (2026-11-25: 1.667, 0.0, 1.867 errors/s while Loki logged 14 errors in the zero minute).
# Prometheus guidance is at least 4x the scrape interval.
RATE_WINDOW = "2m"
REQUEST = f"(sum by (service_name) (rate({HC}{{{HTTP}}}[{RATE_WINDOW}])) or sum by (service_name) (rate({RC}{{{RPC}}}[{RATE_WINDOW}])))"
# Zero-fill so a healthy minute is an explicit zero and not a missing sample.
ERRORS = (f'(sum by (service_name) (rate({HC}{{{HTTP},http_response_status_code=~"5.."}}[{RATE_WINDOW}]))'
          f' or sum by (service_name) (rate({RC}{{{RPC},rpc_response_status_code!="OK"}}[{RATE_WINDOW}]))'
          f" or ({REQUEST} * 0))")
# 4xx exist only on the HTTP entry point; zero-filled from HTTP traffic so the gRPC service gets no series.
CLIENT_ERRORS = (f'(sum by (service_name) (rate({HC}{{{HTTP},http_response_status_code=~"4.."}}[{RATE_WINDOW}]))'
                 f" or (sum by (service_name) (rate({HC}{{{HTTP}}}[{RATE_WINDOW}])) * 0))")
LATENCY = (f"(histogram_quantile(0.95, sum by (service_name, le) (rate({HB}{{{HTTP}}}[{RATE_WINDOW}])))"
           f" or histogram_quantile(0.95, sum by (service_name, le) (rate({RB}{{{RPC}}}[{RATE_WINDOW}]))))")
QUERIES = {"request_rate": REQUEST, "error_rate": ERRORS, "client_error_rate": CLIENT_ERRORS, "latency_p95": LATENCY}
MAX_HTTP_RESPONSE = 4 * 1024 * 1024


def collect_lifecycle(prom: Prometheus, start: int, end: int, roster=ROSTER) -> dict:
    """Every pod of each service seen in (start, end] and the minutes its containers restarted.

    collect_resources pins the pod running now, so a pod replaced earlier in the window is otherwise unseen.
    """
    if start % MINUTE or end % MINUTE or not 0 < end - start or (end - start) // MINUTE > MAX_POINTS:
        raise ValueError("Use a minute-aligned window within the bounded point count")
    pods = "^(" + "|".join(map(re.escape, roster)) + ")-[a-z0-9]+-[a-z0-9]+$"
    flt = f'namespace="{NAMESPACE}",pod=~{json.dumps(pods)}'
    service_of = lambda pod: re.match(pods, pod).group(1)
    query = lambda expr: prom.get("/api/v1/query_range", {"query": expr, "start": start + MINUTE, "end": end,
                                                          "step": MINUTE})["data"]["result"]
    services = {name: {"pods": [], "restarts": []} for name in roster}
    for row in query(f"max by(pod,uid)(kube_pod_info{{{flt}}})"):
        ticks = [int(float(t)) for t, _ in row["values"] if int(float(t)) % MINUTE == 0]
        if ticks:
            services[service_of(row["metric"]["pod"])]["pods"].append(
                {"pod": row["metric"]["pod"], "uid": row["metric"]["uid"],
                 "first_minute_end": min(ticks), "last_minute_end": max(ticks)})
    for row in query(f"max by(pod,container)(kube_pod_container_status_restarts_total{{{flt}}})"):
        values = [(int(float(t)), float(v)) for t, v in row["values"]]
        for (_, before), (tick, now) in zip(values, values[1:]):
            if now > before and tick % MINUTE == 0:
                services[service_of(row["metric"]["pod"])]["restarts"].append(
                    {"pod": row["metric"]["pod"], "container": row["metric"].get("container", ""),
                     "minute_end": tick, "count": int(now - before)})
    for row in services.values():
        row["pods"].sort(key=lambda p: (p["first_minute_end"], p["pod"]))
        row["restarts"].sort(key=lambda e: (e["minute_end"], e["pod"]))
    return {"schema": LIFECYCLE_SCHEMA, "source_provenance": PROVENANCE, "start": start, "end": end,
            "services": services}


def collect_throttling(prom: Prometheus, start: int, end: int, roster=ROSTER) -> dict:
    """Per service and minute, the share of CFS periods throttled (the highest of its pods in that minute)."""
    if start % MINUTE or end % MINUTE or not 0 < end - start or (end - start) // MINUTE > THROTTLE_MAX_POINTS:
        raise ValueError("Use a minute-aligned window within the bounded point count")
    pods = "^(" + "|".join(map(re.escape, roster)) + ")-[a-z0-9]+-[a-z0-9]+$"
    flt = f'namespace="{NAMESPACE}",pod=~{json.dumps(pods)},container!="",job=~"k3s-cadvisor.*"'
    share = (f"sum by (pod) (rate(container_cpu_cfs_throttled_periods_total{{{flt}}}[{RATE_WINDOW}]))"
             f" / sum by (pod) (rate(container_cpu_cfs_periods_total{{{flt}}}[{RATE_WINDOW}]))")
    rows = prom.get("/api/v1/query_range", {"query": share, "start": start + MINUTE, "end": end,
                                            "step": MINUTE})["data"]["result"]
    by_minute: dict[str, dict[int, float]] = {name: {} for name in roster}
    for row in rows:
        service = re.match(pods, row["metric"].get("pod", ""))
        if service is None:
            raise ValueError("Throttling series outside the roster")
        minutes = by_minute[service.group(1)]
        for stamp, value in row["values"]:
            tick, number = int(float(stamp)), float(value)
            if tick % MINUTE == 0 and start < tick <= end and math.isfinite(number):
                minutes[tick] = max(minutes.get(tick, 0.0), min(1.0, max(0.0, number)))
    return {"schema": THROTTLE_SCHEMA, "source_provenance": PROVENANCE, "start": start, "end": end,
            "services": {name: [[t, v] for t, v in sorted(m.items())] for name, m in by_minute.items()}}


def collect_http(origin: str, start: int, end: int, provenance: str = PROVENANCE, *, opener=None) -> dict:
    if start % MINUTE or end % MINUTE or not 0 < end - start <= 7 * 24 * 3600:
        raise ValueError("Use a minute-aligned window of at most seven days")
    if (end - start) // MINUTE + 6 > MAX_POINTS:
        raise ValueError("Window exceeds the bounded point count")
    opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    services: dict[str, dict] = {}
    for signal, expression in QUERIES.items():
        query = urllib.parse.urlencode({"query": expression, "start": start - 360, "end": end,
                                        "step": MINUTE, "timeout": "10s"})
        with opener.open(origin.rstrip("/") + "/api/v1/query_range?" + query, timeout=15) as reply:
            raw = reply.read(MAX_HTTP_RESPONSE + 1)
        if len(raw) > MAX_HTTP_RESPONSE:
            raise ValueError("Prometheus response exceeds the read bound")
        body = json.loads(raw)
        if body.get("status") != "success" or body.get("warnings") or body["data"]["resultType"] != "matrix":
            raise ValueError("Prometheus query failed or warned")
        for row in body["data"]["result"]:
            name = row["metric"].get("service_name")
            if not isinstance(name, str) or name in ("", "None"):
                raise ValueError("Series without a service name")
            points = []
            for stamp, value in row["values"]:
                number = float(value)
                # histogram_quantile yields NaN for idle minutes; leave those minutes as gaps.
                if (math.isfinite(number) and number >= 0 and int(stamp) % MINUTE == 0
                        and start - 360 < int(stamp) <= end):
                    points.append([int(stamp), number])
            services.setdefault(name, {})[signal] = points
    if not services:
        raise ValueError("No entry-point series found for the window")
    document = {"schema": HTTP_SCHEMA, "source_provenance": provenance, "support_start": start - 360,
                "analysis_start": start, "analysis_end": end, "services": services}
    load_http(document)  # fail here rather than in the report
    return document
