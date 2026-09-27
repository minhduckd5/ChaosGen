"""G4 compiler contract: only ready scenarios leave the compiler."""

import pytest
from datetime import datetime, timezone
from chaosgen.advisor.target_inventory import TargetSnapshot


@pytest.fixture(autouse=True)
def verified_inventory(monkeypatch):
    # MODIFIED: Unit compiler tests supply explicit inventory proof, not target-from-hint.
    monkeypatch.setattr(RunnableScenarioCompiler, "_snapshot_for", lambda *_args: TargetSnapshot(
        connect_id="lab", cluster_fingerprint="cluster-1", namespace="default",
        kind="Deployment", name="cartservice", uid="deploy-1", resource_version="1",
        selector={"app": "cartservice"}, pod_uids=("pod-1",), owner_uids=("deploy-1",),
        captured_at=datetime.now(timezone.utc)))

from chaosgen.advisor.compiler import RunnableScenarioCompiler
from chaosgen.advisor.scenario_generator import ScenarioGenerator
from chaosgen.config.settings import ChaosGenSettings, EvaluationSettings
from chaosgen.schemas.faults import FaultType, TargetSpec, TargetType
from chaosgen.schemas.scenarios import CompileStatus, FaultHypothesis


def _hypothesis() -> FaultHypothesis:
    return FaultHypothesis(
        fault_type=FaultType.NETWORK_LATENCY,
        target_hint="cartservice",
        rationale="Latency evidence supports a dependency delay experiment",
        confidence=0.9,
        source_cluster_id=3,
        expected_effect="Cart latency rises while availability remains measurable",
        sli_reference="cart request latency",
    )


def _settings() -> ChaosGenSettings:
    settings = ChaosGenSettings(
        evaluation=EvaluationSettings(
            target_criteria={
                "default/cartservice": {
                    "http_health": "http://cartservice.default.svc.cluster.local/health"
                }
            }
        )
    )
    settings.inject.enabled = True
    settings.safety.target_roles = {"default/cartservice": "application"}
    return settings


def test_ready_compile_returns_scenario(monkeypatch) -> None:
    def ready(experiments, **_kwargs):
        for experiment in experiments:
            experiment.readiness_state = "ready"
            experiment.readiness_reasons = []

    monkeypatch.setattr("chaosgen.advisor.compiler.annotate_experiments_readiness", ready)
    compiler = RunnableScenarioCompiler(
        settings=_settings(), generator=ScenarioGenerator(confidence_threshold=0.6)
    )
    target = TargetSpec(
        type=TargetType.SERVICE,
        name="cartservice",
        namespace="default",
        selector={"app": "cartservice"},
    )
    results, experiments, hypotheses = compiler.compile_batch(
        [_hypothesis()], available_targets={"cartservice": target}
    )
    assert results[0].status == CompileStatus.READY
    assert len(experiments) == 1
    assert hypotheses == [_hypothesis()]


def test_requires_setup_does_not_escape_as_generated(monkeypatch) -> None:
    def requires_setup(experiments, **_kwargs):
        for experiment in experiments:
            experiment.readiness_state = "requires_setup"
            experiment.readiness_reasons = ["NetworkChaos CRD missing"]

    monkeypatch.setattr(
        "chaosgen.advisor.compiler.annotate_experiments_readiness", requires_setup
    )
    compiler = RunnableScenarioCompiler(
        settings=_settings(), generator=ScenarioGenerator(confidence_threshold=0.6)
    )
    results, experiments, hypotheses = compiler.compile_batch([_hypothesis()])
    assert results[0].status == CompileStatus.REQUIRES_SETUP
    assert results[0].setup_requirement_id
    assert experiments == []
    assert hypotheses == []


def test_missing_target_criteria_requires_operator_action(monkeypatch) -> None:
    settings = _settings()
    settings.evaluation.target_criteria = {}
    compiler = RunnableScenarioCompiler(
        settings=settings, generator=ScenarioGenerator(confidence_threshold=0.6)
    )
    results, experiments, _ = compiler.compile_batch([_hypothesis()])
    assert results[0].status == CompileStatus.OPERATOR_ACTION_REQUIRED
    assert experiments == []
