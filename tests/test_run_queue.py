"""The two gates and the saved queue. No adapter, probe, model or cluster is contacted."""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from chaosgen.advisor.scenario_catalog import ScenarioCatalog
from chaosgen.api.app import create_app
from chaosgen.config.settings import ChaosGenSettings
from chaosgen.orchestrator import ChaosOrchestrator
from chaosgen.schemas.faults import (
    ChaosExperiment, FaultType, ProcessFaultSpec, TargetSpec, TargetType, scenario_content_id,
)
from chaosgen.schemas.scenarios import AdvisorReport
from chaosgen.storage.audit import AuditStore
from chaosgen.storage.run_queue import load_queue, queue_stage, save_queue
from chaosgen.ucal import capability

OPERATOR = {"X-Operator-Name": "queue-tester"}
CHECK = {"http_health": {"url": "http://svc.ns.svc.cluster.local/health"}}


def script(name="kill", target="svc", duration="10s", check=CHECK, faults=1):
    return ChaosExperiment(
        name=name,
        target=TargetSpec(type=TargetType.SERVICE, name=target, namespace="ns"),
        faults=[ProcessFaultSpec(fault_type=FaultType.PROCESS_KILL, duration=duration) for _ in range(faults)],
        steady_state_check=dict(check) if check else None,
    )


def submit(orch, *scripts, **kwargs):
    return orch.run_ai_experiment(AdvisorReport(anomalies_found=1, generated_experiments=list(scripts)), **kwargs)


def identity(orch, index=0):
    return scenario_content_id(orch.pending_experiments[index])


@pytest.fixture
def orch(monkeypatch):
    def ready(experiments, **_):
        for exp in experiments:
            exp.readiness_state, exp.readiness_reasons = "ready", []
        return experiments

    monkeypatch.setattr(capability, "annotate_experiments_readiness", ready)
    orchestrator = ChaosOrchestrator()
    orchestrator._cg_settings = ChaosGenSettings()
    orchestrator.set_audit_context(actor="queue-tester")
    orchestrator.injected = []
    monkeypatch.setattr(orchestrator, "approve_experiment",
                        lambda: orchestrator.injected.append(orchestrator.current_experiment.name))
    return orchestrator


@pytest.fixture
def client(orch):
    with TestClient(create_app(orchestrator=orch, mutating_lock=threading.Lock()), headers=OPERATOR) as test_client:
        yield test_client


def test_approve_never_injects_and_arm_needs_approval(orch, client):
    submit(orch, script())
    params = {"expected_scenario_id": identity(orch)}

    refused = client.post("/v1/pending/0/arm", params=params).json()
    assert not refused["ran"] and "not approved" in refused["reason"]
    assert orch.injected == []

    assert client.post("/v1/pending/0/approve-script", params=params).json()["approved"]
    assert orch.injected == []
    assert queue_stage(orch.pending_experiments[0]) == "queued"
    assert [e.event_type for e in AuditStore().read_events()].count("approved") == 0

    assert client.post("/v1/pending/0/arm", params=params).json()["ran"]
    assert orch.injected == ["kill"]
    permission = [e for e in AuditStore().read_events() if e.event_type == "approved"]
    assert len(permission) == 1 and permission[0].run_id


def test_the_old_injecting_route_is_gone(orch, client):
    submit(orch, script(), approved=True)
    response = client.post("/v1/pending/0/approve", params={"expected_scenario_id": identity(orch)})
    assert response.status_code in (404, 405)
    assert orch.injected == []


def test_both_gates_require_the_current_fingerprint(orch, client):
    submit(orch, script())
    for gate in ("approve-script", "arm"):
        assert client.post(f"/v1/pending/0/{gate}").status_code == 422
        assert client.post(f"/v1/pending/0/{gate}", params={"expected_scenario_id": "0" * 64}).status_code == 409
    assert client.post("/v1/pending/0/reject", params={"expected_scenario_id": "0" * 64}).status_code == 409
    assert len(orch.pending_experiments) == 1 and orch.injected == []


def test_approve_needs_a_success_check(orch):
    submit(orch, script(check=None))
    result = orch.approve_script(0, expected_scenario_id=identity(orch))
    assert not result["approved"] and "success check" in result["reason"]


def test_an_edit_revokes_approval(orch):
    submit(orch, script(), approved=True)
    orch.pending_experiments[0].faults[0].duration = "90s"
    assert queue_stage(orch.pending_experiments[0]) == "approval"
    assert not orch.arm_and_run(0, expected_scenario_id=identity(orch))["ran"]
    assert orch.injected == []


def test_approval_cannot_be_set_through_json():
    forged = {**script().model_dump(mode="json"), "_queue": {"approved_id": scenario_content_id(script())}}
    assert queue_stage(ChaosExperiment.model_validate(forged)) == "approval"
    assert "_queue" not in script().model_dump()


def test_submit_appends_and_gives_unique_names(orch):
    submit(orch, script())
    assert submit(orch, script(target="other")) == ["kill-2"]
    assert submit(orch, script()) == ["kill"]
    assert [exp.name for exp in orch.pending_experiments] == ["kill", "kill-2"]


def test_generated_script_cannot_displace_an_approved_one(orch):
    submit(orch, script(), approved=True)
    approved_id = identity(orch)
    weaker = {"http_health": {"url": "http://elsewhere.ns.svc.cluster.local/"}}
    assert submit(orch, script(check=weaker)) == ["kill-2"]
    assert identity(orch) == approved_id
    assert [queue_stage(exp) for exp in orch.pending_experiments] == ["queued", "approval"]


def test_reject_stage_leaves_the_other_gate(orch):
    submit(orch, script())
    submit(orch, script("second"), approved=True)
    assert orch.reject_stage("approval") == 1
    assert [exp.name for exp in orch.pending_experiments] == ["second"]
    assert orch.state == "pending_approval"


def test_gui_replace_keeps_rows_aligned_with_indices(orch):
    submit(orch, script("older"), approved=True)
    assert submit(orch, script("first"), script("first"), script("third"), replace=True) == ["first", "first-2", "third"]
    assert [exp.name for exp in orch.pending_experiments] == ["first", "first-2", "third"]


def test_restart_restores_the_queue_without_running(orch, tmp_path):
    path = tmp_path / "queue.json"
    orch.enable_queue_persistence(path)
    submit(orch, script("waits"))
    submit(orch, script("ready"), approved=True)

    restarted = ChaosOrchestrator()
    restarted.enable_queue_persistence(path)
    assert [queue_stage(exp) for exp in restarted.pending_experiments] == ["approval", "queued"]
    assert restarted.state == "pending_approval" and restarted.current_experiment is None


def test_an_armed_script_never_comes_back_after_restart(orch, tmp_path):
    path = tmp_path / "queue.json"
    orch.enable_queue_persistence(path)
    submit(orch, script(), script("stays"), approved=True)
    saved_at_injection = []
    orch.approve_experiment = lambda: saved_at_injection.extend(exp.name for exp in load_queue(path))
    assert orch.arm_and_run(0, expected_scenario_id=identity(orch))["ran"]
    assert saved_at_injection == ["stays"]


def test_arm_refuses_when_the_queue_cannot_be_saved(orch, monkeypatch):
    submit(orch, script(), approved=True)
    monkeypatch.setattr(orch, "_save_queue", lambda: False)
    result = orch.arm_and_run(0, expected_scenario_id=identity(orch))
    assert not result["ran"] and "could not be saved" in result["reason"]
    assert orch.injected == [] and not orch._consumed_approvals


def test_removed_during_probes_is_not_injected(orch, monkeypatch):
    submit(orch, script(), script("other"), approved=True)
    expected = identity(orch)
    monkeypatch.setattr(capability, "annotate_experiments_readiness",
                        lambda experiments, **_: orch.pending_experiments.pop(0))
    assert not orch.arm_and_run(0, expected_scenario_id=expected)["ran"]
    assert orch.injected == []


def test_unreadable_queue_is_kept_and_starts_empty(tmp_path):
    path = tmp_path / "queue.json"
    path.write_text("{broken", encoding="utf-8")
    assert load_queue(path) == []
    assert list(tmp_path.glob("queue.json.unreadable-*"))


def test_an_approval_written_into_the_file_is_not_trusted(tmp_path):
    path = tmp_path / "queue.json"
    exp = script()
    save_queue(path, [exp])
    body = json.loads(path.read_text(encoding="utf-8"))
    body["items"][0]["experiment"]["faults"][0]["duration"] = "90s"
    edited = ChaosExperiment.model_validate(body["items"][0]["experiment"])
    body["items"][0]["info"]["approved_id"] = scenario_content_id(edited)
    path.write_text(json.dumps(body), encoding="utf-8")

    loaded, = load_queue(path)
    assert loaded.faults[0].duration == "90s" and queue_stage(loaded) == "approval"


@pytest.mark.parametrize("damage", ["unsigned", "other_key"])
def test_an_unverified_queue_keeps_its_items_but_not_their_approval(tmp_path, damage):
    path = tmp_path / "queue.json"
    exp = script()
    exp._queue = {"approved_id": scenario_content_id(exp)}
    save_queue(path, [exp])
    assert queue_stage(load_queue(path)[0]) == "queued"
    if damage == "unsigned":
        body = json.loads(path.read_text(encoding="utf-8"))
        del body["signature"]
        path.write_text(json.dumps(body), encoding="utf-8")
    else:
        (tmp_path / "queue.key").write_bytes(b"\0" * 32)

    loaded, = load_queue(path)
    assert loaded.name == "kill" and queue_stage(loaded) == "approval"
    assert not list(tmp_path.glob("queue.json.unreadable-*"))


def test_every_catalog_script_keeps_its_fingerprint_on_disk(tmp_path):
    scripts = [entry.build() for entry in ScenarioCatalog().iter_all() if not entry.unavailable_reason]
    assert scripts
    path = tmp_path / "queue.json"
    save_queue(path, scripts)
    assert [scenario_content_id(exp) for exp in load_queue(path)] == [scenario_content_id(exp) for exp in scripts]
    assert json.loads(path.read_text(encoding="utf-8"))["schema"]


def test_run_keeps_its_operator_while_the_queue_is_edited(orch):
    orch.set_audit_context(actor="armer", path_used="api_hitl")
    assert orch.claim_api_run()
    orch.set_audit_context(actor="editor")
    orch._audit_emit("inject_started", experiment_name="kill")
    orch._audit_emit("script_approved", run_id=None, experiment_name="next")
    orch.release_api_run()
    actors = {event.event_type: event.actor for event in AuditStore().read_events()}
    assert actors["inject_started"] == "armer" and actors["script_approved"] == "editor"


def test_script_approval_is_not_a_run(orch):
    from chaosgen.storage.run_resolver import resolve_run_history

    submit(orch, script())
    assert orch.approve_script(0, expected_scenario_id=identity(orch))["approved"]
    assert "script_approved" in [event.event_type for event in AuditStore().read_events()]
    assert not resolve_run_history(audit_store=AuditStore())


def test_several_faults_on_one_service_are_refused():
    experiment = script(faults=2)
    capability.annotate_experiments_readiness(
        [experiment], list_crds=lambda: ["podchaos.chaos-mesh.org"], check_controller=lambda: True,
        check_run_rbac=lambda: True, target_resolvable=True,
    )
    assert experiment.readiness_state == "missing_adapter"
    assert "Several faults on one service" in experiment.readiness_reasons[0]
