"""Closed operator-owned metadata read policy; pure planning and projection.

No credential discovery, subprocess or HTTP dispatch. Runtime acquisition is a
separate operator action. SHA256 identifies bytes, not the actor/source truth.
"""
from __future__ import annotations

import json
from pathlib import Path
import re

from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ingestion import lab_domain_observer as o
from chaosgen.ingestion import lab_domain_source as s

SCHEMA = "lab-domain-operator-read-plan/1"
PROVENANCE = "operator_supplied_projection"
ENDPOINTS = {"prometheus": "http://10.50.1.220:9090", "loki": "http://10.50.1.220:3100"}
API_SERVER = "https://10.50.1.210:6443"
KINDS = o.KINDS - {"vm_container"}
LABELS = s.LABELS | {"app"}
PLAN_FIELDS = {"schema", "run_id", "phase", "challenge", "namespace", "context",
               "api_server", "endpoints", "support_start", "support_end", "reads"}
ENTRY_FIELDS = {"name", "kind", "resource", "selector", "allowed_labels"}
ROOT = Path(__file__).resolve().parents[2]
CODE = ("chaosgen/ingestion/lab_domain_read_policy.py",
        "chaosgen/ingestion/lab_domain_observer.py", "chaosgen/ingestion/lab_domain_source.py",
        "chaosgen/ingestion/lab_domain_bundle.py")


def code_hashes():
    return {name: b.file_digest(ROOT / name) for name in CODE}


def validate_plan(plan):
    o.closed(plan, PLAN_FIELDS)
    if plan["schema"] != SCHEMA or plan["phase"] not in {"before", "after"}:
        raise ValueError("Operator read schema/phase required")
    for name in ("run_id", "challenge", "namespace", "context"):
        s.bounded_name(plan[name])
    if plan["api_server"] != API_SERVER or plan["endpoints"] != ENDPOINTS:
        raise ValueError("Exact registered lab authorities required")
    start, end = (s.timestamp(plan[key]) for key in ("support_start", "support_end"))
    if not b.PROTECTED[-1][1] <= start < end or end - start > 86400:
        raise ValueError("Post-holdout bounded support window required")
    reads = plan["reads"]
    if not isinstance(reads, list) or not 0 < len(reads) <= o.MAX_READS // 2:
        raise ValueError("Bounded nonempty named read inventory required")
    seen = set()
    for entry in reads:
        o.closed(entry, ENTRY_FIELDS)
        s.bounded_name(entry["name"])
        if entry["name"] in seen or entry["kind"] not in KINDS:
            raise ValueError("Unique supported read names required")
        seen.add(entry["name"])
        labels = entry["allowed_labels"]
        if not isinstance(labels, list) or len(set(labels)) != len(labels) or set(labels) - LABELS:
            raise ValueError("Closed approved metadata label inventory required")
        request_for(entry, plan)
    if len(b.canonical(plan)) > o.MAX_BYTES:
        raise ValueError("Operator plan byte limit")
    return plan


def request_for(entry, plan):
    kind = entry["kind"]
    if kind in {"prometheus_series", "loki_series"}:
        selector = entry["selector"]
        if entry["resource"] != "" or not isinstance(selector, str) or len(selector) > 2048 or not o.SELECTOR.fullmatch(selector):
            raise ValueError("Finite exact equality selector required")
        if (kind == "loki_series") != selector.startswith("{"):
            raise ValueError("Named metric or Loki label selector required")
        bound = dict(re.findall(r'([a-zA-Z_][a-zA-Z0-9_]*)="([A-Za-z0-9_.:/-]+)"', selector))
        if not set(bound) <= set(entry["allowed_labels"]) or (kind == "loki_series" and bound.get("namespace") != plan["namespace"]):
            raise ValueError("Selector must bind approved source labels")
        service = "prometheus" if kind == "prometheus_series" else "loki"
        return {"method": "GET", "service": service, "path": "/api/v1/series" if service == "prometheus" else "/loki/api/v1/series",
                "params": {"match[]": selector, "start": plan["support_start"], "end": plan["support_end"]}}
    if entry["selector"] != "" or entry["allowed_labels"]:
        raise ValueError("Unexpected selector/labels")
    if kind in {"flags", "buildinfo"}:
        if entry["resource"] != "":
            raise ValueError("Unexpected metadata resource")
        return {"method": "GET", "service": "prometheus", "path": "/api/v1/status/" + kind, "params": {}}
    if kind not in {"namespace", "deployment", "replicaset", "pod"}:
        raise ValueError("Unknown named GET resource")
    name = s.bounded_name(entry["resource"])
    if kind == "namespace":
        if name != plan["namespace"]:
            raise ValueError("Namespace anchor mismatch")
        path = "/api/v1/namespaces/" + name
    else:
        prefix = "/api/v1/" if kind == "pod" else "/apis/apps/v1/"
        path = prefix + "namespaces/" + plan["namespace"] + "/" + {"pod": "pods", "deployment": "deployments", "replicaset": "replicasets"}[kind] + "/" + name
    return {"method": "GET", "service": "kubernetes", "path": path, "params": {}}


def planned_requests(plan):
    validate_plan(plan)
    requests = [request_for(entry, plan) for entry in plan["reads"]]
    if len({b.digest(request) for request in requests}) != len(requests):
        raise ValueError("Duplicate read request")
    return requests


def kubectl_argv(plan, entry, *, binary, kubeconfig):
    validate_plan(plan)
    if entry not in plan["reads"]:
        raise ValueError("Unregistered Kubernetes read entry")
    request = request_for(entry, plan)
    if request["service"] != "kubernetes":
        raise ValueError("Named Kubernetes GET required")
    binary, kubeconfig = Path(binary), Path(kubeconfig)
    if not binary.is_absolute() or not kubeconfig.is_absolute():
        raise ValueError("Operator-local absolute executable/config references required")
    return [str(binary), "--kubeconfig", str(kubeconfig), "--context", plan["context"],
            "--server", plan["api_server"], "--request-timeout=10s", "get", "--raw", request["path"]]


def parse_raw(payload):
    if not isinstance(payload, bytes) or len(payload) > o.MAX_BYTES:
        raise ValueError("Bounded raw response bytes required")
    try:
        return json.loads(payload, object_pairs_hook=s.unique_object,
                          parse_constant=lambda value: (_ for _ in ()).throw(ValueError("Nonfinite JSON")))
    except (ValueError, UnicodeError):
        raise ValueError("Invalid metadata JSON") from None


def project_response(plan, entry, payload):
    validate_plan(plan)
    if entry not in plan["reads"]:
        raise ValueError("Unregistered read entry")
    raw = parse_raw(payload)
    try:
        value = o.project(entry["kind"], raw, namespace=plan["namespace"], allowed_labels=entry["allowed_labels"])
    except (KeyError, TypeError, ValueError, IndexError):
        raise ValueError("Metadata projection rejected") from None
    return value


def projected_document(plan, raw_responses):
    """Fixture input only: project exact named responses with no live dispatch."""
    planned_requests(plan)
    if not isinstance(raw_responses, dict) or set(raw_responses) != {x["name"] for x in plan["reads"]}:
        raise ValueError("Exact response inventory required")
    values = [{"name": entry["name"], "kind": entry["kind"],
               "value": project_response(plan, entry, raw_responses[entry["name"]])} for entry in plan["reads"]]
    if sum(len(value) for value in raw_responses.values()) > o.TOTAL_BYTES or len(b.canonical(values)) > o.TOTAL_BYTES:
        raise ValueError("Total metadata byte limit")
    return {"schema": "lab-domain-operator-projection-fixture/1", "provenance": "synthetic_fixture",
            "plan_sha256": b.digest(plan), "code_sha256": code_hashes(), "projections": values,
            "live_proof": False, "execution_authorized": False}
