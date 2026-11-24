"""HALT that lands between claiming a run and starting it must abort cleanly, not raise."""
from chaosgen.orchestrator import ChaosOrchestrator
from chaosgen.schemas.faults import ChaosExperiment
from chaosgen.storage.audit import AuditEvent

EXPERIMENT = ChaosExperiment.model_validate({
    "name": "halt-race",
    "target": {"type": "service", "name": "adservice", "namespace": "default"},
    "faults": [{"fault_type": "process_kill", "duration": "60s"}],
})


def _orchestrator():
    orch = ChaosOrchestrator()
    orch._direct_run_block_reason = lambda experiment: None  # the gate has its own tests
    orch._claim_mesh_run = lambda: (False, None)
    started = []
    orch.start_experiment = lambda: started.append(True)   # nothing may be injected
    return orch, started


def test_cancel_after_claim_returns_aborted_without_starting():
    orch, started = _orchestrator()
    assert orch.claim_api_run()
    orch.request_cancellation(actor="operator")
    result = orch.run_experiment(EXPERIMENT)
    assert result == {"ran": False, "outcome": "ABORTED", "experiment": "halt-race", "halted_before_start": True}
    assert started == [] and orch.last_outcome == "ABORTED"


def test_state_machine_not_idle_returns_aborted_without_starting():
    orch, started = _orchestrator()
    assert orch.claim_api_run()
    orch.state = "rollback"     # a HALT rollback is in progress
    result = orch.run_experiment(EXPERIMENT)
    assert result["outcome"] == "ABORTED" and started == []


def test_normal_run_still_starts():
    orch, started = _orchestrator()
    assert orch.claim_api_run()
    result = orch.run_experiment(EXPERIMENT)
    assert result["ran"] is True and started == [True]


def test_halt_is_an_accepted_audit_event_type():
    AuditEvent.model_validate({"event_type": "halt", "actor": "operator", "path_used": "api_halt",
                               "outcome": "aborted"})
