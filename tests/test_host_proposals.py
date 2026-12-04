"""Generated scenarios wait in Pending approvals: filed once, approved only through a fresh Check into the queue,
rejected, or saved to the Catalog as a multi-stage template. A proposal itself can never be armed."""
import asyncio
import threading

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from chaosgen.storage import batch_templates, host_fault_queue, host_proposals
from chaosgen.api.routes.host_faults import auto_generate as REAL_AUTO_GENERATE  # conftest turns it off for other tests
from tests.test_host_scenario import two_hosts
from tests.test_host_scenario_generator import REPORT

SYSTEM = "0a3597336475"
H = {"X-Operator-Name": "synthetic-owner"}


@pytest.fixture
def client(monkeypatch):
    from chaosgen.api.routes import host_faults, telemetry
    from chaosgen.config import settings as config
    from chaosgen.config.settings import ChaosGenSettings

    monkeypatch.delenv("CHAOSGEN_GATEWAY_SECRET", raising=False)
    monkeypatch.setattr(config, "load_settings", lambda *a, **k: ChaosGenSettings.model_validate(
        {"connect": {"host_profiles": [two_hosts().model_dump(mode="json")]}}))

    async def analyze(system, minutes, hours, start, inspect, baseline_end):
        return {"report": REPORT, "live_window": {"observation_start": start, "observation_end": start + 600,
                                                  "baseline_start": 0, "baseline_end": baseline_end}}
    monkeypatch.setattr(telemetry, "_analyze_system_live", analyze)
    from chaosgen.api.routes import batch

    app = FastAPI()
    app.include_router(host_faults.router)
    app.include_router(batch.router)
    app.state.mutating_lock = threading.Lock()
    return TestClient(app)


def generate(client):
    return client.post(f"/v1/telemetry/systems/{SYSTEM}/generate-scenarios", headers=H,
                       json={"observation_start": 600, "observation_minutes": 10, "baseline_end": 600}).json()


def test_generate_files_each_scenario_once_in_pending_approvals(client):
    first = generate(client)
    assert len(first["filed"]) == len(first["scenarios"]) == 2
    assert generate(client)["filed"] == []                     # same content again: not filed twice
    items = client.get("/v1/host-proposals").json()["items"]
    assert [p["state"] for p in items] == ["proposed", "proposed"]
    assert items[0]["trigger"] == "manual" and items[0]["window"]["observation_start"] == 600
    assert items[0]["anomalies"] and all(a["id"] in items[0]["scenario"]["explains"] for a in items[0]["anomalies"])
    assert host_fault_queue.load() == []                       # nothing is queued by generating


def test_approve_checks_again_and_queues_exactly_the_checked_scenario(client):
    generate(client)
    proposal = client.get("/v1/host-proposals").json()["items"][0]
    reply = client.post(f"/v1/host-proposals/{proposal['id']}/approve", headers=H)
    assert reply.status_code == 200, reply.text
    [row] = host_fault_queue.load()
    assert row["kind"] == "scenario" and row["state"] == "queued" and row["trusted"]
    assert row["approved_hash"] == proposal["scenario"]["content_id"] and row["queued_by"] == "synthetic-owner"
    assert reply.json()["run_id"] == row["plan"]["run_id"]
    assert row["origin"] == {"kind": "proposal", "proposal_id": proposal["id"], "trigger": "manual",
                             "source": proposal["source"], "model": proposal["model"]}   # the queue says it was generated
    assert proposal["id"] not in [p["id"] for p in client.get("/v1/host-proposals").json()["items"]]
    assert client.post(f"/v1/host-proposals/{proposal['id']}/approve", headers=H).status_code == 404   # once only


def test_approve_refuses_a_proposal_whose_check_no_longer_matches(client):
    generate(client)
    rows = host_proposals.load()
    rows[0]["scenario"]["content_id"] = "0" * 64              # what the profile now checks to differs from what was seen
    host_proposals._write(rows, host_proposals.default_path())
    reply = client.post(f"/v1/host-proposals/{rows[0]['id']}/approve", headers=H)
    assert reply.status_code == 409 and host_fault_queue.load() == []
    assert host_proposals.get(rows[0]["id"])["state"] == "proposed"


def test_reject_and_add_to_catalog_close_the_proposal(client):
    generate(client)
    first, second = client.get("/v1/host-proposals").json()["items"]
    assert client.post(f"/v1/host-proposals/{first['id']}/reject", headers=H).json() == {"rejected": True}
    saved = client.post(f"/v1/host-proposals/{second['id']}/batch", headers=H).json()
    assert saved == {"saved": True, "name": second["scenario"]["name"]}
    assert client.get("/v1/host-proposals").json()["items"] == []
    [batch] = client.get("/v1/batch/templates").json()["templates"]
    assert batch["environment"] == "host" and batch["source_profile"] == SYSTEM
    assert batch["batch"]["stages"] == second["scenario"]["request"]["stages"]
    assert batch["checked_content_id"] == second["scenario"]["content_id"]
    assert client.delete(f"/v1/batch/templates/{batch['name']}", headers=H).json()["deleted"]
    assert batch_templates.load() == [] and host_fault_queue.load() == []


def test_open_proposals_are_capped(monkeypatch):
    monkeypatch.setattr(host_proposals, "MAX_OPEN", 2)
    for n in range(3):
        host_proposals.file(SYSTEM, {"scenarios": [{"content_id": f"{n:064d}", "explains": [], "name": f"s{n}"}]}, {},
                            created_by="o", trigger="auto")
    assert [p["scenario"]["name"] for p in host_proposals.load()] == ["s1", "s2"]


def test_automatic_generation_runs_only_on_a_real_anomaly_and_falls_back_to_rules(client, monkeypatch):
    from chaosgen.api.routes import host_faults

    def broken_model():
        raise RuntimeError("model offline")
    monkeypatch.setattr(host_faults, "_provider_factory", broken_model)
    monkeypatch.setattr(host_faults, "auto_generate", REAL_AUTO_GENERATE)
    quiet = {"report": {"services": [], "user_impact": {"windows": []}}, "live_window": {}}
    assert host_faults.auto_generate(SYSTEM, quiet, "o")["status"] == "skipped"
    assert host_faults.auto_generate("not-a-host", quiet, "o")["status"] == "not_available"

    async def run():
        started = host_faults.auto_generate(SYSTEM, {"report": REPORT, "live_window": {"observation_start": 600}}, "o")
        await asyncio.gather(*host_faults._AUTO_TASKS)
        return started
    assert asyncio.run(run())["status"] == "started"
    items = host_proposals.load()
    assert len(items) == 2 and {p["trigger"] for p in items} == {"auto"} and {p["source"] for p in items} == {"fallback"}
    assert host_fault_queue.load() == []
    last = client.get(f"/v1/telemetry/systems/{SYSTEM}/auto-generation").json()
    assert last["status"] == "generated" and last["filed"] == 2 and last["source"] == "fallback"
    assert client.get("/v1/telemetry/systems/nobody/auto-generation").json() == {"status": "none"}


def test_automatic_generation_that_files_nothing_keeps_why(client, monkeypatch):
    from chaosgen.api.routes import host_faults
    from chaosgen.evaluation import host_scenario_generator

    monkeypatch.setattr(host_faults, "auto_generate", REAL_AUTO_GENERATE)
    monkeypatch.setattr(host_scenario_generator, "generate", lambda *a, **k: {
        "status": "none_valid", "source": "model", "note": None, "scenarios": [],
        "rejected": [{"scenario": {}, "reason": "does not pass Check: s1 dose"}]})

    async def run():
        started = host_faults.auto_generate(SYSTEM, {"report": REPORT, "live_window": {}}, "o")
        await asyncio.gather(*host_faults._AUTO_TASKS)
        return started
    started = asyncio.run(run())
    last = client.get(f"/v1/telemetry/systems/{SYSTEM}/auto-generation").json()
    assert last["started_at"] == started["started_at"] and last["status"] == "none_valid"
    assert last["filed"] == 0 and last["rejected"] == ["does not pass Check: s1 dose"]
    assert host_proposals.load() == []


def test_the_analyze_route_honours_the_auto_generate_switch(monkeypatch):
    from chaosgen.api.routes import host_faults, telemetry
    from chaosgen.config import settings as config
    from chaosgen.config.settings import ChaosGenSettings

    monkeypatch.delenv("CHAOSGEN_GATEWAY_SECRET", raising=False)
    monkeypatch.setattr(config, "load_settings", lambda *a, **k: ChaosGenSettings.model_validate(
        {"connect": {"host_profiles": [two_hosts().model_dump(mode="json")]}}))

    async def analyze(system, minutes, hours, start, inspect, baseline_end):
        return {"report": REPORT, "live_window": {"observation_start": 600}}
    monkeypatch.setattr(telemetry, "_analyze_system_live", analyze)
    called = []
    monkeypatch.setattr(host_faults, "auto_generate", lambda *a: called.append(a) or {"status": "started"})
    app = FastAPI()
    app.include_router(telemetry.router)
    app.state.mutating_lock = threading.Lock()
    app.state.orchestrator = type("Idle", (), {"state": "idle"})()
    client = TestClient(app)
    off = client.post(f"/v1/telemetry/analyze-live-evidence?system={SYSTEM}&auto_generate=false", headers=H).json()
    assert off["auto_generate"]["status"] == "off" and called == []
    on = client.post(f"/v1/telemetry/analyze-live-evidence?system={SYSTEM}", headers=H).json()
    assert on["auto_generate"] == {"status": "started"} and len(called) == 1


def test_a_saved_batch_keeps_its_description_and_filing(client):
    generate(client)
    [proposal, *_] = client.get("/v1/host-proposals").json()["items"]
    request, content_id = proposal["scenario"]["request"], proposal["scenario"]["content_id"]
    body = {"scenario": request, "content_id": content_id, "description": "  kill under load ", "tags": ["kill", "load"],
            "hypothesis": "recovers within 60s"}
    assert client.post(f"/v1/telemetry/systems/{SYSTEM}/batch-template", json=body, headers=H).json()["saved"]
    [saved] = batch_templates.load()
    assert saved["description"] == saved["batch"]["description"] == "kill under load"
    assert saved["tags"] == ["kill", "load"] and saved["hypothesis"] == "recovers within 60s"
    assert saved["environment"] == "host" and saved["architecture"]          # the profile's, when none is chosen
    chosen = client.post(f"/v1/telemetry/systems/{SYSTEM}/batch-template", json={**body, "architecture": "monolith"}, headers=H)
    assert chosen.status_code == 200 and batch_templates.load()[0]["architecture"] == "monolith"
    bad = client.post(f"/v1/telemetry/systems/{SYSTEM}/batch-template", json={**body, "architecture": "mainframe"}, headers=H)
    assert bad.status_code == 422


def test_a_proposal_saved_as_a_template_keeps_its_faults_and_drops_its_units(client):
    from chaosgen.storage import fault_templates

    generate(client)
    [proposal, *_] = client.get("/v1/host-proposals").json()["items"]
    reply = client.post(f"/v1/host-proposals/{proposal['id']}/template", headers=H).json()
    assert reply == {"saved": True, "name": proposal["scenario"]["name"]}
    [saved] = [t for t in fault_templates.load_all() if t["name"] == reply["name"]]
    request = proposal["scenario"]["request"]
    assert saved["environment"] == "host" and saved["gap_seconds"] == request["gap_seconds"]
    assert [[(s["fault"], s["seconds"]) for s in st["steps"]] for st in saved["stages"]] == \
        [[(s["fault"], s["seconds"]) for s in st["steps"]] for st in request["stages"]]
    assert all("unit" not in s and s["slot"] for st in saved["stages"] for s in st["steps"])
    assert host_proposals.get(proposal["id"])["state"] == "templated"
