"""P0-B ExpectationVerdictEngine tests."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from chaosgen.advisor.catalog_promoter import (
    evaluate_acceptance,
    validate_acceptance_criteria,
)
from chaosgen.evaluation.expectation_verdict import ExpectationVerdictEngine
from chaosgen.schemas.scenarios import ExperimentVerdict


class TestExpectationVerdictEngine:
    def test_empty_criteria_pass_with_guidance(self):
        engine = ExpectationVerdictEngine()
        report = engine.evaluate({})
        assert report.verdict == ExperimentVerdict.PASS
        assert "no expectations" in report.rationale.lower()

    def test_http_fail_required(self):
        engine = ExpectationVerdictEngine()
        with patch.object(engine._legacy, "_check_http", return_value=False):
            report = engine.evaluate(
                {
                    "claim": "Service stays up",
                    "expectations": [
                        {
                            "id": "http_alive",
                            "type": "http_health",
                            "url": "http://localhost/health",
                            "required": True,
                        }
                    ],
                },
                poll=False,
            )
        assert report.verdict == ExperimentVerdict.FAIL
        assert "FAIL" in report.rationale
        assert report.checks[0].passed is False

    def test_an_optional_check_that_fails_is_fail(self):  # PARTIAL retired 2026-12-11
        engine = ExpectationVerdictEngine()
        with patch.object(engine._legacy, "_check_http", return_value=False):
            report = engine.evaluate(
                {
                    "claim": "Core SLA holds; health is optional",
                    "expectations": [
                        {
                            "id": "http_alive",
                            "type": "http_health",
                            "url": "http://localhost/health",
                            "required": False,
                        }
                    ],
                },
                poll=False,
            )
        assert report.verdict == ExperimentVerdict.FAIL

    def test_prometheus_threshold_pass(self):
        engine = ExpectationVerdictEngine(default_prometheus_url="http://prom:9090")
        with patch.object(engine, "_query_prometheus_scalar", return_value=3.0):
            report = engine.evaluate(
                {
                    "claim": "Ready replicas >= 2 within SLA",
                    "expectations": [
                        {
                            "id": "scale_up_sla",
                            "type": "prometheus_threshold",
                            "query": "sum(kube_deployment_status_replicas_ready)",
                            "op": ">=",
                            "threshold": 2,
                            "window_seconds": 0,
                        }
                    ],
                },
                poll=False,
            )
        assert report.verdict == ExperimentVerdict.PASS
        assert report.checks[0].observed == 3.0

    def test_prometheus_threshold_fail_rationale(self):
        engine = ExpectationVerdictEngine(default_prometheus_url="http://prom:9090")
        with patch.object(engine, "_query_prometheus_scalar", return_value=1.0):
            report = engine.evaluate(
                {
                    "claim": "Autoscaling restores capacity within 45s",
                    "expectations": [
                        {
                            "id": "scale_up_sla",
                            "type": "prometheus_threshold",
                            "query": "sum(ready)",
                            "op": ">=",
                            "threshold": 2,
                            "window_seconds": 0,
                        }
                    ],
                },
                poll=False,
            )
        assert report.verdict == ExperimentVerdict.FAIL
        assert "capacity/recovery claim not met" in report.checks[0].message
        assert "Autoscaling" in report.rationale

    def test_stakeholder_helpers_fail(self):
        from chaosgen.evaluation.expectation_verdict import (
            ExpectationCheckResult,
            ExpectationVerdictReport,
        )
        from chaosgen.schemas.scenarios import ExperimentVerdict

        report = ExpectationVerdictReport(
            claim="Autoscaling recovers within 45s",
            verdict=ExperimentVerdict.FAIL,
            rationale="Claim missed — scale too slow",
            checks=[
                ExpectationCheckResult(
                    id="scale_up_sla",
                    check_type="prometheus_threshold",
                    passed=False,
                    message="Observed 1 did not satisfy >= 2",
                )
            ],
        )
        assert "did not meet" in report.stakeholder_headline().lower()
        assert report.stakeholder_status_label() == "FAIL"
        notes = report.improvement_notes()
        assert notes
        assert any("autoscaling" in n.lower() or "capacity" in n.lower() for n in notes)


class TestCriteriaValidation:
    def test_expectations_schema(self):
        errs = validate_acceptance_criteria(
            {
                "claim": "x",
                "expectations": [
                    {"id": "a", "type": "prometheus_threshold", "query": "up", "op": ">=", "threshold": 1}
                ],
            }
        )
        assert errs == []

    def test_evaluate_acceptance_uses_engine(self):
        with patch.object(
            ExpectationVerdictEngine,
            "evaluate",
            return_value=MagicMock(verdict=ExperimentVerdict.FAIL),
        ):
            v = evaluate_acceptance(
                {
                    "claim": "c",
                    "expectations": [
                        {"id": "h", "type": "http_health", "url": "http://x"}
                    ],
                },
                poll=False,
            )
            assert v == ExperimentVerdict.FAIL


def _passed(**metadata):
    from chaosgen.evaluation.expectation_verdict import ExpectationCheckResult, ExpectationVerdictReport

    return ExpectationVerdictReport(
        claim="c", verdict=ExperimentVerdict.PASS, rationale="r", metadata=metadata,
        checks=[ExpectationCheckResult(id="ready", check_type="prometheus_threshold", passed=True, message="ok")])


def test_a_pass_where_users_were_affected_does_not_read_as_no_gaps():
    report = _passed(resilience="recovered", resilience_reason="Users were affected (frontend error_rate; 2 impact minute(s)).")
    assert report.stakeholder_headline().startswith("Every check passed, but users were affected")
    notes = report.improvement_notes()
    assert len(notes) == 1 and "No blocking gaps" not in notes[0]
    assert "frontend error_rate; 2 impact minute(s)" in notes[0] and "add a check" in notes[0]
    assert report.stakeholder_status_label() == "PASS"  # the checks did pass; the class says what users felt


def test_a_pass_that_collapsed_says_fix_recovery_first():
    report = _passed(resilience="collapsed")
    assert "still affected when the run window closed" in report.stakeholder_headline()
    assert report.improvement_notes()[0].startswith(
        "The system did not recover within the run window although every check passed.")


def test_a_pass_that_survived_or_was_not_rated_keeps_the_plain_pass_text():
    for metadata in ({"resilience": "resilient"}, {}):
        report = _passed(**metadata)
        assert report.stakeholder_headline() == "System met the resilience claim"
        assert report.improvement_notes()[0].startswith("No blocking gaps")


def test_a_pass_whose_target_crashed_unseen_does_not_read_as_met():
    # modulith OOM run d8298eb0207c (2026-12-12): PASS, untested for a crash nobody saw, headline said "met"
    report = _passed(resilience="untested", resilience_reason="The target restarted during a fault that does not restart it.")
    assert report.stakeholder_headline() == "Every check passed, but the resilience claim was not tested"
    assert report.improvement_notes()[0].startswith("Every check passed, but resilience was not tested (The target restarted")
    assert report.stakeholder_status_label() == "PASS"


def _unmeasured(engine):
    from chaosgen.evaluation.expectation_verdict import ExpectationCheckResult

    result = ExpectationCheckResult(id="p95", check_type="prometheus_threshold", passed=False, required=True,
                                    message="no samples in the window", inconclusive=True)
    return patch.object(engine, "_run_check", return_value=result)


def test_a_check_that_could_not_be_measured_is_no_answer_not_partial():
    engine = ExpectationVerdictEngine()
    with _unmeasured(engine):
        report = engine.evaluate({"expectations": [{"id": "p95", "type": "prometheus_threshold"}]}, poll=False)
    assert report.metadata["run_outcome"] == "INCONCLUSIVE"
    assert not report.answered
    assert report.stakeholder_status_label() == "INCONCLUSIVE"
    assert "not tested" in report.stakeholder_headline()


def test_an_unanswered_run_is_left_out_of_the_alignment_count(tmp_path):
    from chaosgen.evaluation import run_catalog

    engine = ExpectationVerdictEngine()
    with _unmeasured(engine):
        report = engine.evaluate({"expectations": [{"id": "p95", "type": "prometheus_threshold"}]}, poll=False)
    assert run_catalog.alignment_verdict(report) is None
    report.verdict, report.metadata["run_outcome"] = ExperimentVerdict.FAIL, "FAIL"
    assert run_catalog.alignment_verdict(report) == ExperimentVerdict.FAIL


def _threshold(value):
    engine = ExpectationVerdictEngine(default_prometheus_url="http://prom:9090")
    spec = {"id": "ready", "type": "prometheus_threshold", "query": "ready", "op": ">=", "threshold": 1,
            "window_seconds": 0}
    with patch.object(engine, "_query_prometheus_scalar", return_value=value):
        return engine.evaluate({"expectations": [spec]}, poll=False)


def test_no_number_from_prometheus_is_not_measured_not_a_miss():
    report = _threshold(None)
    assert report.checks[0].inconclusive and report.verdict == ExperimentVerdict.INCONCLUSIVE
    assert not report.answered
    assert _threshold(0.0).verdict == ExperimentVerdict.FAIL   # a number below the limit is a real miss


def test_a_missed_check_is_fail_even_when_another_could_not_be_measured():
    from chaosgen.evaluation.expectation_verdict import ExpectationCheckResult

    engine = ExpectationVerdictEngine()
    unmeasured = ExpectationCheckResult(id="a", check_type="prometheus_threshold", passed=False, inconclusive=True,
                                        message="no samples")
    missed = ExpectationCheckResult(id="b", check_type="prometheus_threshold", passed=False, required=False,
                                    message="observed 0")
    with patch.object(engine, "_run_check", side_effect=[unmeasured, missed]):
        report = engine.evaluate({"expectations": [{"id": "a", "type": "prometheus_threshold"},
                                                   {"id": "b", "type": "prometheus_threshold"}]}, poll=False)
    assert report.verdict == ExperimentVerdict.FAIL and report.answered


def test_a_verdict_saved_as_partial_before_its_retirement_reads_as_fail():
    from chaosgen.evaluation.expectation_verdict import ExpectationVerdictReport

    assert ExperimentVerdict("partial") is ExperimentVerdict.FAIL
    old = ExpectationVerdictReport.model_validate({"claim": "c", "verdict": "partial", "rationale": "r"})
    assert old.verdict == ExperimentVerdict.FAIL and old.stakeholder_status_label() == "FAIL"
