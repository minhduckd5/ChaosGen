"""Network-path attribution: a proxy slower than the upstream it forwards to points at the path between them."""
import pandas as pd
import pytest

from chaosgen.evaluation import http_evidence
from chaosgen.ingestion import host_evidence, system_profiles
from tests.test_host_evidence import NGINX, START, FakePrometheus, _value, plan12_host

SLOW_FROM, SLOW_TO = START + 960, START + 1260  # clear of the backend-jvm error step and restart


def _profile(**nginx):
    entries = [plan12_host()["telemetry"]["entry_points"][0], {**NGINX, "upstream": "backend-api", **nginx}]
    return system_profiles.from_host_profile(plan12_host(entry_points=entries))


def _fake(callee_slow: bool, upstream_slow: bool | None = None):
    def value(query: str, t: int):
        slow = SLOW_FROM < t <= SLOW_TO
        if "nginx_api_upstream_seconds_bucket" in query:
            return None if upstream_slow is None else (0.45 if slow and upstream_slow else 0.04)
        if "nginx_api_request_seconds_bucket" in query:
            return 0.5 if slow else 0.05
        if "http_server_requests_seconds_bucket" in query:
            return 0.4 if slow and callee_slow else 0.03
        if "nginx_api_server_errors" in query or "nginx_api_client_errors" in query:
            return 0.0      # checked first: the zero-fill embeds the request counter
        if "nginx_api_requests_total" in query:
            return 2 / 60
        return _value(query, t)

    prom = FakePrometheus()
    prom.get = lambda path, params, cap=None: _answer(prom, value, params)
    return prom


def _answer(prom, value, params):
    prom.queries.append(params["query"])
    ticks = range(params["start"] // 60 * 60, params["end"] + 1, 60)
    values = [[t, str(v)] for t in ticks if (v := value(params["query"], t)) is not None]
    return {"status": "success", "data": {"resultType": "matrix",
                                          "result": [{"metric": {}, "values": values}] if values else []}}


def _paths(callee_slow: bool, upstream_slow: bool | None = None):
    profile, digest = _profile()
    report, _ = host_evidence.collect(profile, digest, 30, 2, START, 120, prom=_fake(callee_slow, upstream_slow))
    return report["network_paths"]


def test_proxy_slow_while_upstream_is_fine_points_at_the_path():
    [finding] = _paths(callee_slow=False)
    assert (finding["caller"], finding["callee"], finding["status"]) == ("frontend-nginx", "backend-api", "path_suspected")
    assert (finding["first_minute_end"], finding["last_minute_end"]) == (SLOW_FROM + 60, SLOW_TO)
    assert finding["caller_peak"] == pytest.approx(0.5) and finding["callee_peak"] == pytest.approx(0.03)
    assert finding["units"] == [] and finding["caller_upstream_peak"] is None


def test_proxy_upstream_time_covering_the_delay_keeps_the_path():
    [finding] = _paths(callee_slow=False, upstream_slow=True)
    assert finding["status"] == "path_suspected" and finding["caller_upstream_peak"] == pytest.approx(0.45)


def test_proxy_upstream_time_low_means_the_stall_is_inside_the_proxy():
    [finding] = _paths(callee_slow=False, upstream_slow=False)
    assert finding["status"] == "proxy_internal" and finding["caller_upstream_peak"] == pytest.approx(0.04)


def test_upstream_time_does_not_override_a_slow_callee_and_is_never_an_impact_signal():
    [finding] = _paths(callee_slow=True, upstream_slow=False)
    assert finding["status"] == "callee_slow"
    assert "upstream_latency_p95" not in http_evidence.IMPACT_SIGNALS


def test_upstream_slow_too_is_not_the_path():
    [finding] = _paths(callee_slow=True)
    assert finding["status"] == "callee_slow" and finding["callee_peak"] == pytest.approx(0.4)


def _impact(callee_evaluated=True, callee_window=None):
    w = {"service": "web", "signal": "latency_p95", "first_minute_end": 600, "last_minute_end": 720, "peak": 0.5}
    windows = [w] + ([callee_window] if callee_window else [])
    return w, {"windows": windows, "evaluated_signals": ["web:latency_p95"] + (["api:latency_p95"] * callee_evaluated)}


OBSERVED = {"series": {"api": {"latency_p95": pd.Series([0.03, 0.03, 0.03], index=[600, 660, 720])}}}


def test_eligible_unit_sharing_the_window_keeps_the_unit_as_a_candidate():
    w, impact = _impact()
    [finding] = http_evidence.network_paths(OBSERVED, impact, [("web", "api")], [("web-host", [w]), ("db", [])])
    assert finding["status"] == "unit_candidate" and finding["units"] == ["web-host"]


def test_unevaluated_upstream_is_unknown_and_error_windows_are_ignored():
    w, impact = _impact(callee_evaluated=False)
    impact["windows"].append({**w, "signal": "error_rate"})
    [finding] = http_evidence.network_paths({"series": {}}, impact, [("web", "api")])
    assert finding["status"] == "callee_unknown" and finding["callee_peak"] is None


def test_upstream_window_one_minute_apart_still_counts_as_slow():
    _, impact = _impact(callee_window={"service": "api", "signal": "latency_p95", "first_minute_end": 780,
                                       "last_minute_end": 840, "peak": 0.4})
    assert http_evidence.network_paths(OBSERVED, impact, [("web", "api")])[0]["status"] == "callee_slow"


def test_upstream_must_name_another_entry_point_and_unset_keeps_the_digest():
    with pytest.raises(ValueError, match="upstream must name another"):
        _profile(upstream="nowhere")
    with pytest.raises(ValueError, match="upstream must name another"):
        _profile(upstream="frontend-nginx")
    entries = [plan12_host()["telemetry"]["entry_points"][0], NGINX]
    _, before = system_profiles.from_host_profile(plan12_host(entry_points=entries))
    _, after = system_profiles.from_host_profile(plan12_host(entry_points=[entries[0], {**NGINX, "upstream": ""}]))
    assert before == after and _profile()[1] != before


def test_profile_without_paths_has_no_network_path_section():
    profile, digest = system_profiles.from_host_profile(plan12_host())
    report, _ = host_evidence.collect(profile, digest, 30, 2, START, 120, prom=FakePrometheus())
    assert "network_paths" not in report
