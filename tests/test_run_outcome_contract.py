"""A run cannot claim resilience when measurement or cleanup lacks evidence."""

from types import SimpleNamespace

import pytest

from chaosgen.orchestrator import ChaosOrchestrator
from chaosgen.config.settings import EvaluationSettings
from chaosgen.advisor.report_store import default_verdict_path, load_verdict_report
from chaosgen.evaluation.expectation_verdict import ExpectationVerdictReport
from chaosgen.schemas.faults import ChaosExperiment, FaultType, NetworkFaultSpec, TargetSpec, TargetType
from chaosgen.schemas.scenarios import ExperimentVerdict


def _experiment(criteria=None):
    return ChaosExperiment(
        name="ai-network-latency-checkout",
        target=TargetSpec(type=TargetType.SERVICE, name="checkout", namespace="shop"),
        faults=[NetworkFaultSpec(fault_type=FaultType.NETWORK_LATENCY, duration="1s", latency="100ms")],
        steady_state_check=criteria,
    )


def _orchestrator(criteria):
    orchestrator = ChaosOrchestrator()
    orchestrator.current_experiment = _experiment(criteria)
    orchestrator.verification_complete = lambda: None
    return orchestrator


# --- START MODIFICATION ---
# Distinguish measured hypothesis, cleanup and overall run for every target.
@pytest.mark.parametrize("criteria", [None, {"prometheus": {"query": 'up{job=~".+"}', "url": "http://prom"}}])
def test_missing_or_global_only_criteria_cannot_pass(criteria):
    orchestrator = _orchestrator(criteria)
    orchestrator._rollback_manifests = lambda **_kwargs: "pass"

    orchestrator._run_verification()

    assert orchestrator.last_outcome == "INCONCLUSIVE"
    assert orchestrator.last_hypothesis_outcome is None
    assert orchestrator.last_recovery_status == "inconclusive"


def test_hypothesis_pass_with_cleanup_failure_is_inconclusive(monkeypatch):
    orchestrator = _orchestrator({"http_health": "http://checkout.shop/health"})
    report = ExpectationVerdictReport(
        claim="checkout remains healthy",
        verdict=ExperimentVerdict.PASS,
        rationale="healthy",
        experiment_name="ai-network-latency-checkout",
    )
    monkeypatch.setattr("chaosgen.advisor.catalog_promoter.evaluate_acceptance_detailed", lambda *_args, **_kwargs: report)

    def cleanup(**_kwargs):
        orchestrator.last_rollback_status = "partial"
        return "partial"

    orchestrator._rollback_manifests = cleanup
    orchestrator._run_verification()

    assert orchestrator.last_hypothesis_outcome == "PASS"
    assert orchestrator.last_outcome == "INCONCLUSIVE"
    assert orchestrator.last_recovery_status == "inconclusive"
    persisted = load_verdict_report(default_verdict_path())
    assert persisted.verdict == ExperimentVerdict.INCONCLUSIVE
    assert persisted.metadata["hypothesis_outcome"] == "PASS"
    assert persisted.metadata["cleanup_status"] == "partial"


def test_recovery_failure_overrides_hypothesis_pass(monkeypatch):
    orchestrator = _orchestrator({"http_health": "http://checkout.shop/health"})
    verdicts = iter(("pass", "fail"))
    monkeypatch.setattr(
        "chaosgen.advisor.catalog_promoter.evaluate_acceptance_detailed",
        lambda *_args, **_kwargs: SimpleNamespace(
            verdict=SimpleNamespace(value=next(verdicts)), rationale="measured"
        ),
    )

    def cleanup(**_kwargs):
        orchestrator.last_rollback_status = "pass"
        return "pass"

    orchestrator._rollback_manifests = cleanup
    orchestrator._run_verification()

    assert orchestrator.last_hypothesis_outcome == "PASS"
    assert orchestrator.last_recovery_status == "fail"
    assert orchestrator.last_outcome == "FAIL"


def test_explicit_rollback_failure_cannot_leave_pass():
    orchestrator = _orchestrator(None)
    orchestrator.last_outcome = "PASS"
    orchestrator._rollback_manifests = lambda **_kwargs: "partial"
    orchestrator.inject_gc = lambda: {"success": True}
    orchestrator.rollback_complete = lambda: None

    orchestrator._execute_rollback()

    assert orchestrator.last_outcome == "INCONCLUSIVE"
    assert orchestrator.last_recovery_status == "inconclusive"


def test_target_criteria_selects_namespace_and_isolates_scenarios():
    profiles = EvaluationSettings(target_criteria={
        "checkout": {"http_health": "http://checkout.global/health"},
        "shop/checkout": {"http_health": "http://checkout.shop/health"},
        "shop/payments": {"http_health": "http://payments.shop/health"},
    })
    selected = profiles.criteria_for(namespace="shop", name="checkout")
    assert selected == {"http_health": "http://checkout.shop/health"}
    selected["http_health"] = "http://changed/health"
    assert profiles.criteria_for(namespace="shop", name="checkout")["http_health"] == "http://checkout.shop/health"
    assert profiles.criteria_for(namespace="other", name="checkout")["http_health"] == "http://checkout.global/health"
    assert profiles.criteria_for(namespace="other", name="payments") is None


def test_target_criteria_rejects_profile_without_probe():
    with pytest.raises(ValueError, match="has no probe"):
        EvaluationSettings(target_criteria={"shop/checkout": {"claim": "healthy"}})
# --- END MODIFICATION ---
