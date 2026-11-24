"""In-memory Advisor and queue tests. No model service, inventory or execution."""
from functools import partial
from threading import Lock, RLock
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from chaosgen.advisor import frozen_review, pipeline, scenario_describer
from chaosgen.advisor.grounding import EvidenceAdvice
from chaosgen.api.routes import catalog, pending, telemetry
from chaosgen.config.settings import ChaosGenSettings
from chaosgen.gui.analysis_pipeline import AnalysisResult
from chaosgen.orchestrator import ChaosOrchestrator
from chaosgen.schemas.faults import FaultType, scenario_content_id
from chaosgen.schemas.scenarios import AdvisorReport


@pytest.fixture
def review_client(monkeypatch):
    monkeypatch.delenv("CHAOSGEN_GATEWAY_SECRET", raising=False)
    settings = ChaosGenSettings()
    settings.inject.enabled = False
    settings.llm_provider = "ollama"
    settings.llm_model = "synthetic"
    monkeypatch.setattr(frozen_review, "load_settings", lambda: settings)
    monkeypatch.setattr(frozen_review, "resolve_llm_provider", lambda *a, **k: ("ollama", "fixture"))
    monkeypatch.setattr(frozen_review, "resolve_llm_model", lambda *a, **k: "synthetic")
    def forbidden(*args, **kwargs):
        pytest.fail("Draft path attempted live inventory, readiness probing or execution")
    monkeypatch.setattr(pipeline, "RunnableScenarioCompiler", forbidden)
    monkeypatch.setattr("chaosgen.ucal.capability.annotate_experiments_readiness", forbidden)
    orch = SimpleNamespace(state="idle", pending_experiments=[], logger=Mock(),
        _cg_settings=settings, _audit_path_override=None, _audit_emit=Mock(), set_audit_context=Mock(),
        approve_experiment=forbidden)
    orch.submit_for_approval = lambda: setattr(orch, "state", "pending_approval")
    orch.get_pending_experiments = lambda: orch.pending_experiments
    orch._queue_lock, orch._consumed_approvals, orch._experiment_db_ids = RLock(), set(), {}
    for method in ("run_ai_experiment", "_enqueue", "_save_queue", "_awaiting_approval"):
        setattr(orch, method, partial(getattr(ChaosOrchestrator, method), orch))
    app = FastAPI()
    for router in (catalog.router, pending.router, telemetry.router):
        app.include_router(router)
    app.state.orchestrator = orch
    app.state.mutating_lock = Lock()
    request = SimpleNamespace(app=app)
    with TestClient(app, headers={"X-Operator-Name": "synthetic"}) as client:
        yield client, request, orch


def remember(request, *, flags=True):
    service, detector = "recommendationservice", "pooled_median_iqr"
    inputs = {service: {"namespace": "default", "threshold": 2.0, "peak_features": {}}} if flags else {}
    result = AnalysisResult(source_label="synthetic", lookback_hours=1, metric_series=4,
        total_samples=16, log_streams=0, feature_rows=4,
        frozen_advisor_evidence=inputs, candidate_details={"scores": [
            {"service": service, "status": "SCOREABLE", "bin_start": timestamp,
             "detectors": {detector: {"score": 5.0, "flagged": True}}}
            for timestamp in (360, 420, 1020, 1080)
        ]})
    return telemetry._remember_frozen_review(request, "synthetic", result)


def generate(client, review_id, **kwargs):
    return client.post(f"/v1/telemetry/frozen-review/{review_id}/generate", **kwargs)


def test_refuses_unknown_foreign_and_unscored_reviews(review_client, monkeypatch):
    client, request, orch = review_client
    monkeypatch.setattr(frozen_review, "load_settings", lambda: pytest.fail("Refusal contacted Advisor"))
    assert generate(client, uuid4()).status_code == 404
    review_id = remember(request, flags=False)
    assert generate(client, review_id, headers={"X-Operator-Name": "other"}).status_code == 404
    response = generate(client, review_id, json={"scores": [{"flagged": True}]})
    assert response.status_code == 422
    assert "no scored primary flags" in response.json()["detail"]
    assert not orch.pending_experiments


@pytest.mark.parametrize("when", ["before", "during"])
def test_active_run_refuses_and_keeps_other_work(review_client, monkeypatch, when):
    client, request, orch = review_client
    review_id = remember(request)
    existing = object()
    def advisor(_):
        if when == "before":
            pytest.fail("Active run reached Advisor")
        orch.pending_experiments.append(existing)
        orch.state = "injecting"
        return AdvisorReport(anomalies_found=0)
    monkeypatch.setattr(frozen_review, "generate_review_drafts", advisor)
    if when == "before":
        orch.pending_experiments.append(existing)
        orch.state = "injecting"
    assert generate(client, review_id).status_code == 409
    assert orch.pending_experiments == [existing]


def test_generate_uses_real_advisor_and_stages_blocked_draft(review_client, monkeypatch):
    client, request, orch = review_client
    calls = []
    class Provider:
        def complete(self, *, system_prompt, user_prompt, response_model):
            calls.append(response_model)
            assert "recommendationservice" in user_prompt
            if response_model is EvidenceAdvice:
                return EvidenceAdvice(target="recommendationservice", observation_ids=["model"],
                                      insufficient_data=False, proposed_fault=FaultType.RESOURCE_EXHAUSTION)
            return response_model(title="Synthetic resource anomaly",
                root_cause_hypothesis="Possible resource behavior; cause unverified.",
                repro_steps=["Observe the score", "Review resource support"],
                blast_radius_estimate="recommendationservice only",
                suggested_fault_type=FaultType.RESOURCE_EXHAUSTION, confidence=.8,
                source_incident_id=0)
    monkeypatch.setattr(scenario_describer, "build_provider", lambda *a, **k: Provider())
    monkeypatch.setattr(pipeline, "build_provider", lambda *a, **k: Provider())
    review_id = remember(request)
    response = generate(client, review_id)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["queued"] == 1
    assert [model.__name__ for model in calls] == ["UnknownScenarioDescription", "EvidenceAdvice"]
    assert result["review"]["gatekeeper"][0]["verdict"] == "ELIGIBLE"
    assert result["review"]["descriptions"][0]["knowledge_state"] == "described"
    draft, = orch.pending_experiments
    queued, = client.get("/v1/pending").json()["pending"]
    assert not queued["arm_allowed"]
    assert queued["readiness_state"] == "requires_setup"
    assert draft.steady_state_check is None
    assert draft.target_snapshot is None
    assert not ChaosOrchestrator.approve_and_run(orch, expected_scenario_id=scenario_content_id(draft))["ran"]
    assert generate(client, review_id).status_code == 404  # one review generates once
    assert len(orch.pending_experiments) == 1
    orch.pending_experiments.clear()
    orch.state = "idle"
    assert generate(client, review_id).status_code == 404


def test_disk_fill_cannot_enter_pending_queue(review_client):
    client, _, orch = review_client
    response = client.post("/v1/catalog/Disk fill to 95% under write-heavy load/queue")
    assert response.status_code == 422
    assert "no disk actuator" in response.json()["detail"]
    assert not orch.pending_experiments
