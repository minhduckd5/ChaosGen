import copy

import pytest

from chaosgen.evaluation import http_evidence
from chaosgen.evaluation.telemetry_evidence import build_report
from tests.test_telemetry_evidence import write_capture

BASE_START, OBS_START = 360, 3960


def evidence(start, minutes, *, errors=None, latency=0.05, rate=10.0, source="fixture", service="frontend"):
    errors = errors or {}
    ticks = range(start + 60, start + minutes * 60 + 1, 60)
    return {"schema": http_evidence.SCHEMA, "source_provenance": source, "support_start": start - 360,
            "analysis_start": start, "analysis_end": start + minutes * 60,
            "services": {service: {
                "request_rate": [[t, rate] for t in ticks],
                "error_rate": [[t, errors.get(t, 0.0)] for t in ticks],
                "latency_p95": [[t, latency] for t in ticks]}}}


@pytest.fixture
def captures(tmp_path):
    observed = write_capture(tmp_path / "obs.json", OBS_START, 5, peak_ticks=[4080, 4140])
    baseline = write_capture(tmp_path / "base.json", BASE_START, 60)
    return observed, baseline


def triage(report, service):
    return next(row for row in report["services"] if row["service"] == service)["triage"]


def test_resource_deviation_with_overlapping_errors_is_eligible_for_review(captures):
    obs, base = captures
    http = evidence(OBS_START, 5, errors={4080: 0.4, 4140: 0.6})
    report = build_report([obs], [base], http=http, http_baseline=[evidence(BASE_START, 60)])
    row = triage(report, "adservice")
    assert (row["verdict"], row["reason"], row["impact"]) == ("real", "deviation_with_user_impact", "observed")
    assert row["experiment_eligible"] is True and row["attribution"] == "temporal_overlap_only"
    assert row["corroborating_impact"][0]["signal"] == "error_rate"
    assert triage(report, "checkoutservice")["verdict"] == "noise"
    assert report["unavailable_inputs"] == ["logs", "traces"]
    assert report["user_impact"]["workload"]["status"] == "comparable"


def test_deviation_without_user_impact_stays_review_only(captures):
    obs, base = captures
    report = build_report([obs], [base], http=evidence(OBS_START, 5), http_baseline=[evidence(BASE_START, 60)])
    row = triage(report, "adservice")
    assert (row["verdict"], row["reason"], row["impact"]) == ("transient", "deviation_without_user_impact", "none_observed")
    assert row["experiment_eligible"] is False and row["attribution"] == "not_established"


def test_single_minute_blip_is_not_impact(captures):
    obs, base = captures
    report = build_report([obs], [base], http=evidence(OBS_START, 5, errors={4080: 1.0}),
                          http_baseline=[evidence(BASE_START, 60)])
    assert report["user_impact"]["windows"] == []
    assert triage(report, "adservice")["experiment_eligible"] is False


def test_latency_above_reference_counts_as_impact(captures):
    obs, base = captures
    http = evidence(OBS_START, 5, latency=0.9)
    report = build_report([obs], [base], http=http, http_baseline=[evidence(BASE_START, 60)])
    assert {w["signal"] for w in report["user_impact"]["windows"]} == {"latency_p95"}
    assert triage(report, "adservice")["experiment_eligible"] is True


def test_without_http_baseline_impact_is_not_evaluated(captures):
    obs, base = captures
    report = build_report([obs], [base], http=evidence(OBS_START, 5, errors={4080: 1, 4140: 1}))
    assert report["user_impact"]["status"] == "no_baseline"
    row = triage(report, "adservice")
    assert (row["verdict"], row["reason"], row["impact"]) == ("transient", "deviation_needs_corroboration", "unknown")
    assert "errors" in report["unavailable_inputs"]


def test_silent_http_window_is_unknown_not_no_impact(captures):
    obs, base = captures
    silent = evidence(OBS_START, 5)
    for signals in silent["services"].values():
        for series in signals.values():
            del series[:]
    report = build_report([obs], [base], http=silent, http_baseline=[evidence(BASE_START, 60)])
    assert report["user_impact"]["status"] == "no_observations"
    row = triage(report, "adservice")
    assert (row["verdict"], row["reason"], row["impact"]) == ("transient", "deviation_needs_corroboration", "unknown")
    assert "errors" in report["unavailable_inputs"]


def quantized(start, minutes, phase=0):
    """2 requests/minute as a 1m rate() over 15 s scrapes reads it: 1/45 or 2/45 per second, never 1/30."""
    doc = evidence(start, minutes)
    doc["services"]["frontend"]["request_rate"] = [[t, (1 + (i + phase) % 2) / 45]
                                                   for i, (t, _) in enumerate(doc["services"]["frontend"]["request_rate"])]
    return doc


@pytest.mark.parametrize("phase", [0, 1])
def test_low_traffic_rate_steps_do_not_fake_a_workload_change(captures, phase):
    obs, base = captures
    report = build_report([obs], [base], http=quantized(OBS_START, 5, phase), http_baseline=[quantized(BASE_START, 60)])
    row = report["user_impact"]["workload"]["services"]["frontend"]
    assert report["user_impact"]["workload"]["status"] == "comparable"
    assert row["baseline_mean"] == pytest.approx(1 / 30, rel=0.05) and row["observed_mean"] == pytest.approx(1 / 30, rel=0.25)


def test_workload_change_is_reported_not_hidden(captures):
    obs, base = captures
    report = build_report([obs], [base], http=evidence(OBS_START, 5, rate=25.0),
                          http_baseline=[evidence(BASE_START, 60, rate=10.0)])
    assert report["user_impact"]["workload"]["status"] == "different"
    assert triage(report, "adservice")["workload_match"] == "different"


def test_report_without_http_is_unchanged(captures):
    obs, base = captures
    report = build_report([obs], [base])
    assert report["user_impact"] is None
    assert triage(report, "adservice")["impact"] == "unknown"


def test_http_must_match_source_and_window(captures):
    obs, base = captures
    with pytest.raises(ValueError, match="source and observation window"):
        build_report([obs], [base], http=evidence(OBS_START, 5, source="other"))
    with pytest.raises(ValueError, match="source and observation window"):
        build_report([obs], [base], http=evidence(OBS_START, 4))
    with pytest.raises(ValueError, match="needs HTTP evidence"):
        build_report([obs], [base], http_baseline=[evidence(BASE_START, 60)])
    with pytest.raises(ValueError, match="end before the observation"):
        build_report([obs], [base], http=evidence(OBS_START, 5), http_baseline=[evidence(OBS_START, 5)])


@pytest.mark.parametrize("mutate", [
    lambda d: d.update(extra=1),
    lambda d: d.update(schema="other"),
    lambda d: d["services"]["frontend"]["error_rate"].append([4021, 0.0]),
    lambda d: d["services"]["frontend"]["error_rate"].append([4020, 0.0]),
    lambda d: d["services"]["frontend"]["error_rate"].__setitem__(0, [4020, -1.0]),
    lambda d: d["services"]["frontend"]["error_rate"].__setitem__(0, [4020, float("nan")]),
    lambda d: d["services"]["frontend"]["error_rate"].__setitem__(0, [4020, True]),
    lambda d: d["services"]["frontend"].update(unknown_signal=[]),
    lambda d: d.update(services={}),
])
def test_loader_rejects_malformed_evidence(mutate):
    document = copy.deepcopy(evidence(OBS_START, 5))
    mutate(document)
    with pytest.raises(ValueError):
        http_evidence.load(document)


def test_unhealthy_baseline_minutes_are_screened_out_so_the_incident_is_not_hidden(tmp_path):
    # Baseline overlaps an earlier incident: 40 of 120 minutes serve 0.65 errors/s (as on 2026-11-25).
    base_start, obs_start = 360, 360 + 120 * 60
    incident = {t: 0.65 for t in range(base_start + 60, base_start + 40 * 60 + 1, 60)}
    obs = write_capture(tmp_path / "obs.json", obs_start, 5)
    base = write_capture(tmp_path / "base.json", base_start, 120)
    http = evidence(obs_start, 5, errors={obs_start + 120: 0.5, obs_start + 180: 0.5, obs_start + 240: 0.5})
    report = build_report([obs], [base], http=http, http_baseline=[evidence(base_start, 120, errors=incident)])
    impact = report["user_impact"]
    assert impact["baseline_screen"]["excluded_minutes"] == 40
    assert impact["baseline_screen"]["excluded_runs"] == [{"first_minute_end": base_start + 60,
                                                           "last_minute_end": base_start + 40 * 60}]
    [window] = impact["windows"]
    assert (window["signal"], window["minutes"], window["baseline_p95"]) == ("error_rate", 3, 0.0)


def test_screened_minutes_leave_the_resource_baseline_too(tmp_path):
    # adservice ran hot during the incident minutes. Kept, they would make 140 look normal.
    base_start, obs_start = 360, 360 + 120 * 60
    hot = list(range(base_start + 60, base_start + 40 * 60 + 1, 60))
    obs = write_capture(tmp_path / "obs.json", obs_start, 5, peak_ticks=[obs_start + 120, obs_start + 180])
    base = write_capture(tmp_path / "base.json", base_start, 120, peak_ticks=hot)
    unscreened = build_report([obs], [base], http=evidence(obs_start, 5), http_baseline=[evidence(base_start, 120)])
    assert triage(unscreened, "adservice")["verdict"] == "noise"
    screened = build_report([obs], [base], http=evidence(obs_start, 5),
                            http_baseline=[evidence(base_start, 120, errors={t: 0.65 for t in hot})])
    assert triage(screened, "adservice")["verdict"] == "transient"


def test_fully_unhealthy_baseline_is_not_evaluated_rather_than_no_impact(captures):
    obs, base = captures
    sick = {t: 0.65 for t in range(BASE_START + 60, BASE_START + 60 * 60 + 1, 60)}
    report = build_report([obs], [base], http=evidence(OBS_START, 5, errors={4080: 0.5, 4140: 0.5}),
                          http_baseline=[evidence(BASE_START, 60, errors=sick)])
    assert report["user_impact"]["status"] == "no_baseline"
    assert report["user_impact"]["baseline_screen"]["excluded_minutes"] == 60
    assert triage(report, "adservice")["impact"] == "unknown"


def test_impact_window_is_cited_once_when_several_deviations_overlap_it(tmp_path):
    from chaosgen.evaluation.telemetry_evidence import _overlapping_impact
    window = {"first_minute_end": 600, "last_minute_end": 720}
    deviations = [{"first_minute_end": 600, "last_minute_end": 660}, {"first_minute_end": 660, "last_minute_end": 720}]
    assert _overlapping_impact(deviations, {"windows": [window]}) == [window]


def _with_client_errors(document, values, default=0.0):
    service = next(iter(document["services"].values()))
    service["client_error_rate"] = [[t, values.get(t, default)] for t, _ in service["request_rate"]]
    return document


def test_a_burst_of_4xx_is_user_impact_on_its_own(captures):
    obs, base = captures
    http = _with_client_errors(evidence(OBS_START, 5), {4080: 2.0, 4140: 2.5})
    report = build_report([obs], [base], http=http, http_baseline=[_with_client_errors(evidence(BASE_START, 60), {})])
    row = triage(report, "adservice")
    assert (row["verdict"], row["reason"]) == ("real", "deviation_with_user_impact")
    window = row["corroborating_impact"][0]
    assert window["signal"] == "client_error_rate" and window["minutes"] == 2
    assert "frontend:client_error_rate" in report["user_impact"]["evaluated_signals"]


def test_steady_4xx_is_the_baseline_and_does_not_screen_it():
    observed = http_evidence.load(_with_client_errors(evidence(OBS_START, 5), {}, default=1.0))
    past = http_evidence.load(_with_client_errors(evidence(BASE_START, 60), {}, default=1.0))
    result = http_evidence.evaluate(observed, [past])
    assert result["windows"] == [] and result["baseline_screen"]["excluded_minutes"] == 0
    assert "frontend:client_error_rate" in result["evaluated_signals"]


def test_low_traffic_floor_applies_to_4xx_and_old_documents_still_load():
    observed = http_evidence.load(_with_client_errors(evidence(OBS_START, 5), {4080: 0.05, 4140: 0.05}))
    past = http_evidence.load(_with_client_errors(evidence(BASE_START, 60), {}))
    assert http_evidence.evaluate(observed, [past])["windows"] == [], "below the default 10/min floor"
    windows = http_evidence.evaluate(observed, [past], error_floor=0.5 / 60)["windows"]
    assert [w["signal"] for w in windows] == ["client_error_rate"]
    old = http_evidence.evaluate(http_evidence.load(evidence(OBS_START, 5)), [http_evidence.load(evidence(BASE_START, 60))])
    assert old["status"] == "evaluated" and not any("client_error_rate" in s for s in old["evaluated_signals"])


def test_entry_point_queries_split_server_and_client_errors():
    from chaosgen.ingestion import live_evidence
    from chaosgen.ingestion.host_evidence import http_queries
    from chaosgen.ingestion.system_profiles import EntryPoint

    queries = http_queries(EntryPoint(name="web", kind="micrometer_http", selector={"job": "app"}), "1m")
    assert 'outcome="CLIENT_ERROR"' in queries["client_error_rate"] and "* 0" in queries["client_error_rate"]
    assert 'outcome="SERVER_ERROR"' in queries["error_rate"]
    boutique = live_evidence.QUERIES["client_error_rate"]
    assert 'http_response_status_code=~"4.."' in boutique and "rpc_" not in boutique


def test_eligible_services_rank_by_recurrence_then_severity(tmp_path):
    services = ("adservice", "checkoutservice")
    obs = write_capture(tmp_path / "obs.json", OBS_START, 12, peak_ticks=[4080, 4140, 4560, 4620], services=services)
    base = write_capture(tmp_path / "base.json", BASE_START, 60, services=services)
    # Two separate error incidents; only adservice deviates in both (write_capture peaks adservice only).
    errors = {4080: 0.4, 4140: 0.6, 4560: 0.4, 4620: 0.4}
    report = build_report([obs], [base], http=evidence(OBS_START, 12, errors=errors),
                          http_baseline=[evidence(BASE_START, 60)])
    strength = triage(report, "adservice")["evidence_strength"]
    assert (strength["days"], strength["incidents"], strength["lifecycle_events"]) == (1, 2, 0)
    assert strength["resource_overshoot"] > 1 and strength["impact_overshoot"] > 1
    assert [row["service"] for row in report["eligible_ranking"]] == ["adservice"]
    assert "evidence_strength" not in triage(report, "checkoutservice")


def test_ranking_puts_recurrence_before_a_bigger_single_spike():
    from chaosgen.evaluation.telemetry_evidence import _incidents, _rank_eligible

    def row(name, windows, lifecycle=0, ratio=2.0):
        deviations = [{"signal": "cpu", "episodes": 1}] + (
            [{"signal": "pod_lifecycle", "episodes": lifecycle}] if lifecycle else [])
        return {"namespace": "default", "service": name, "signals": {"cpu": {
            "peak": {"value": ratio}, "baseline_comparison": {"reference_high": 1.0}}},
            "triage": {"experiment_eligible": True, "common_cause_suspected": False,
                       "corroborating_impact": windows, "deviations": deviations}}

    def window(first, last, peak=2.0):
        return {"first_minute_end": first, "last_minute_end": last, "peak": peak, "material_limit": 1.0}

    # Frontend and checkout windows in adjacent minutes are one incident.
    assert _incidents([window(600, 720), window(780, 840), window(3600, 3600)]) == [(600, 840), (3600, 3600)]
    day = 86400
    ranking = _rank_eligible([
        row("redis-cart", [window(600, 660, peak=9.0)], ratio=9.0),
        row("emailservice", [window(600, 660)], lifecycle=1),
        row("cartservice", [window(600, 660), window(day + 600, day + 660)]),
        row("paymentservice", [window(600, 660)]),
    ])
    assert [r["service"] for r in ranking] == ["cartservice", "redis-cart", "emailservice", "paymentservice"]
    assert ranking[0]["days"] == 2 and ranking[0]["rank"] == 1


def test_separate_incidents_on_one_day_stay_real(tmp_path):
    """plan12 2026-12-10: a JVM warm-up crossed the limit three times in 30 minutes; one episode is not chronic."""
    peaks = [4080, 4140, 4380, 4440]
    obs = write_capture(tmp_path / "obs.json", OBS_START, 10, peak_ticks=peaks)
    base = write_capture(tmp_path / "base.json", BASE_START, 60)
    http = evidence(OBS_START, 10, errors={t: 0.5 for t in peaks})
    report = build_report([obs], [base], http=http, http_baseline=[evidence(BASE_START, 60)])
    row = triage(report, "adservice")
    assert (row["verdict"], row["reason"]) == ("real", "deviation_with_user_impact")
    assert report["eligible_ranking"][0]["incidents"] == 2 and report["eligible_ranking"][0]["days"] == 1


def test_user_impact_on_two_days_is_chronic(tmp_path):
    """The impact recurs over time: incidents on two UTC days (here either side of midnight) make it chronic."""
    start, peaks = 86400 - 600, [86040, 86100, 86640, 86700]
    obs = write_capture(tmp_path / "obs.json", start, 20, peak_ticks=peaks)
    base = write_capture(tmp_path / "base.json", BASE_START, 60)
    http = evidence(start, 20, errors={t: 0.5 for t in peaks})
    report = build_report([obs], [base], http=http, http_baseline=[evidence(BASE_START, 60)])
    row = triage(report, "adservice")
    assert (row["verdict"], row["reason"]) == ("chronic", "deviation_with_recurring_user_impact")
    assert row["experiment_eligible"] is True
    assert (report["eligible_ranking"][0]["incidents"], report["eligible_ranking"][0]["days"]) == (2, 2)


def test_a_system_slow_all_the_time_is_impact_against_its_slo_though_its_baseline_is_as_slow():
    slow = http_evidence.load(evidence(OBS_START, 10, latency=0.8))
    past = [http_evidence.load(evidence(BASE_START, 60, latency=0.8))]
    assert http_evidence.evaluate(slow, past)["windows"] == []          # relative to its own slow normal: nothing
    result = http_evidence.evaluate(slow, past, slo={"latency_p95": 0.5})
    [window] = result["windows"]
    assert (window["signal"], window["limit_source"], window["material_limit"]) == ("latency_p95", "slo", 0.5)
    assert result["baseline_over_slo"] == [{"service": "frontend", "signal": "latency_p95", "minutes": 60, "of": 60,
                                            "slo": 0.5}]


def test_a_signal_with_an_slo_is_judged_without_a_baseline_and_a_looser_slo_changes_nothing():
    observed = http_evidence.load(evidence(OBS_START, 10, latency=0.8))
    result = http_evidence.evaluate(observed, [], slo={"latency_p95": 0.5})
    assert result["status"] == "evaluated" and result["windows"][0]["baseline_p95"] is None
    fast = http_evidence.load(evidence(OBS_START, 10, latency=0.3))
    past = [http_evidence.load(evidence(BASE_START, 60, latency=0.05))]
    [window] = http_evidence.evaluate(fast, past, slo={"latency_p95": 2.0})["windows"]
    assert window["limit_source"] == "baseline"                          # the baseline limit is the stricter one


def test_an_entry_point_that_was_down_for_the_whole_baseline_has_no_baseline_instead_of_crashing():
    """plan12 2026-12-10: petclinic came back after two days down, so the baseline held no backend-api series at all."""
    observed = http_evidence.load(evidence(OBS_START, 10, latency=0.8))
    past = http_evidence.load(evidence(BASE_START, 60))
    past["series"] = {"other-entry": past["series"]["frontend"]}
    result = http_evidence.evaluate(observed, [past])
    assert result["windows"] == [] and "frontend:latency_p95" not in result.get("evaluated", [])
    [window] = http_evidence.evaluate(observed, [past], slo={"latency_p95": 0.5})["windows"]
    assert (window["limit_source"], window["baseline_p95"]) == ("slo", None)
