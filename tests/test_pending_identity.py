"""Synthetic approval identity checks; no adapters, probes or fault execution."""
from contextlib import nullcontext
from types import SimpleNamespace
from chaosgen.schemas.faults import ChaosExperiment, NetworkFaultSpec, TargetSpec, TargetType, FaultType, scenario_content_id
from chaosgen.orchestrator import ChaosOrchestrator
from chaosgen.api.telemetry_review import _scenarios
from chaosgen.schemas.scenarios import AdvisorReport
from fastapi import FastAPI
from fastapi.testclient import TestClient
from threading import Lock
from chaosgen.api.routes.pending import router


def example(latency="1ms"):
    return ChaosExperiment(name="synthetic-fault", target=TargetSpec(type=TargetType.SERVICE, name="synthetic", namespace="synthetic"),
                           faults=[NetworkFaultSpec(fault_type=FaultType.NETWORK_LATENCY, latency=latency)])


def test_identity_binds_parameters_and_survives_readiness_annotations():
    exp = example()
    identity = scenario_content_id(exp)
    exp.readiness_state = "requires_setup"
    exp.readiness_reasons = ["synthetic unavailable"]
    exp.pinned_infra_id = "synthetic-profile"
    assert scenario_content_id(exp) == identity
    assert scenario_content_id(example("2ms")) != identity
    assert _scenarios(AdvisorReport(anomalies_found=1, generated_experiments=[exp]))[0]["scenario_id"] == identity


def test_changed_scenario_refuses_before_readiness_or_execution():
    orch = SimpleNamespace(pending_experiments=[example("2ms")], state="pending_approval",
                           run_target=lambda pin, **kwargs: nullcontext())
    orch._approve_and_run = lambda *args, **kwargs: ChaosOrchestrator._approve_and_run(orch, *args, **kwargs)
    result = ChaosOrchestrator.approve_and_run(orch, 0, expected_scenario_id=scenario_content_id(example()))
    assert result["ran"] is False
    assert "identity mismatch" in result["reason"]
    assert not hasattr(orch, "current_experiment")


def test_api_preserves_expected_identity_and_returns_conflict_without_execution(monkeypatch):
    monkeypatch.delenv("CHAOSGEN_GATEWAY_SECRET", raising=False)
    orch = SimpleNamespace(pending_experiments=[example("2ms")], state="pending_approval",
                           set_audit_context=lambda **kwargs: None, claim_api_run=lambda: True,
                           release_api_run=lambda: None)
    orch._consumed_approvals = set()
    orch._waiting_item = lambda *args: ChaosOrchestrator._waiting_item(orch, *args)
    orch.arm_and_run = lambda index, **kwargs: ChaosOrchestrator.arm_and_run(orch, index, **kwargs)
    app = FastAPI()
    app.include_router(router)
    app.state.orchestrator = orch
    app.state.mutating_lock = Lock()
    with TestClient(app) as client:
        response = client.post('/v1/pending/0/arm', params={'expected_scenario_id': scenario_content_id(example())},
                               headers={'X-Operator-Name': 'synthetic'})
    assert response.status_code == 409
    assert 'identity mismatch' in response.json()['detail']
    assert not hasattr(orch, 'current_experiment')
