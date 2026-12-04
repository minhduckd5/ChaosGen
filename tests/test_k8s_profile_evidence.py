"""Kubernetes analysis profiles (school monolith / modulith): pod identity, gateway login and TLS name."""
import base64
import json
import math
import ssl

import pytest

from chaosgen.ingestion import host_evidence, system_profiles

PROFILE = "5c4001a1b2c3"
START = 1_795_000_020 // 60 * 60
REPLACED_AT = START + 600          # pod a is replaced by pod b ten minutes into the observation
STEP_FROM, STEP_TO = START + 300, START + 600


def monolith(**telemetry) -> dict:
    """A saved Kubernetes Connect profile as the form stores it (school observer behind its gateway)."""
    base = {
        "enabled": True, "scrape_interval_seconds": 15, "rate_window": "1m", "retention_days": 8,
        "baseline_hours": 2, "error_floor_per_minute": 0.5,
        "units": [{"name": "petclinic", "resources": "jvm_actuator", "job": "app", "namespace": "lab-monolith"}],
        "entry_points": [{"name": "petclinic-http", "job": "app", "namespace": "lab-monolith",
                          "exclude_uri": "/actuator.*"}],
        "blind_spots": ["PostgreSQL has no metrics in the observer."],
    }
    return {"profile_id": PROFILE, "name": "school monolith", "architecture": "monolith",
            "prometheus_url": "https://127.0.0.1:19443", "prometheus_username": "aio-query",
            "prometheus_ca_file": "", "prometheus_tls_server_name": "prometheus-query.lab-obs-monolith.svc",
            "telemetry": {**base, **telemetry}}


def _value(query, t):
    wobble = 1 + 0.02 * math.sin(t / 600)
    if "histogram_quantile" in query:
        return 0.04 * wobble
    if "SERVER_ERROR" in query:
        return 0.5 if STEP_FROM < t <= STEP_TO else 0.0
    if "http_server_requests_seconds_count" in query:
        return 4.0
    if "process_cpu_usage" in query:
        return (0.7 if STEP_FROM < t <= STEP_TO else 0.1) * wobble
    if "jvm_memory_used_bytes" in query:
        return (300e6 if '"heap"' in query else 120e6) * wobble
    if "jvm_threads_live_threads" in query:
        return 40.0
    if "jvm_memory_usage_after_gc" in query or "jvm_gc_pause" in query or "jvm_memory_max_bytes" in query:
        return None                         # heap-pressure series not exported: left out, not incomplete
    raise AssertionError("unexpected query " + query)


class SchoolPrometheus:
    def __init__(self):
        self.queries = []

    def get(self, path, params, cap=None):
        query = params["query"]
        self.queries.append(query)
        ticks = range(params["start"] // 60 * 60, params["end"] + 1, 60)
        if query.startswith("max by (pod, pod_uid)"):
            result = [
                {"metric": {"pod": "petclinic-a", "pod_uid": "uid-a"},
                 "values": [[t, "1790000000"] for t in ticks if t < REPLACED_AT]},
                {"metric": {"pod": "petclinic-b", "pod_uid": "uid-b"},
                 "values": [[t, "1790000600"] for t in ticks if t >= REPLACED_AT]},
            ]
            result = [row for row in result if row["values"]]
        else:
            values = [[t, str(v)] for t in ticks if (v := _value(query, t)) is not None]
            result = [{"metric": {}, "values": values}] if values else []
        return {"status": "success", "data": {"resultType": "matrix", "result": result}}


def test_school_profile_builds_with_gateway_source():
    profile, digest = system_profiles.from_connect_profile("kubernetes", monolith())
    assert profile.identity == "kubernetes_pod" and profile.site == "kubernetes"
    assert profile.source.auth == "basic" and profile.source.username == "aio-query"
    assert profile.source.tls_server_name == "prometheus-query.lab-obs-monolith.svc"
    assert profile.units[0].selector == {"job": "app", "namespace": "lab-monolith"}
    assert len(digest) == 64


@pytest.mark.parametrize("changes, where", [
    ({"prometheus_url": "http://127.0.0.1:19443"}, "https"),               # login over plain http is refused
    ({"prometheus_url": "https://10.8.102.53:443"}, "loopback"),
    ({"prometheus_tls_server_name": "bad name;"}, "DNS name"),
])
def test_unsafe_sources_are_refused(changes, where):
    with pytest.raises(ValueError) as caught:
        system_profiles.from_connect_profile("kubernetes", {**monolith(), **changes})
    assert where in system_profiles.problem(caught.value)


def test_kubernetes_units_need_a_namespace_and_jvm_metrics():
    no_ns = monolith(units=[{"name": "petclinic", "resources": "jvm_actuator", "job": "app"}])
    with pytest.raises(ValueError, match="namespace"):
        system_profiles.from_connect_profile("kubernetes", no_ns)
    host_metrics = monolith(units=[{"name": "node", "resources": "node_exporter", "job": "app", "namespace": "x"}])
    with pytest.raises(ValueError, match="JVM"):
        system_profiles.from_connect_profile("kubernetes", host_metrics)


def test_pod_replacement_is_tracked_per_minute_and_reported():
    profile, digest = system_profiles.from_connect_profile("kubernetes", monolith())
    report, _window = host_evidence.collect(profile, digest, 30, 2, START, 120, prom=SchoolPrometheus())
    json.dumps(report, allow_nan=False)
    assert report["resource_scope"] == "pod" and report["system_profile"]["identity"] == "kubernetes_pod"
    row = report["services"][0]
    assert row["service"] == "petclinic" and row["namespace"] == PROFILE
    assert row["pod_lifecycle"]["pods_seen"] == 2
    assert [e["kind"] for e in row["pod_lifecycle"]["events"]] == ["replacement"]
    signals = {d["signal"] for d in row["triage"]["deviations"]}
    assert {"jvm_cpu", "pod_lifecycle"} <= signals                           # kept as pods: they are pods
    assert row["triage"]["verdict"] == "eligible"
    assert "latency_p95" not in report["unavailable_inputs"]                 # school apps have the histogram


def test_host_reports_restarts_instead_of_pod_lifecycle():
    from tests.test_host_evidence import START as HOST_START
    from tests.test_host_evidence import FakePrometheus, plan12_host

    profile, digest = system_profiles.from_host_profile(plan12_host())
    report, _ = host_evidence.collect(profile, digest, 30, 2, HOST_START, 120, prom=FakePrometheus())
    signals = {d["signal"] for row in report["services"] for d in row["triage"]["deviations"]}
    assert "restarts" in signals and "pod_lifecycle" not in signals


def test_login_header_comes_from_the_saved_password_only():
    profile, _ = system_profiles.from_connect_profile("kubernetes", monolith())
    with pytest.raises(ValueError, match="password"):
        host_evidence.connect(profile, password_for=lambda _id: None)
    prom = host_evidence.connect(profile, password_for=lambda _id: "s3cret")
    header = dict(prom.opener.addheaders)["Authorization"]
    assert base64.b64decode(header.split()[1]).decode() == "aio-query:s3cret"


def test_tls_is_verified_against_the_observer_name_not_the_tunnel_address(monkeypatch):
    seen = {}

    class Context:
        def wrap_socket(self, sock, server_hostname):
            seen["name"] = server_hostname
            return sock

    monkeypatch.setattr(host_evidence.socket, "create_connection", lambda *a, **k: object())
    conn = host_evidence._NamedHTTPSConnection("127.0.0.1", 19443, context=Context(),
                                               server_name="prometheus-query.lab-obs-monolith.svc")
    conn.connect()
    assert seen["name"] == "prometheus-query.lab-obs-monolith.svc"
    assert ssl.create_default_context().check_hostname is True               # default context keeps verification on
