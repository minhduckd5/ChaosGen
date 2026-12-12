"""Catalog as a knowledge base: an entry saved before a run is DESCRIBED; Mark KNOWN and Add to Catalog take an
answered run; each entry has a run history.
Synthetic files only; nothing is queued, armed or analyzed."""
from threading import Lock
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from chaosgen.advisor import report_store
from chaosgen.api.routes import batch, catalog_runs, host_faults
from chaosgen.config.settings import ChaosGenSettings
from chaosgen.storage import batch_templates, fault_templates, host_proposals
from chaosgen.storage import host_fault_queue as q
from tests.test_host_fault_plan import PROFILE_ID
from tests.test_host_fault_routes import HEADERS, settings  # noqa: F401 - pytest fixture
from tests.test_host_scenario import SCENARIO, two_hosts

CONTENT = "a" * 64
BATCH = {"name": "cart-latency", "description": None, "gap_seconds": 30, "stages": [
    {"mode": "chain", "steps": [{"target": {"name": "cartservice", "namespace": "boutique"},
                                 "faults": [{"fault_type": "network_latency", "latency": "100ms", "duration": "30s"}]}]}]}
RESILIENT = {"class": "resilient", "reason": "no user impact over the run window"}


def verdict(queue_id, outcome="PASS", source=None, finished="2026-12-09T10:00:00+00:00"):
    return {"batch": "cart-latency", "content_id": CONTENT, "outcome": outcome, "headline": f"{outcome}: 1 of 1",
            "stopped": None, "services": [], "finished_at": finished, "armed_by": "synthetic-owner",
            "queue_id": queue_id, "infra_id": "connect-k8s:lab-a", "source_template": source,
            "stages": [{"stage": 1, "mode": "chain", "outcome": outcome, "steps": [
                {"step": 1, "name": "cart-latency-1", "target": "boutique/cartservice", "run_id": "11111111-2222-3333-4444-555555555555", "outcome": outcome}]}]}


def known():
    return [t for t in fault_templates.load_all() if t.get("knowledge")]


def ran(queue_id, **kw):
    report_store.save_batch_run_request(queue_id, BATCH)
    report_store.save_batch_verdict(verdict(queue_id, **kw))


@pytest.fixture
def client(settings, monkeypatch):  # noqa: F811
    monkeypatch.delenv("CHAOSGEN_GATEWAY_SECRET", raising=False)
    monkeypatch.setattr(batch, "cached_resilience", lambda v: RESILIENT)
    monkeypatch.setattr(host_faults, "_run_scenario", lambda *args: None)
    settings["doc"] = ChaosGenSettings.model_validate({"connect": {"host_profiles": [two_hosts().model_dump(mode="json")]}})
    app = FastAPI()
    for module in (host_faults, catalog_runs, batch):
        app.include_router(module.router)
    app.state.orchestrator = SimpleNamespace(set_audit_context=lambda **k: None)
    app.state.mutating_lock = Lock()
    with TestClient(app) as c:
        yield c


def add(client, **body):
    return client.post("/v1/catalog/from-run", json={"environment": "kubernetes", **body}, headers=HEADERS)


def test_a_second_run_of_the_same_batch_keeps_the_first_runs_verdict():
    ran("0123456789ab", outcome="PASS")
    ran("ba9876543210", outcome="FAIL")
    assert {v["queue_id"]: v["outcome"] for v in report_store.batch_run_verdicts()} == {
        "0123456789ab": "PASS", "ba9876543210": "FAIL"}
    assert report_store.load_batch_verdict(CONTENT)["queue_id"] == "ba9876543210"  # the content's latest run


@pytest.mark.parametrize("outcome", ["INCONCLUSIVE", "ABORTED", "ERROR", "HALTED"])
def test_a_run_with_no_answer_cannot_make_a_known_entry(client, outcome):
    ran("0123456789ab", outcome=outcome)
    response = add(client, run_id="0123456789ab")
    assert response.status_code == 409 and "no answer" in response.json()["detail"]
    assert known() == []


@pytest.mark.parametrize("outcome", ["PASS", "FAIL"])
def test_an_answered_run_saves_the_approved_batch_with_its_four_part_record(client, outcome):
    ran("0123456789ab", outcome=outcome)
    host_proposals._write([{"id": "p1", "profile_id": "lab-a", "state": "approved", "kind": "kubernetes",
                            "source": "model", "model": "synthetic-model", "trigger": "analyze",
                            "approved_by": "synthetic-approver", "queued_id": "0123456789ab",
                            "window": {"start": 100, "end": 200},
                            "scenario": {"name": "cart-latency", "why": "cart p95 rose with checkout errors"},
                            "anomalies": [{"id": "deviation:cartservice:latency_p95", "kind": "deviation",
                                           "unit": "cartservice", "signal": "latency_p95"},
                                          {"id": "impact:frontend:error_rate:160", "kind": "user_impact",
                                           "service": "frontend", "signal": "error_rate"}]}],
                          host_proposals.default_path())
    response = add(client, run_id="0123456789ab", name="cart-latency-known", architecture="microservices",
                   residual_risk="  ")
    assert response.status_code == 200, response.text
    [record] = known()
    assert record["name"] == "cart-latency-known" and record["environment"] == "kubernetes"
    assert record["source"] == "known" and record["architecture"] == "microservices"
    assert record["stages"] == fault_templates.from_kubernetes_batch(BATCH)    # as approved, its target now slot A
    assert record["stages"][0]["steps"][0]["slot"] == "A" and "target" not in record["stages"][0]["steps"][0]
    assert record["description"] == "cart p95 rose with checkout errors"
    knowledge = record["knowledge"]
    assert knowledge["state"] == "KNOWN"
    assert knowledge["signature"]["signals"] == ["deviation:latency_p95", "user_impact:error_rate"]
    assert knowledge["signature"]["units"] == ["cartservice"] and knowledge["signature"]["recorded"]
    assert knowledge["run_result"] == {"run_id": "0123456789ab", "content_id": CONTENT, "environment": "kubernetes",
                                       "profile": "lab-a",
                                       "finished_at": "2026-12-09T10:00:00+00:00", "expectation_verdict": outcome,
                                       "resilience": "resilient", "resilience_reason": RESILIENT["reason"],
                                       "residual_risk": None}
    assert knowledge["origin"]["kind"] == "model" and knowledge["origin"]["approved_by"] == "synthetic-approver"
    assert knowledge["origin"]["source_incident"] == {"profile_id": "lab-a", "window": {"start": 100, "end": 200}}


def test_a_run_built_by_hand_is_known_with_an_unrecorded_signature_and_a_taken_name_is_refused(client):
    ran("0123456789ab")
    assert add(client, run_id="0123456789ab").status_code == 200
    knowledge = known()[0]["knowledge"]
    assert knowledge["origin"]["kind"] == "operator" and knowledge["origin"]["approved_by"] == "synthetic-owner"
    assert knowledge["signature"]["signals"] == [] and not knowledge["signature"]["recorded"]
    assert add(client, run_id="0123456789ab").status_code == 409                # cart-latency is now taken


def test_a_run_whose_approved_batch_was_not_recorded_is_refused(client):
    report_store.save_batch_verdict(verdict("0123456789ab"))
    assert add(client, run_id="0123456789ab").status_code == 409
    assert add(client, run_id="ffffffffffff").status_code == 404


def test_built_ins_and_entries_saved_before_a_run_are_described_not_known(client):
    assert fault_templates.load_all() and known() == []
    batch_templates.save(BATCH, saved_by="synthetic-owner", content_id=CONTENT)
    assert "knowledge" not in batch_templates.load()[0]


def mark(client, **body):
    return client.post("/v1/catalog/mark-known", json={"environment": "kubernetes", **body}, headers=HEADERS)


def tpl(name="tpl", batch=BATCH):
    fault_templates.save(name, fault_templates.from_kubernetes_batch(batch), environment="kubernetes",
                         saved_by="synthetic-owner", gap_seconds=batch["gap_seconds"], architecture="microservices")


def test_an_operator_confirms_an_answered_run_and_its_template_becomes_known_once(client):
    tpl()
    ran("0123456789ab", outcome="FAIL", source="tpl")
    response = mark(client, run_id="0123456789ab", residual_risk="checkout has no timeout")
    assert response.status_code == 200, response.text
    assert response.json()["marked"] == ["tpl"]
    [record] = known()
    assert record["name"] == "tpl" and record["source"] == "saved"            # still the entry it was, now KNOWN
    assert record["knowledge"]["run_result"]["expectation_verdict"] == "FAIL"  # KNOWN describes the experiment
    assert record["knowledge"]["run_result"]["residual_risk"] == "checkout has no timeout"
    ran("ba9876543210", source="tpl")
    again = mark(client, run_id="ba9876543210")
    assert again.status_code == 409 and "listed in its history" in again.json()["detail"]
    assert known()[0]["knowledge"]["run_result"]["run_id"] == "0123456789ab"   # the first record is kept
    assert client.get("/v1/catalog/runs", params={"name": "tpl"}).json()["known"] is True


def test_mark_known_refuses_no_answer_no_entry_a_deleted_entry_and_a_changed_experiment(client):
    tpl()
    ran("111111111111", outcome="INCONCLUSIVE", source="tpl")
    ran("222222222222")                                   # built by hand, not from an entry
    ran("333333333333", source="gone")
    assert [mark(client, run_id=r).status_code for r in ("111111111111", "222222222222", "333333333333")] == [409, 409, 404]
    changed = {**BATCH, "stages": [{"mode": "chain", "steps": [{**BATCH["stages"][0]["steps"][0],
               "faults": [{"fault_type": "network_latency", "latency": "900ms", "duration": "30s"}]}]}]}
    report_store.save_batch_run_request("444444444444", changed)
    report_store.save_batch_verdict(verdict("444444444444", source="tpl"))
    refused = mark(client, run_id="444444444444")
    assert refused.status_code == 409 and "Add to Catalog" in refused.json()["detail"]
    assert known() == []


def test_a_confirmed_batch_run_makes_the_batch_and_the_template_it_was_filled_from_known(client):
    tpl()
    batch_templates.save(BATCH, saved_by="synthetic-owner", content_id=CONTENT, source_template="tpl")
    ran("0123456789ab", source="cart-latency")
    response = mark(client, run_id="0123456789ab")
    assert response.status_code == 200, response.text
    assert response.json()["marked"] == ["cart-latency", "tpl"]
    assert batch_templates.load()[0]["knowledge"] == response.json()["knowledge"] == known()[0]["knowledge"]


def test_a_template_and_a_batch_never_share_a_name(client):
    tpl("cart-latency")
    refused = client.post("/v1/batch/templates", json={"batch": BATCH, "expected_content_id": CONTENT}, headers=HEADERS)
    assert refused.status_code == 409 and "template named cart-latency" in refused.json()["detail"]
    assert batch_templates.load() == []


def test_filing_left_empty_comes_from_the_entry_the_run_was_filled_from(client):
    fault_templates.save("tpl", fault_templates.from_kubernetes_batch(BATCH), environment="kubernetes",
                         saved_by="synthetic-owner", architecture="microservices", tags=["cart"],
                         hypothesis="checkout p95 stays under 500 ms")
    ran("0123456789ab", source="tpl")
    assert add(client, run_id="0123456789ab", name="tpl-known", separate=True).status_code == 200
    record = next(t for t in known() if t["name"] == "tpl-known")
    assert (record["architecture"], record["tags"], record["hypothesis"]) == (
        "microservices", ["cart"], "checkout p95 stays under 500 ms")
    assert record["knowledge"]["origin"]["source_template"] == "tpl"


def test_a_run_whose_experiment_the_catalog_already_holds_marks_that_entry_instead_of_a_duplicate(client):
    """A new incident generated an experiment the Catalog already held as a DESCRIBED entry (lookup reuses KNOWN only)."""
    tpl("cart-twin")                                  # DESCRIBED, saved earlier from another proposal
    tpl("cart-slow", {**BATCH, "stages": [{"mode": "chain", "steps": [{**BATCH["stages"][0]["steps"][0],
        "faults": [{"fault_type": "network_latency", "latency": "900ms", "duration": "30s"}]}]}]})
    ran("0123456789ab")                               # the generated batch, not filled from any entry
    twins = client.get("/v1/catalog/twins", params={"environment": "kubernetes", "run_id": "0123456789ab"}).json()
    assert twins["twins"] == [{"name": "cart-twin", "kind": "template", "state": "DESCRIBED"}]   # not cart-slow

    refused = add(client, run_id="0123456789ab", name="cart-new")
    assert refused.status_code == 409 and "already holds this experiment as cart-twin" in refused.json()["detail"]
    assert mark(client, run_id="0123456789ab", name="cart-slow").status_code == 409   # not its experiment
    marked = mark(client, run_id="0123456789ab", name="cart-twin")
    assert marked.status_code == 200, marked.text
    assert [t["name"] for t in known()] == ["cart-twin"]
    assert client.get("/v1/catalog/runs", params={"name": "cart-twin"}).json()["runs"][0]["run_id"] == "0123456789ab"
    # the operator may still keep a separate entry, on purpose
    assert add(client, run_id="0123456789ab", name="cart-new", separate=True).status_code == 200


def test_history_lists_every_run_filled_from_an_entry_and_writes_nothing(client, tmp_path):
    ran("0123456789ab", source="tpl", finished="2026-12-08T10:00:00+00:00")
    ran("ba9876543210", outcome="FAIL", source="tpl", finished="2026-12-09T10:00:00+00:00")
    ran("cccccccccccc", source="other")
    fault_templates.load_all()   # the store seeds its built-ins on first read; the history itself must write nothing
    before = sorted((p.name, p.stat().st_mtime_ns) for p in tmp_path.rglob("*") if p.is_file())
    body = client.get("/v1/catalog/runs", params={"name": "tpl"}).json()
    assert [(r["run_id"], r["outcome"], r["answered"]) for r in body["runs"]] == [
        ("ba9876543210", "FAIL", True), ("0123456789ab", "PASS", True)]          # newest first, listed, not scored
    assert all(r["resilience"] == "resilient" and r["profile"] == "lab-a" for r in body["runs"])
    assert "score" not in body and body["known"] is False
    assert sorted((p.name, p.stat().st_mtime_ns) for p in tmp_path.rglob("*") if p.is_file()) == before
    assert client.get("/v1/batch/runs/ba9876543210/verdict").json()["outcome"] == "FAIL"


def test_a_bare_metal_run_from_a_catalog_entry_is_listed_and_can_be_added(client, monkeypatch):
    check = client.post(f"/v1/telemetry/systems/{PROFILE_ID}/scenario-check", json=SCENARIO).json()
    row = client.post(f"/v1/telemetry/systems/{PROFILE_ID}/scenario-queue", headers=HEADERS,
                      json={"scenario": SCENARIO, "content_id": check["content_id"], "source_template": "tpl"}).json()
    run_id = row["plan"]["run_id"]
    assert q.load()[0]["source_template"] == "tpl" and q.load()[0]["trusted"]   # the queue signature still holds
    assert add(client, environment="host", run_id=run_id).status_code == 409    # not finished yet
    q.update(run_id, state="done", outcome="success", finished_at=1765274400)
    monkeypatch.setattr(catalog_runs, "_host_rated", lambda r: ("PASS", {"class": "recovered", "reason": "impact ended"}))
    listed = client.get("/v1/catalog/runs", params={"name": "tpl"}).json()["runs"]
    assert [(r["run_id"], r["environment"], r["resilience"]) for r in listed] == [(run_id, "host", "recovered")]
    assert add(client, environment="host", run_id=run_id, name="surge-known").status_code == 422  # PASS, users hurt
    response = add(client, environment="host", run_id=run_id, name="surge-known",
                   residual_risk="the surge slowed the frontend for a minute; accepted, it recovered")
    assert response.status_code == 200, response.text
    record = next(t for t in known() if t["name"] == "surge-known")
    assert record["environment"] == "host" and record["stages"] == fault_templates.from_host_scenario(SCENARIO)
    assert record["knowledge"]["origin"]["source_template"] == "tpl"
    assert record["knowledge"]["signature"]["units"] == ["backend-jvm", "frontend-host"]
    history = client.get("/v1/catalog/runs", params={"name": "surge-known"}).json()
    assert history["known"] and [r["run_id"] for r in history["runs"]] == [run_id]   # its own run


def test_a_catalog_filled_run_takes_its_signals_from_the_proposal_the_entry_was_saved_from(client):
    impact = {"id": "impact:frontend:latency_p95:1", "kind": "user_impact", "service": "frontend", "signal": "latency_p95"}
    [proposal] = host_proposals.file("lab-a", {"kind": "kubernetes", "anomalies": [impact], "scenarios": [
        {"name": "cart-latency", "content_id": CONTENT, "explains": [impact["id"]]}]}, {}, created_by="o", trigger="auto")
    host_proposals.close(proposal["id"], "templated", template="tpl")
    tpl()
    ran("0123456789ab", source="tpl")
    assert mark(client, run_id="0123456789ab").status_code == 200
    signature = known()[0]["knowledge"]["signature"]
    assert signature["recorded"] is True and signature["signals"] == ["user_impact:latency_p95"]


@pytest.mark.parametrize("outcome,resilience,required", [
    ("PARTIAL", "resilient", False),  # a pre-2026-12-11 PARTIAL reads as FAIL: answered, no reason needed
    ("PASS", "recovered", True), ("PASS", "collapsed", True),
    ("PASS", "resilient", False), ("FAIL", "collapsed", False), ("FAIL", "resilient", False)])
def test_a_reason_is_required_only_where_the_checks_and_users_disagree(client, monkeypatch, outcome, resilience, required):
    monkeypatch.setattr(batch, "cached_resilience", lambda v: {"class": resilience, "reason": "synthetic"})
    tpl()
    ran("0123456789ab", outcome=outcome, source="tpl")
    bare = mark(client, run_id="0123456789ab")
    if not required:
        assert bare.status_code == 200, bare.text
        return
    assert bare.status_code == 422 and "Write the residual risk" in bare.json()["detail"]
    assert add(client, run_id="0123456789ab", name="new-one").status_code == 422
    assert mark(client, run_id="0123456789ab", residual_risk="   ").status_code == 422
    assert known() == []
    written = mark(client, run_id="0123456789ab", residual_risk="users saw 2.4 s p95; accepted, it recovered")
    assert written.status_code == 200
    assert known()[0]["knowledge"]["run_result"]["residual_risk"].startswith("users saw")


CPU = {"id": "deviation:application:jvm_cpu", "kind": "deviation", "unit": "application", "signal": "jvm_cpu"}
SURGE = {"id": "impact:gateway:client_error_rate:1", "kind": "user_impact", "service": "gateway",
         "signal": "client_error_rate"}


def k8s_proposal(content=CONTENT, scenario_batch=None):
    [row] = host_proposals.file("lab-a", {"kind": "kubernetes", "source": "model", "model": "synthetic-model",
                                          "anomalies": [CPU, SURGE], "scenarios": [
        {"name": "cart-latency", "content_id": content, "explains": [CPU["id"]], "batch": scenario_batch or BATCH}]},
        {"start": 100, "end": 200}, created_by="o", trigger="manual")
    return row


def test_a_run_edited_from_a_proposal_keeps_its_incident_and_says_it_was_edited(client):
    # the operator raised the dose after a run with no answer: what ran is not what was generated
    proposal = k8s_proposal(content="b" * 64)
    host_proposals.close(proposal["id"], "approved", queued_id="aaaaaaaaaaaa")
    ran("0123456789ab")
    saved = report_store.load_batch_run("0123456789ab", "verdict")
    report_store.save_batch_verdict({**saved, "source_proposal": proposal["id"]})
    assert add(client, run_id="0123456789ab", name="edited-known").status_code == 200
    knowledge = known()[0]["knowledge"]
    assert knowledge["signature"]["recorded"] is True
    assert knowledge["signature"]["signals"] == ["deviation:jvm_cpu", "user_impact:client_error_rate"]
    assert knowledge["signature"]["explained_ids"] == [CPU["id"]]
    assert knowledge["origin"]["kind"] == "model" and knowledge["origin"]["proposal_id"] == proposal["id"]
    assert knowledge["origin"]["edited"] is True
    request = client.get("/v1/batch/runs/0123456789ab/request").json()
    assert request["batch"] == BATCH and request["source_proposal"] == proposal["id"]


def test_a_proposal_approved_unchanged_is_not_marked_edited(client):
    proposal = k8s_proposal()
    host_proposals.close(proposal["id"], "approved", queued_id="0123456789ab")
    ran("0123456789ab")
    assert add(client, run_id="0123456789ab", name="as-generated").status_code == 200
    assert known()[0]["knowledge"]["origin"]["edited"] is False
    assert client.get("/v1/batch/runs/0123456789ab/request").json()["source_proposal"] == proposal["id"]


def test_a_batch_names_only_a_kubernetes_proposal_on_its_own_system():
    pinned = lambda pin: {**BATCH, "stages": [{**BATCH["stages"][0], "steps": [
        {**BATCH["stages"][0]["steps"][0], "pinned_infra_id": pin}]}]}
    proposal = k8s_proposal(scenario_batch=pinned("connect-kubernetes:lab-a"))
    assert batch.linked_proposal(None, BATCH) is None
    assert batch.linked_proposal(proposal["id"], pinned("connect-kubernetes:lab-a"))["id"] == proposal["id"]
    with pytest.raises(batch.HTTPException) as other_system:
        batch.linked_proposal(proposal["id"], pinned("connect-kubernetes:lab-b"))
    assert other_system.value.status_code == 409
    with pytest.raises(batch.HTTPException) as gone:
        batch.linked_proposal("0" * 16, BATCH)
    assert gone.value.status_code == 404
    [host] = host_proposals.file(PROFILE_ID, {"anomalies": [], "scenarios": [
        {"name": "s", "content_id": "c" * 64, "explains": [], "request": SCENARIO}]}, {}, created_by="o", trigger="manual")
    with pytest.raises(batch.HTTPException) as wrong_kind:
        batch.linked_proposal(host["id"], BATCH)
    assert wrong_kind.value.status_code == 409


def test_an_open_bare_metal_proposal_sent_edited_from_the_run_builder_is_approved_and_linked(client):
    [proposal] = host_proposals.file(PROFILE_ID, {"source": "model", "anomalies": [CPU], "scenarios": [
        {"name": "s", "content_id": "c" * 64, "explains": [CPU["id"]], "request": SCENARIO}]}, {},
        created_by="o", trigger="manual")
    check = client.post(f"/v1/telemetry/systems/{PROFILE_ID}/scenario-check", json=SCENARIO).json()
    send = lambda pid: client.post(f"/v1/telemetry/systems/{PROFILE_ID}/scenario-queue", headers=HEADERS,
                                   json={"scenario": SCENARIO, "content_id": check["content_id"], "source_proposal": pid})
    assert send("0" * 16).status_code == 404 and q.load() == []                 # nothing queued
    k8s = k8s_proposal()
    assert send(k8s["id"]).status_code == 409 and q.load() == []
    row = send(proposal["id"]).json()
    assert q.load()[0]["source_proposal"] == proposal["id"] and q.load()[0]["trusted"]
    closed = host_proposals.get(proposal["id"])
    assert closed["state"] == "approved" and closed["edited"] is True
    assert closed["queued_run_id"] == row["plan"]["run_id"]
