"""Batch runner: stages in order through the Arm gate. No adapter, probe or cluster is contacted."""

from __future__ import annotations

import threading

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from chaosgen.api.app import create_app
from chaosgen.config.settings import ChaosGenSettings
from chaosgen.orchestrator import ChaosOrchestrator
from chaosgen.storage.run_queue import queue_info
from chaosgen.ucal import capability

OPERATOR = {"X-Operator-Name": "batch-tester"}
CHECK = {"http_health": "http://synthetic.invalid/health", "abort_if": {"query": "others_unready"}}


def _step(name, target):
    return {"name": name, "target": {"type": "service", "name": target, "namespace": "ns"},
            "steady_state_check": CHECK, "faults": [{"fault_type": "process_kill", "duration": "10s"}]}


def _batch(*stages, gap=0):
    return {"name": "chain", "gap_seconds": gap,
            "stages": [{"steps": [_step(*s) for s in stage]} for stage in stages]}


THREE = _batch([("a", "cart")], [("b", "checkout")], [("c", "ads")])


@pytest.fixture
def orch(monkeypatch):
    def ready(experiments, **_):
        for exp in experiments:
            exp.readiness_state, exp.readiness_reasons = "ready", []
        return experiments

    monkeypatch.setattr(capability, "annotate_experiments_readiness", ready)
    orchestrator = ChaosOrchestrator()
    orchestrator._cg_settings = ChaosGenSettings()
    orchestrator._claim_mesh_run = lambda: (False, None)
    orchestrator.set_audit_context(actor="batch-tester")
    monkeypatch.setattr(orchestrator, "_direct_run_block_reason", lambda exp: None)
    orchestrator.injected, orchestrator.outcomes = [], {}

    def inject():
        name = orchestrator.current_experiment.name
        orchestrator.injected.append(name)
        orchestrator.last_outcome = orchestrator.outcomes.get(name, "PASS")
        if orchestrator.outcomes.get(name) == "HALT":
            orchestrator.request_cancellation("tester")
            orchestrator.last_outcome = "ABORTED"
    monkeypatch.setattr(orchestrator, "approve_experiment", inject)
    return orchestrator


@pytest.fixture
def client(orch):
    with TestClient(create_app(orchestrator=orch, mutating_lock=threading.Lock()), headers=OPERATOR) as test_client:
        yield test_client


def _queue(client, batch=THREE):
    content_id = client.post("/v1/batch/check", json=batch).json()["content_id"]
    assert client.post("/v1/batch/queue", json={"batch": batch, "expected_content_id": content_id}).status_code == 200
    return content_id


def _arm(client, content_id):
    return client.post("/v1/batch/arm", params={"content_id": content_id}).json()


def test_stages_run_in_order_and_each_gets_its_own_run(orch, client):
    result = _arm(client, _queue(client))
    assert orch.injected == ["a", "b", "c"]
    assert (result["outcome"], result["stopped"], result["not_run"]) == ("PASS", None, [])
    assert [s["stage"] for s in result["stages"]] == [1, 2, 3]
    assert len({s["run_id"] for s in result["stages"]}) == 3
    assert client.get("/v1/pending").json()["pending"] == []


@pytest.mark.parametrize("outcome", ["FAIL", "INCONCLUSIVE"])
def test_a_stage_that_does_not_pass_stops_the_batch_and_drops_the_rest(orch, client, outcome):
    orch.outcomes["b"] = outcome
    result = _arm(client, _queue(client))
    assert orch.injected == ["a", "b"]
    assert (result["outcome"], result["not_run"]) == (outcome, ["c"])
    assert "stage 2" in result["stopped"]
    assert "c" not in [e.name for e in orch.pending_experiments]
    assert client.get("/v1/pending").json()["pending"] == []


def test_halt_during_a_stage_stops_before_the_next(orch, client):
    orch.outcomes["a"] = "HALT"
    result = _arm(client, _queue(client))
    assert orch.injected == ["a"]
    assert (result["outcome"], result["not_run"]) == ("ABORTED", ["b", "c"])
    assert result["stopped"].startswith("HALT during stage 1")


def test_halt_during_the_gap_stops_before_the_next_stage(orch, client, monkeypatch):
    content_id = _queue(client, _batch([("a", "cart")], [("b", "checkout")], gap=5))
    original = orch.approve_and_run

    def run_then_halt(*args, **kwargs):
        result = original(*args, **kwargs)
        threading.Timer(0.3, lambda: orch.request_cancellation("tester")).start()
        return result
    monkeypatch.setattr(orch, "approve_and_run", run_then_halt)
    result = _arm(client, content_id)
    assert orch.injected == ["a"]
    assert result["stopped"] == "HALT before stage 2" and result["outcome"] == "ABORTED"


def test_an_incomplete_batch_is_refused_and_nothing_runs(orch, client):
    content_id = _queue(client)
    orch.reject_pending_at(1)
    result = _arm(client, content_id)
    assert not result["ran"] and "incomplete: 2 of 3" in result["reason"]
    assert orch.injected == []


def test_a_changed_step_is_refused(orch, client):
    content_id = _queue(client)
    orch.pending_experiments[2].faults[0].duration = "20s"
    result = _arm(client, content_id)
    assert not result["ran"] and "changed" in result["reason"] and orch.injected == []


def test_a_parallel_stage_runs_once_and_reports_every_step_with_one_run_id(orch, client):
    content_id = _queue(client, _batch([("a", "cart"), ("b", "checkout"), ("c", "ads")], [("d", "email")]))
    peers_seen = []
    original = orch.approve_experiment

    def inject():
        peers_seen.append([p.name for p in orch._parallel_peers])
        original()
    orch.approve_experiment = inject
    result = _arm(client, content_id)
    assert orch.injected == ["a", "d"] and peers_seen == [["b", "c"], []]
    assert [(s["stage"], s["name"]) for s in result["stages"]] == [(1, "a"), (1, "b"), (1, "c"), (2, "d")]
    assert len({s["run_id"] for s in result["stages"][:3]}) == 1 and result["stages"][3]["run_id"] != result["stages"][0]["run_id"]
    assert orch._parallel_peers == [] and client.get("/v1/pending").json()["pending"] == []


def test_a_blocked_parallel_step_stops_the_stage_before_anything_is_injected(orch, client, monkeypatch):
    content_id = _queue(client, _batch([("a", "cart"), ("b", "checkout")]))
    monkeypatch.setattr(orch, "_direct_run_block_reason", lambda exp: "readiness_state='requires_setup'" if exp.name == "b" else None)
    result = _arm(client, content_id)
    assert orch.injected == [] and result["outcome"] == "BLOCKED"
    assert "b: readiness_state" in result["stages"][0]["reason"]
    assert client.get("/v1/pending").json()["pending"] == []

def test_unknown_batch_and_concurrent_run_are_refused(orch, client):
    assert "No queued batch" in _arm(client, "0" * 64)["reason"]
    orch.claim_api_run()
    assert client.post("/v1/batch/arm", params={"content_id": "0" * 64}).status_code == 409


def test_gap_is_stored_with_each_step(orch, client):
    _queue(client, _batch([("a", "cart")], [("b", "checkout")], gap=45))
    assert {queue_info(e)["batch"]["gap_seconds"] for e in orch.pending_experiments} == {45}


def test_a_checked_batch_saves_as_a_reusable_template_and_a_changed_one_does_not(orch, client):
    content_id = client.post("/v1/batch/check", json=THREE).json()["content_id"]
    assert client.post("/v1/batch/templates", json={"batch": THREE, "expected_content_id": "0" * 64}).status_code == 409
    saved = client.post("/v1/batch/templates", json={"batch": THREE, "expected_content_id": content_id})
    assert saved.status_code == 200 and orch.injected == [] and orch.pending_experiments == []
    templates = client.get("/v1/batch/templates").json()["templates"]
    assert [(t["name"], t["saved_by"]) for t in templates] == [("chain", "batch-tester")]
    step = templates[0]["batch"]["stages"][0]["steps"][0]
    assert "steady_state_check" not in step and "pinned_infra_id" not in step  # reusable on any profile
    assert client.post("/v1/batch/templates", json={"batch": THREE, "expected_content_id": content_id}).status_code == 200
    assert client.get("/v1/batch/templates").json()["count"] == 1  # same name replaces
    assert client.delete("/v1/batch/templates/chain").json()["deleted"] is True
    assert client.delete("/v1/batch/templates/chain").status_code == 404


def test_each_stage_keeps_its_own_verdict_and_evidence(orch, client, monkeypatch):
    from types import SimpleNamespace

    from chaosgen.advisor import report_store
    from chaosgen.evaluation.expectation_verdict import ExpectationVerdictReport

    original = orch.approve_experiment

    def inject_and_judge():
        original()
        report = ExpectationVerdictReport(claim="c", verdict="pass", rationale="r", checks=[],
                                          metadata={"run_id": orch._run_id, "effect": {"detail": f"effect of {orch.current_experiment.name}"},
                                                    "recovery_status": "pass", "cleanup_status": "pass"})
        report_store.save_verdict_report(report)
        orch.last_verdict_report = report
    monkeypatch.setattr(orch, "approve_experiment", inject_and_judge)
    result = _arm(client, _queue(client))
    assert [s["effect"] for s in result["stages"]] == ["effect of a", "effect of b", "effect of c"]
    first = result["stages"][0]["run_id"]
    assert client.get(f"/v1/verdict/run/{first}").json()["metadata"]["effect"]["detail"] == "effect of a"
    assert client.get("/v1/verdict/run/not-a-uuid").status_code == 422


def test_halting_a_parallel_stage_marks_every_step_aborted(orch, client):
    orch.outcomes["a"] = "HALT"
    result = _arm(client, _queue(client, _batch([("a", "cart"), ("b", "checkout")])))
    assert [(s["name"], s["outcome"]) for s in result["stages"]] == [("a", "ABORTED"), ("b", "ABORTED")]
    assert result["outcome"] == "ABORTED"


def test_the_batch_verdict_rolls_up_stages_and_services_and_is_saved(orch, client):
    batch = _batch([("a", "checkout")], [("c", "cart")], [("d", "ads"), ("e", "cart")])
    orch.outcomes["c"] = "FAIL"
    content_id = _queue(client, batch)
    verdict = _arm(client, content_id)["verdict"]
    assert verdict["outcome"] == "FAIL"
    assert verdict["headline"] == "FAIL: 1 of 3 stage(s) passed; stage 2 ended FAIL; 2 step(s) not run"
    assert [(s["stage"], s["mode"], s["outcome"]) for s in verdict["stages"]] == [
        (1, "chain", "PASS"), (2, "chain", "FAIL"), (3, "parallel", "NOT_RUN")]
    services = {s["target"]: (s["outcome"], [r["stage"] for r in s["results"]]) for s in verdict["services"]}
    assert services == {"ns/checkout": ("PASS", [1]), "ns/cart": ("FAIL", [2, 3]), "ns/ads": ("NOT_RUN", [3])}
    assert verdict["armed_by"] == "batch-tester" and verdict["finished_at"]
    for read in (client.get("/v1/batch/verdict").json(), client.get(f"/v1/batch/verdict/{content_id}").json()):
        rating = read.pop("resilience")
        assert read == verdict
        assert rating["class"] == "not_judged"  # the fake records no failed recovery, and its run window has not settled
    assert client.get(f"/v1/batch/verdict/{'0' * 64}").status_code == 404
    assert client.get("/v1/batch/verdict/not-hex").status_code == 422


def test_a_halted_batch_is_aborted_overall_even_when_the_rest_passed(orch, client):
    orch.outcomes["b"] = "HALT"
    verdict = _arm(client, _queue(client))["verdict"]
    assert verdict["outcome"] == "ABORTED"
    assert [s["outcome"] for s in verdict["stages"]] == ["PASS", "ABORTED", "NOT_RUN"]


def test_the_batch_verdict_is_audited(orch, client, monkeypatch):
    events = []
    monkeypatch.setattr(orch, "_audit_emit", lambda event, **fields: events.append((event, fields)))
    _arm(client, _queue(client))
    batch = [fields for event, fields in events if event == "batch_verdict"]
    assert len(batch) == 1 and "PASS: 3 of 3 stage(s) passed" in batch[0]["notes"]


def test_the_batch_verdict_event_is_not_listed_as_a_run(orch, client):
    _arm(client, _queue(client))
    runs = client.get("/v1/experiments/history").json()["runs"]
    assert len(runs) == 3 and not any(str(r.get("run_id", "")).startswith("legacy-") for r in runs)


@pytest.mark.parametrize("failing", ["a", "b"])
def test_a_step_that_fails_to_inject_is_error_and_its_peers_did_not_run(orch, client, failing):
    content_id = _queue(client, _batch([("a", "cart"), ("b", "checkout")], [("c", "ads")]))
    original = orch.approve_experiment

    def inject_fails():
        original()
        orch.last_outcome = "ERROR"
        orch._inject_failure = {"run_id": orch._run_id, "step": failing, "error": "admission webhook denied"}
    orch.approve_experiment = inject_fails
    result = _arm(client, content_id)

    rows = {s["name"]: s for s in result["stages"]}
    other = "b" if failing == "a" else "a"
    assert rows[failing]["outcome"] == "ERROR"
    assert rows[failing]["reason"] == "failed to inject: admission webhook denied"
    assert rows[other]["outcome"] == "NOT_RUN" and f"{failing} failed to inject" in rows[other]["reason"]
    assert result["outcome"] == "ERROR" and result["not_run"] == ["c"]
    stage1 = result["verdict"]["stages"][0]
    assert stage1["outcome"] == "ERROR" and "stage 1 ended ERROR" in result["verdict"]["headline"]


def _queue_copy(client, batch=THREE):
    content_id = client.post("/v1/batch/check", json=batch).json()["content_id"]
    body = client.post("/v1/batch/queue", json={"batch": batch, "expected_content_id": content_id}).json()
    return content_id, body["queue_id"]


def test_two_copies_of_one_batch_are_armed_by_queue_id_and_run_separately(orch, client):
    content_id, first = _queue_copy(client)
    _, second = _queue_copy(client)
    refused = _arm(client, content_id)  # the content_id alone no longer says which copy
    assert not refused["ran"] and "2 copies" in refused["reason"] and orch.injected == []

    result = client.post("/v1/batch/arm", params={"queue_id": first}).json()
    assert result["outcome"] == "PASS" and len(orch.injected) == 3
    left = {orch._queue_id(exp) for exp in orch.pending_experiments if exp.name not in orch._consumed_approvals}
    assert left == {second}  # the other copy is untouched and can still run
    assert client.post("/v1/batch/arm", params={"queue_id": second}).json()["outcome"] == "PASS"
    assert len(orch.injected) == 6


def test_remove_takes_one_copy_out_and_never_injects(orch, client):
    _, first = _queue_copy(client)
    _, second = _queue_copy(client)
    gone = client.delete(f"/v1/batch/queue/{first}")
    assert gone.status_code == 200 and gone.json()["removed"] and len(gone.json()["names"]) == 3
    assert {orch._queue_id(exp) for exp in orch.pending_experiments} == {second} and orch.injected == []
    rejected = [e for e in orch.audit_store.read_events() if e.event_type == "rejected"]
    assert len(rejected) == 3 and all("removed from the queue by the operator" in e.notes for e in rejected)
    assert client.delete(f"/v1/batch/queue/{first}").status_code == 404


def test_a_running_copy_cannot_be_removed(orch, client, monkeypatch):
    _, queue_id = _queue_copy(client)
    seen = {}
    original = orch.approve_experiment

    def try_remove_while_running():
        seen["during"] = orch.remove_batch(queue_id)
        original()
    orch.approve_experiment = try_remove_while_running
    result = client.post("/v1/batch/arm", params={"queue_id": queue_id}).json()
    assert seen["during"] == {"removed": False, "reason": "This batch is running. HALT it, or wait for it to finish."}
    assert result["outcome"] == "PASS" and orch._running_batch is None


def test_a_parallel_main_step_row_shows_its_own_outcome_not_the_stage_worst(orch, client):
    from types import SimpleNamespace

    content_id = _queue(client, _batch([("a", "cart"), ("b", "checkout")]))
    original = orch.approve_experiment

    def peer_inconclusive():
        original()
        orch.last_outcome = "INCONCLUSIVE"  # the run is as good as its worst step
        orch.last_verdict_report = SimpleNamespace(metadata={
            "run_id": orch._run_id, "run_outcome": "INCONCLUSIVE", "main_outcome": "PASS",
            "peers": [{"name": "b", "outcome": "INCONCLUSIVE", "effect": {"detail": "no change in traffic"}}]})
    orch.approve_experiment = peer_inconclusive
    result = _arm(client, content_id)
    rows = {s["name"]: s["outcome"] for s in result["stages"]}
    assert rows == {"a": "PASS", "b": "INCONCLUSIVE"}
    assert result["outcome"] == "INCONCLUSIVE" and result["verdict"]["stages"][0]["outcome"] == "INCONCLUSIVE"


def test_a_template_is_filed_with_architecture_tags_and_hypothesis(orch, client):
    content_id = client.post("/v1/batch/check", json=THREE).json()["content_id"]
    body = {"batch": THREE, "expected_content_id": content_id, "architecture": "microservices",
            "tags": ["cpu", "autoscaling", "cpu"], "hypothesis": "  checkout keeps answering  "}
    assert client.post("/v1/batch/templates", json=body).status_code == 200
    [template] = client.get("/v1/batch/templates").json()["templates"]
    assert (template["architecture"], template["tags"], template["hypothesis"]) == (
        "microservices", ["autoscaling", "cpu"], "checkout keeps answering")
    for bad in ({"architecture": "mainframe"}, {"tags": ["Not Valid"]}, {"tags": [f"t{i}" for i in range(13)]}):
        assert client.post("/v1/batch/templates", json={**body, **bad}).status_code == 422
    plain = client.post("/v1/batch/templates", json={"batch": THREE, "expected_content_id": content_id})
    assert plain.status_code == 200  # filing details are optional
    [template] = client.get("/v1/batch/templates").json()["templates"]
    assert (template["architecture"], template["tags"], template["hypothesis"]) == ("unknown", [], None)


def test_status_names_the_running_batch_copy_and_history_shows_a_verifying_run_as_running(orch, client):
    _, queue_id = _queue_copy(client)
    seen = {}
    original = orch.approve_experiment

    def look_while_running():
        original()
        seen["status"] = client.get("/v1/status").json()["running_batch"]
        orch.state = "verifying"  # the audit already says inject_finished; the verdict is not in yet
        orch._audit_emit("inject_finished", outcome="success")
        seen["history"] = next(r for r in client.get("/v1/experiments/history").json()["runs"] if r["run_id"] == orch._run_id)
        orch.state = "idle"
    orch.approve_experiment = look_while_running
    client.post("/v1/batch/arm", params={"queue_id": queue_id})
    assert seen["status"] == queue_id
    assert (seen["history"]["status"], seen["history"]["outcome"]) == ("RUNNING", None)
    assert client.get("/v1/status").json()["running_batch"] is None


def test_a_batch_sent_again_after_its_run_finished_is_queued_visibly_and_runs(orch, client):
    one = _batch([("solo", "cart")])
    _, first = _queue_copy(client, one)
    assert client.post("/v1/batch/arm", params={"queue_id": first}).json()["outcome"] == "PASS"
    # as live: the finished step has left the queue, but its name is still remembered as consumed
    orch.pending_experiments = [e for e in orch.pending_experiments if e.name not in orch._consumed_approvals]
    assert "solo" in orch._consumed_approvals
    _, second = _queue_copy(client, one)  # live: this copy was invisible and Arm said "no queued batch"
    pending = client.get("/v1/pending").json()["pending"]
    assert [row["batch"]["queue_id"] for row in pending] == [second]
    assert pending[0]["name"] == "solo" and "solo" not in orch._consumed_approvals  # shown, and Arm finds it
    assert client.post("/v1/batch/arm", params={"queue_id": second}).json()["outcome"] == "PASS"
    assert len(orch.injected) == 2  # both sends ran


def test_halt_with_nothing_running_stops_nothing_and_leaves_the_last_run_alone(orch, client):
    _, queue_id = _queue_copy(client, _batch([("solo", "cart")]))
    client.post("/v1/batch/arm", params={"queue_id": queue_id})
    last_run, rolled = orch._run_id, []
    orch.trigger_rollback = lambda: rolled.append(1)
    orch.last_outcome, orch.state = "PASS", "idle"
    orch._halt_actor = "batch-tester"
    result = orch.halt_active_experiment()
    assert result["stopped"] is False and rolled == [] and orch.last_outcome == "PASS"
    halt = [e for e in orch.audit_store.read_events() if e.event_type == "halt"][-1]
    assert halt.run_id is None and "nothing was running" in halt.notes
    assert all(not (e.run_id == last_run and e.event_type in ("halt", "rollback"))
               for e in orch.audit_store.read_events())


def test_the_run_log_covers_every_stage_of_the_batch_in_order(orch, client):
    seen = {}
    original = orch.approve_experiment

    def look_during_stage_two():
        original()
        if orch.current_experiment.name == "b":
            orch.state = "injecting"
            seen["during"] = client.get("/v1/runs/active/log").json()["lines"]
            orch.state = "idle"
    orch.approve_experiment = look_during_stage_two
    result = _arm(client, _queue(client))
    runs = [s["run_id"] for s in result["stages"]]
    headers = [line for line in seen["during"] if line.startswith("=== batch")]
    assert headers == [f"=== batch chain: stage 1 of 3 (run {runs[0][:8]}) ===",
                       f"=== batch chain: stage 2 of 3 (run {runs[1][:8]}) - in progress ==="]
    body = client.get("/v1/runs/active/log").json()
    after = [line for line in body["lines"] if line.startswith("=== batch")]
    assert after == [f"=== batch chain: stage {n} of 3 (run {runs[n - 1][:8]}) ===" for n in (1, 2, 3)]
    assert "batch" in body["sources"]
    stage_one = body["lines"][body["lines"].index(after[0]) + 1:body["lines"].index(after[1])]
    assert "target: service ns/cart" in stage_one and any("[approved]" in line for line in stage_one)


def test_each_run_keeps_its_own_verdict_and_names_the_catalog_entry_it_was_filled_from(orch, client):
    from chaosgen.advisor import report_store

    content_id = client.post("/v1/batch/check", json=THREE).json()["content_id"]
    sent = [client.post("/v1/batch/queue", json={"batch": THREE, "expected_content_id": content_id,
                                                 "source_template": source}).json()["queue_id"]
            for source in ("cart-latency", None)]
    orch.outcomes["a"] = "FAIL"
    first = client.post("/v1/batch/arm", params={"queue_id": sent[0]}).json()["verdict"]
    orch.outcomes.pop("a")
    second = client.post("/v1/batch/arm", params={"queue_id": sent[1]}).json()["verdict"]
    assert (first["queue_id"], first["source_template"], first["outcome"]) == (sent[0], "cart-latency", "FAIL")
    assert (second["queue_id"], second["source_template"], second["outcome"]) == (sent[1], None, "PASS")
    assert {v["queue_id"]: v["outcome"] for v in report_store.batch_run_verdicts()} == {sent[0]: "FAIL", sent[1]: "PASS"}
    assert report_store.load_batch_run(sent[0], "batch") == THREE              # what the operator approved
    assert client.get(f"/v1/batch/runs/{sent[0]}/verdict").json()["outcome"] == "FAIL"


def test_a_proposal_edited_in_the_run_builder_is_approved_by_the_send_and_its_run_keeps_the_link(orch, client):
    from chaosgen.storage import host_proposals

    [proposal] = host_proposals.file("lab-a", {"kind": "kubernetes", "anomalies": [], "scenarios": [
        {"name": "chain", "content_id": "b" * 64, "explains": [], "batch": THREE}]}, {}, created_by="o", trigger="manual")
    edited = _batch([("a", "cart")], [("b", "checkout")])            # the operator dropped a stage
    content_id = client.post("/v1/batch/check", json=edited).json()["content_id"]
    send = lambda pid: client.post("/v1/batch/queue", json={"batch": edited, "expected_content_id": content_id,
                                                           "source_proposal": pid})
    assert send("0" * 16).status_code == 404 and orch.pending_experiments == []
    queued = send(proposal["id"]).json()
    closed = host_proposals.get(proposal["id"])
    assert closed["state"] == "approved" and closed["edited"] is True and closed["queued_id"] == queued["queue_id"]
    verdict = client.post("/v1/batch/arm", params={"queue_id": queued["queue_id"]}).json()["verdict"]
    assert verdict["source_proposal"] == proposal["id"]
    request = client.get(f"/v1/batch/runs/{queued['queue_id']}/request").json()
    assert request["batch"] == edited and request["source_proposal"] == proposal["id"]
