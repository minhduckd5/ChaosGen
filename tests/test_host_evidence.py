"""Host-identity system profiles: pinning, validation and end-to-end triage on synthetic Prometheus data."""
import json
import math

import pytest

from chaosgen.ingestion import host_evidence, system_profiles

PROFILE = "a1b2c3d4e5f6"
START = 1_795_000_020 // 60 * 60          # observation start, minute aligned
STEP_FROM, STEP_TO = START + 300, START + 600
RESTART_AT = START + 420


HEAP_PRESSURE: dict = {}   # empty: this JVM exports no heap-pressure series (older Micrometer)
CONNTRACK: dict = {}       # empty: node_exporter without the conntrack collector


def _value(query: str, t: int) -> float | None:
    wobble = 1 + 0.02 * math.sin(t / 600)
    small = HEAP_PRESSURE and STEP_FROM < t <= STEP_TO   # -Xmx36m: the heap stays full after every collection
    if "node_nf_conntrack_entries" in query:   # S2: a surge fills the frontend's table; the backend stays low
        full = CONNTRACK and "10.50.1.230" in query and STEP_FROM < t <= STEP_TO
        return (1.0 if full else 0.004 * wobble) if CONNTRACK else None
    if "jvm_memory_usage_after_gc" in query:
        return (1.0 if small else 0.075 * wobble) if HEAP_PRESSURE else None
    if "jvm_gc_pause_seconds_count" in query:
        return (3.4 if small else 0.4 * wobble) if HEAP_PRESSURE else None   # the query's own result: runs per minute
    if "jvm_memory_max_bytes" in query:
        return (36.5e6 if small else 778.5e6) if HEAP_PRESSURE else None
    if "histogram_quantile" in query:
        return None                         # histogram not enabled yet
    if "SERVER_ERROR" in query:
        return 2 / 60 if STEP_FROM < t <= STEP_TO else 0.0
    if "http_server_requests_seconds_count" in query:
        return 2 / 60
    if "process_start_time_seconds" in query:
        return 1_790_000_000.0 if t < RESTART_AT else 1_790_000_500.0
    if "node_boot_time_seconds" in query:
        return 1_789_000_000.0
    if "process_cpu_usage" in query:
        return (0.6 if STEP_FROM < t <= STEP_TO else 0.1) * wobble
    if "jvm_memory_used_bytes" in query:
        return (200e6 if '"heap"' in query else 90e6) * wobble
    if "jvm_threads_live_threads" in query:
        return 30.0
    if "node_cpu_seconds_total" in query:
        return 0.2 * wobble
    if "MemTotal" in query:
        return 1.5e9 * wobble
    if "network" in query:
        return 4000.0 * wobble
    raise AssertionError("unexpected query " + query)


class FakePrometheus:
    def __init__(self):
        self.queries = []

    def get(self, path, params, cap=None):
        assert path == "/api/v1/query_range" and params["step"] == 60
        self.queries.append(params["query"])
        ticks = range(params["start"] // 60 * 60, params["end"] + 1, 60)
        values = [[t, str(v)] for t in ticks if (v := _value(params["query"], t)) is not None]
        result = [{"metric": {}, "values": values}] if values else []
        return {"status": "success", "data": {"resultType": "matrix", "result": result}}


def plan12_host(prometheus_url="http://127.0.0.1:19090", **telemetry) -> dict:
    """A saved Bare Metal profile as the Settings form stores it (Plan12 native client-server)."""
    base = {
        "enabled": True, "scrape_interval_seconds": 15,
        "rate_window": "1m", "retention_days": 7, "baseline_hours": 2, "error_floor_per_minute": 0.5,
        "units": [
            {"name": "frontend-host", "resources": "node_exporter", "job": "nodes", "instance": "10.50.1.230:9100"},
            {"name": "backend-jvm", "resources": "jvm_actuator", "job": "petclinic", "instance": "10.50.1.231:9001"},
            {"name": "backend-host", "resources": "node_exporter", "job": "nodes", "instance": "10.50.1.231:9100"},
        ],
        "entry_points": [{"name": "backend-api", "job": "petclinic", "instance": "", "exclude_uri": "/actuator.*"}],
        "blind_spots": ["nginx on VM230 exposes no metrics."],
    }
    return {"profile_id": PROFILE, "name": "plan12", "architecture": "client_server", "environment": "bare_metal",
            "prometheus_url": prometheus_url, "telemetry": {**base, **telemetry}}


def test_form_profile_builds_and_digest_tracks_edits():
    profile, digest = system_profiles.from_host_profile(plan12_host())
    assert profile.identity == "host" and profile.source.origin == "http://127.0.0.1:19090"
    assert [u.name for u in profile.units] == ["frontend-host", "backend-jvm", "backend-host"]
    assert profile.impact.error_floor_per_second == pytest.approx(0.5 / 60)
    assert profile.retention_seconds == 7 * 86400 and profile.site == "bare_metal"
    _, edited = system_profiles.from_host_profile(plan12_host(baseline_hours=3))
    assert edited != digest


def test_disabled_telemetry_is_not_a_system():
    with pytest.raises(ValueError, match="not enabled"):
        system_profiles.from_host_profile(plan12_host(enabled=False))


def test_non_loopback_profile_url_is_refused():
    with pytest.raises(ValueError) as caught:
        system_profiles.from_host_profile(plan12_host(prometheus_url="http://10.50.1.232:9090"))
    assert "source.origin" in system_profiles.problem(caught.value)


@pytest.mark.parametrize("telemetry, where", [
    ({"rate_window": "1m", "scrape_interval_seconds": 30}, "four scrapes"),
    ({"units": [{"name": "x", "resources": "node_exporter", "job": "nodes", "instance": 'x"}or vector(1)'}]}, "units.0.selector"),
    ({"units": [{"name": "Frontend Host", "resources": "node_exporter", "job": "nodes", "instance": "a:1"}]}, "units.0.name"),
    ({"units": []}, "units"),
    ({"baseline_hours": 200}, "baseline_hours"),
])
def test_invalid_form_values_are_reported(telemetry, where):
    with pytest.raises(ValueError) as caught:
        system_profiles.from_host_profile(plan12_host(**telemetry))
    assert where in system_profiles.problem(caught.value)
    assert "vector(1)" not in system_profiles.problem(caught.value)


def _report():
    profile, digest = system_profiles.from_host_profile(plan12_host())
    prom = FakePrometheus()
    report, window = host_evidence.collect(profile, digest, 30, 2, START, 120, prom=prom)
    json.dumps(report, allow_nan=False)
    return report, window, prom


def test_queries_are_read_only_and_scoped_to_profile_labels():
    _, _, prom = _report()
    for query in prom.queries:
        assert 'job="nodes"' in query or 'job="petclinic"' in query
        assert "{}" not in query


def test_end_to_end_triage_on_host_units():
    report, window, _ = _report()
    assert report["resource_scope"] == "host"
    assert report["system_profile"]["id"] == PROFILE and report["system_profile"]["calibration"] == "provisional"
    assert window["source"] == PROFILE and window["observation_end"] == START + 1800
    services = {row["service"]: row for row in report["services"]}
    assert set(services) == {"frontend-host", "backend-jvm", "backend-host"}
    assert set(services["backend-jvm"]["signals"]) == {"jvm_cpu", "jvm_heap_used", "jvm_nonheap_used", "jvm_threads"}
    assert set(services["frontend-host"]["signals"]) == {"host_cpu_busy", "host_memory_used", "host_rx_bytes", "host_tx_bytes"}
    jvm = {d["signal"] for d in services["backend-jvm"]["triage"]["deviations"]}
    assert {"jvm_cpu", "restarts"} <= jvm
    assert services["backend-jvm"]["pod_lifecycle"]["event_count"] == 1
    assert not services["frontend-host"]["triage"]["deviations"]


def test_conntrack_fill_is_an_optional_host_signal_with_an_absolute_floor(monkeypatch):
    """S2 c50ed606: the frontend's conntrack table filled while rx/tx only rose; the fill share names the cause."""
    monkeypatch.setitem(CONNTRACK, "on", True)
    report, _, prom = _report()
    assert any("node_nf_conntrack_entries_limit" in q for q in prom.queries)
    services = {row["service"]: row for row in report["services"]}
    assert "host_conntrack_fill" in services["frontend-host"]["signals"]
    assert "host_conntrack_fill" in {d["signal"] for d in services["frontend-host"]["triage"]["deviations"]}
    assert "host_conntrack_fill" not in {d["signal"] for d in services["backend-host"]["triage"]["deviations"]}
    assert host_evidence.UNITS["host_conntrack_fill"] == "share"


def test_heap_pressure_is_a_jvm_signal_with_absolute_floors(monkeypatch):
    """Track A: heap usage fell while the heap limit did; only "full after GC" and the GC rate show the cause."""
    monkeypatch.setitem(HEAP_PRESSURE, "on", True)
    report, _, _ = _report()
    jvm = {row["service"]: row for row in report["services"]}["backend-jvm"]
    assert {"jvm_heap_after_gc", "jvm_gc_per_minute", "jvm_heap_max"} <= set(jvm["signals"])
    flagged = {d["signal"] for d in jvm["triage"]["deviations"]}
    assert {"jvm_heap_after_gc", "jvm_gc_per_minute"} <= flagged
    assert "jvm_heap_max" not in flagged                 # a smaller limit is shown, never a rise
    after = jvm["signals"]["jvm_heap_after_gc"]
    assert after["unit"] == "share" and after["baseline_comparison"]["reference_high"] == 0.5
    assert jvm["signals"]["jvm_gc_per_minute"]["baseline_comparison"]["reference_high"] == 2.0
    assert jvm["signals"]["jvm_heap_max"]["minimum"]["value"] == pytest.approx(36.5e6)


def test_low_traffic_outage_is_user_impact_and_missing_latency_is_reported():
    report, _, _ = _report()
    impact = report["user_impact"]
    assert impact["status"] == "evaluated"
    errors = [w for w in impact["windows"] if w["signal"] == "error_rate"]
    assert errors and errors[0]["minutes"] >= 2
    assert impact["baseline_screen"]["error_floor"] == pytest.approx(0.5 / 60)
    assert "latency_p95" in report["unavailable_inputs"]


def test_capture_from_another_profile_is_refused():
    profile, digest = system_profiles.from_host_profile(plan12_host())
    capture = host_evidence.collect_resources(FakePrometheus(), profile, digest, START, START + 600)
    with pytest.raises(ValueError, match="this system profile"):
        host_evidence.window({**capture, "profile_sha256": "0" * 64}, profile, digest)


NGINX = {"name": "frontend-nginx", "kind": "nginx_alloy", "job": "alloy", "instance": "10.50.1.230:12345",
         "exclude_uri": "/actuator.*"}  # the form's default URI filter survives a kind switch


def test_nginx_alloy_entry_point_reads_alloy_access_log_metrics():
    from chaosgen.ingestion.host_evidence import http_queries

    profile, _ = system_profiles.from_host_profile(
        plan12_host(entry_points=plan12_host()["telemetry"]["entry_points"] + [NGINX]))
    nginx = profile.entry_points[1]
    assert (nginx.kind, nginx.exclude_uri) == ("nginx_alloy", None)
    queries = http_queries(nginx, "1m")
    sel = '{instance="10.50.1.230:12345",job="alloy"}'
    assert queries["request_rate"] == f"sum(rate(loki_process_custom_nginx_api_requests_total{sel}[1m]))"
    assert f"loki_process_custom_nginx_api_server_errors_total{sel}" in queries["error_rate"] and "* 0" in queries["error_rate"]
    assert f"loki_process_custom_nginx_api_client_errors_total{sel}" in queries["client_error_rate"]
    assert queries["latency_p95"].startswith("histogram_quantile(0.95, sum by (le) (rate(loki_process_custom_nginx_api_request_seconds_bucket")
    assert not any("uri" in q or "outcome" in q for q in queries.values())


def test_entry_points_saved_before_kinds_keep_their_digest():
    _, before = system_profiles.from_host_profile(plan12_host())
    row = {**plan12_host()["telemetry"]["entry_points"][0], "kind": "micrometer_http"}
    _, after = system_profiles.from_host_profile(plan12_host(entry_points=[row]))
    assert before == after


def test_nginx_entry_point_refuses_a_uri_filter():
    with pytest.raises(ValueError, match="no URI label"):
        system_profiles.EntryPoint(name="web", kind="nginx_alloy", selector={"job": "alloy"}, exclude_uri="/x")


def test_a_unit_that_is_down_has_no_identity_and_does_not_break_analyze():
    """plan12 2026-12-10: backend-jvm down, so its process start time had no points and Analyze raised IndexError."""
    profile, digest = system_profiles.from_host_profile(plan12_host())
    prom = FakePrometheus()
    real = prom.get

    def jvm_down(path, params, cap=None):
        if 'job="petclinic"' in params["query"]:
            return {"status": "success", "data": {"resultType": "matrix", "result": []}}
        return real(path, params, cap)

    prom.get = jvm_down
    lifecycle = host_evidence.collect_lifecycle(prom, profile, START, START + 1800)
    assert lifecycle["services"]["backend-jvm"] == {"pods": [], "restarts": []}
    assert lifecycle["services"]["frontend-host"]["pods"][0]["pod"] == "10.50.1.230:9100"
    report, _ = host_evidence.collect(profile, digest, 30, 2, START, 120, prom=prom)
    json.dumps(report, allow_nan=False)
    assert {row["service"] for row in report["services"]} >= {"frontend-host", "backend-host"}


def test_slo_limits_reach_the_analysis_and_an_unset_slo_keeps_the_digest():
    _, before = system_profiles.from_host_profile(plan12_host())
    profile, after = system_profiles.from_host_profile(plan12_host(slo_latency_p95_ms=None, slo_errors_per_minute=None))
    assert before == after and profile.impact.slo() == {}
    profile, changed = system_profiles.from_host_profile(plan12_host(slo_latency_p95_ms=500, slo_errors_per_minute=3))
    assert changed != before
    assert profile.impact.slo() == {"latency_p95": 0.5, "error_rate": pytest.approx(0.05)}
