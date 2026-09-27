"""Prepare completion recompiles a retained hypothesis once without auto-injecting."""

from types import SimpleNamespace
import pytest
from datetime import datetime, timezone
from chaosgen.advisor.compiler import RunnableScenarioCompiler
from chaosgen.advisor.target_inventory import TargetSnapshot


@pytest.fixture(autouse=True)
def verified_inventory(monkeypatch):
    # MODIFIED: Setup tests require concrete inventory independently of CRD readiness.
    monkeypatch.setattr(RunnableScenarioCompiler, "_snapshot_for", lambda *_args: TargetSnapshot(
        connect_id="lab", cluster_fingerprint="cluster-1", namespace="default",
        kind="Deployment", name="cartservice", uid="deploy-1", resource_version="1",
        selector={"app": "cartservice"}, pod_uids=("pod-1",), owner_uids=("deploy-1",),
        captured_at=datetime.now(timezone.utc)))

from chaosgen.advisor.setup_recompile import recompile_after_setup
from chaosgen.config.settings import ChaosGenSettings, EvaluationSettings
from chaosgen.schemas.faults import FaultType
from chaosgen.schemas.incidents import IncidentCandidate, IncidentVerdict
from chaosgen.schemas.scenarios import (
    AdvisorReport,
    CompileStatus,
    FaultHypothesis,
    ScenarioCompileResult,
)


def _setup_pending_report() -> AdvisorReport:
    hypothesis = FaultHypothesis(
        fault_type=FaultType.NETWORK_LATENCY,
        target_hint="cartservice",
        rationale="Latency evidence supports a dependency delay experiment",
        confidence=0.9,
        source_cluster_id=4,
    )
    return AdvisorReport(
        anomalies_found=1,
        incident_candidates=[
            IncidentCandidate(
                cluster_id=4,
                frequency=3.0,
                severity=0.75,
                service_target="cartservice",
                verdict=IncidentVerdict.ELIGIBLE,
                rationale="eligible",
            )
        ],
        candidate_hypotheses=[hypothesis],
        compile_results=[
            ScenarioCompileResult(
                candidate_id=4,
                status=CompileStatus.REQUIRES_SETUP,
                reason="NetworkChaos CRD missing",
                target_name="cartservice",
                setup_requirement_id="setup-test",
            )
        ],
    )


def test_prepare_completion_recompiles_once(monkeypatch, tmp_path) -> None:
    report = _setup_pending_report()
    saved = []
    monkeypatch.setattr("chaosgen.advisor.setup_recompile.load_report", lambda: report)
    monkeypatch.setattr("chaosgen.advisor.setup_recompile.save_report", lambda value: saved.append(value))

    def ready(experiments, **_kwargs):
        for experiment in experiments:
            experiment.readiness_state = "ready"
            experiment.readiness_reasons = []

    monkeypatch.setattr("chaosgen.advisor.compiler.annotate_experiments_readiness", ready)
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
    record = SimpleNamespace(
        state="ready", session_id="session-1", fingerprint_key="cluster-1"
    )
    completion_path = tmp_path / "completions.json"

    first = recompile_after_setup(
        record=record, settings=settings, completion_store=completion_path
    )
    second = recompile_after_setup(
        record=record, settings=settings, completion_store=completion_path
    )

    assert first["triggered"] is True
    assert first["ready"] == 1
    assert len(report.generated_experiments) == 1
    assert report.incident_candidates[0].verdict == IncidentVerdict.REAL
    assert report.compile_results[0].status == CompileStatus.READY
    assert second["triggered"] is False
    assert len(report.generated_experiments) == 1
    assert len(saved) == 1


def test_non_ready_completion_records_setup_verification_failure(
    monkeypatch, tmp_path
) -> None:
    report = _setup_pending_report()
    saved = []
    monkeypatch.setattr("chaosgen.advisor.setup_recompile.load_report", lambda: report)
    monkeypatch.setattr(
        "chaosgen.advisor.setup_recompile.save_report", lambda value: saved.append(value)
    )
    settings = ChaosGenSettings()
    record = SimpleNamespace(
        state="needs_recovery",
        error="post-install inventory probe was not recorded",
        session_id="session-1",
        fingerprint_key="cluster-1",
    )

    result = recompile_after_setup(
        record=record,
        settings=settings,
        completion_store=tmp_path / "completions.json",
    )

    assert result == {
        "triggered": True,
        "reason": "setup_verification_failed",
        "ready": 0,
        "processed": 1,
    }
    assert report.compile_results[0].status == CompileStatus.SETUP_VERIFICATION_FAILED
    assert report.compile_results[0].reason == record.error
    assert len(saved) == 1
    assert not (tmp_path / "completions.json").exists()


def test_reconcile_can_retry_same_requirement_after_prepare_probe_failure(
    monkeypatch, tmp_path
) -> None:
    report = _setup_pending_report()
    monkeypatch.setattr("chaosgen.advisor.setup_recompile.load_report", lambda: report)
    monkeypatch.setattr("chaosgen.advisor.setup_recompile.save_report", lambda _value: None)

    requirement = report.compile_results[0]

    def still_missing(_compiler, hypothesis, **_kwargs):
        return (
            ScenarioCompileResult(
                candidate_id=hypothesis.source_cluster_id,
                status=CompileStatus.REQUIRES_SETUP,
                reason="NetworkChaos CRD is still unavailable",
                target_name=hypothesis.target_hint,
                setup_requirement_id=requirement.setup_requirement_id,
            ),
            None,
        )

    monkeypatch.setattr(
        "chaosgen.advisor.setup_recompile.RunnableScenarioCompiler.compile_one",
        still_missing,
    )
    settings = ChaosGenSettings()
    record = SimpleNamespace(
        state="ready", session_id="session-1", fingerprint_key="cluster-1"
    )
    completion_path = tmp_path / "completions.json"

    prepare = recompile_after_setup(
        record=record,
        settings=settings,
        event_kind="prepare",
        completion_store=completion_path,
    )
    reconcile = recompile_after_setup(
        record=record,
        settings=settings,
        event_kind="reconcile",
        completion_store=completion_path,
    )

    assert prepare["triggered"] is True
    assert prepare["ready"] == 0
    assert report.compile_results[0].status == CompileStatus.SETUP_VERIFICATION_FAILED
    assert "post-setup verification" in report.compile_results[0].reason
    assert reconcile["triggered"] is True
    assert reconcile["processed"] == 1
