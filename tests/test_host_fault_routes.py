"""Bare Metal fault queue routes (ADR step 3b): the two gates, tamper checks, one-at-a-time and Halt. No host."""
import json
import threading
from threading import Lock
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from chaosgen.api.routes import host_faults
from chaosgen.config.settings import ChaosGenSettings
from chaosgen.storage import host_fault_queue as q
from tests.test_host_fault_plan import PROFILE_ID, plan12

HEADERS = {"X-Operator-Name": "synthetic-owner"}
REQUEST = {"unit": "backend-jvm", "fault": "cpu", "dose": 20, "seconds": 60}


@pytest.fixture
def settings(monkeypatch):
    from chaosgen.config import settings as config

    holder = {"doc": ChaosGenSettings.model_validate({"connect": {"host_profiles": [plan12().model_dump(mode="json")]}})}
    monkeypatch.setattr(config, "load_settings", lambda: holder["doc"])
    return holder


@pytest.fixture
def client(settings, monkeypatch):
    monkeypatch.delenv("CHAOSGEN_GATEWAY_SECRET", raising=False)
    started = []
    monkeypatch.setattr(host_faults, "_run", lambda *args: started.append(args))
    monkeypatch.setattr(host_faults, "_ACTIVE", {})
    app = FastAPI()
    app.include_router(host_faults.router)
    app.state.orchestrator = SimpleNamespace(set_audit_context=lambda **k: None)
    app.state.mutating_lock = Lock()
    with TestClient(app) as c:
        c.started = started
        yield c


def queue(client, **change):
    return client.post(f"/v1/telemetry/systems/{PROFILE_ID}/fault-queue", json={**REQUEST, **change}, headers=HEADERS)


def test_queue_then_arm_runs_once_and_is_audited(client):
    from chaosgen.storage.audit import AuditStore

    row = queue(client).json()
    run_id = row["plan"]["run_id"]
    assert row["state"] == "queued" and row["queued_by"] == "synthetic-owner"
    assert client.post(f"/v1/host-faults/{run_id}/arm", headers=HEADERS).status_code == 202
    assert len(client.started) == 1 and q.load()[0]["state"] == "running"
    assert client.post(f"/v1/host-faults/{run_id}/arm", headers=HEADERS).status_code == 409
    events = [e.event_type for e in AuditStore().iter_events() if e.run_id == run_id]
    assert events == ["script_approved", "approved"]


def test_an_invalid_plan_is_never_queued(client):
    response = queue(client, unit="observer", fault="kill", dose=0)
    assert response.status_code == 422 and q.load() == []


def test_a_queue_edited_by_hand_loses_its_approval(client):
    run_id = queue(client).json()["plan"]["run_id"]
    body = json.loads(q.default_path().read_text())
    body["items"][0]["plan"]["dose"] = 100
    body["items"][0]["plan"]["wrapper_argv"][6] = "100"
    q.default_path().write_text(json.dumps(body))
    assert client.post(f"/v1/host-faults/{run_id}/arm", headers=HEADERS).status_code == 409
    assert client.started == []


def test_a_profile_edit_after_queueing_blocks_arm(client, settings):
    run_id = queue(client).json()["plan"]["run_id"]
    settings["doc"] = ChaosGenSettings.model_validate(
        {"connect": {"host_profiles": [plan12(ssh_host="10.50.1.230").model_dump(mode="json")]}})
    response = client.post(f"/v1/host-faults/{run_id}/arm", headers=HEADERS)
    assert response.status_code == 409 and "changed" in response.json()["detail"]


def test_one_fault_at_a_time_and_halt_needs_a_running_fault(client):
    first = queue(client).json()["plan"]["run_id"]
    second = queue(client).json()["plan"]["run_id"]
    assert client.post(f"/v1/host-faults/{second}/halt", headers=HEADERS).status_code == 409
    assert client.post(f"/v1/host-faults/{first}/arm", headers=HEADERS).status_code == 202
    assert client.post(f"/v1/host-faults/{second}/arm", headers=HEADERS).status_code == 409
    assert client.delete(f"/v1/host-faults/{first}", headers=HEADERS).status_code == 409
    assert client.post(f"/v1/host-faults/{first}/halt", headers=HEADERS).json()["halt"] == "requested"
    assert host_faults._ACTIVE[first].is_set()
    assert client.delete(f"/v1/host-faults/{second}", headers=HEADERS).json() == {"deleted": second}


def test_background_run_saves_the_receipt_and_frees_the_slot(settings, monkeypatch, tmp_path):
    from chaosgen.api.routes import telemetry
    from chaosgen.config import paths
    from chaosgen.lab import host_fault_executor as hx

    monkeypatch.setattr(paths, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(telemetry, "_saved_system",
                        lambda system: (SimpleNamespace(access_logs=[], log_source=None), "digest"))
    monkeypatch.setattr(telemetry, "_tunnel_config", lambda system: None)
    monkeypatch.setattr("chaosgen.ingestion.host_evidence.connect", lambda profile: object())
    seen = {}

    def fake_execute(plan, **kw):
        seen.update(kw)
        return {"run_id": plan["run_id"], "outcome": "success", "abort_reason": None}
    monkeypatch.setattr(hx, "execute", fake_execute)
    saved = settings["doc"].connect.host_profiles[0]
    from chaosgen.evaluation.host_fault_plan import plan_host_fault
    plan = plan_host_fault(saved, **REQUEST)["plan"]
    q.save([{"plan": plan, "profile_id": PROFILE_ID, "request": REQUEST, "approved_hash": q.plan_hash(plan),
             "queued_by": "synthetic-owner", "state": "running"}])
    halt = threading.Event()
    monkeypatch.setattr(host_faults, "_ACTIVE", {plan["run_id"]: halt})
    host_faults._run(q.load()[0], saved, "synthetic-owner", halt)
    row = q.load()[0]
    assert row["state"] == "done" and row["outcome"] == "success"
    assert json.loads(open(row["receipt"]).read())["outcome"] == "success"
    assert seen["approved_by"] == "synthetic-owner" and seen["abort_error_percent"] == 5.0
    assert seen["transport"].host == "10.50.1.231" and host_faults._ACTIVE == {}
    assert seen["log_recovery"] is None  # no access log on the profile, so no log-based recovery measure


def test_the_app_serves_the_fault_routes():
    from chaosgen.api.app import create_app

    paths = create_app().openapi()["paths"]
    assert {"/v1/host-faults", "/v1/host-faults/{run_id}/arm", "/v1/host-faults/{run_id}/halt",
            "/v1/telemetry/systems/{system}/fault-queue"} <= set(paths)
