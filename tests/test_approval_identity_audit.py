"""Legacy identity audit notes never start a run or alter approval outcomes."""
import logging

import pytest

from chaosgen.orchestrator import ChaosOrchestrator
from chaosgen.storage.audit import AuditStore
from chaosgen.storage.run_resolver import resolve_run_history


@pytest.mark.parametrize("fingerprint", [None, "a" * 64])
def test_legacy_approval_note_is_persisted_without_a_phantom_run(tmp_path, fingerprint):
    orch = object.__new__(ChaosOrchestrator)
    orch.pending_experiments = []
    orch.logger = logging.getLogger("synthetic-approval")
    orch._audit_actor = "synthetic-operator"
    orch._audit_path_override = "api_hitl"
    orch._audit_path = "ai_hitl"
    orch._run_id = "previous-run"
    orch.current_experiment = None
    orch.audit_store = AuditStore(tmp_path / "audit.jsonl")
    assert orch.approve_and_run(expected_scenario_id=fingerprint) == {
        "ran": False, "outcome": None, "reason": "no pending experiments"
    }
    events = list(orch.audit_store.read_events())
    assert len(events) == (1 if fingerprint is None else 0)
    if events:
        assert events[0].event_type == "approval_identity_unchecked"
        assert events[0].path_used == "api_hitl"
        assert events[0].run_id is None
        assert "fingerprint absent" in events[0].notes
    assert resolve_run_history(audit_store=orch.audit_store) == []


def test_audit_write_failure_does_not_change_legacy_result(tmp_path, caplog):
    orch = object.__new__(ChaosOrchestrator)
    orch.pending_experiments = []
    orch.logger = logging.getLogger("synthetic-approval")
    orch._audit_actor = "synthetic-operator"
    orch._audit_path_override = None
    orch._audit_path = "ai_hitl"
    orch._run_id = None
    orch.current_experiment = None

    class UnavailableStore:
        def emit(self, **_fields):
            raise OSError("synthetic audit unavailable")

    orch.audit_store = UnavailableStore()
    assert orch.approve_and_run()["reason"] == "no pending experiments"
    assert "Audit emit failed" in caplog.text
