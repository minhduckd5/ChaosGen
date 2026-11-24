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
    assert (row["verdict"], row["reason"], row["impact"]) == ("eligible", "deviation_with_user_impact", "observed")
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
