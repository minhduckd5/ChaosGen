"""Catalog templates: a fault configuration without its targets. Built-ins are seeded once and deletable, saved
templates replace by name, promoted ones are listed and deleted through the same routes, and saving strips targets
into shared slots."""
import threading

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from chaosgen.advisor import promoted_store
from chaosgen.advisor.scenario_catalog import _CATALOG_ENTRIES
from chaosgen.storage import fault_templates

H = {"X-Operator-Name": "synthetic-owner"}


@pytest.fixture
def client(monkeypatch):
    from chaosgen.api.routes import templates

    monkeypatch.delenv("CHAOSGEN_GATEWAY_SECRET", raising=False)
    app = FastAPI()
    app.include_router(templates.router)
    app.state.mutating_lock = threading.Lock()
    return TestClient(app)


def kube_batch(name="checkout-chain"):
    def step(target, fault):
        return {"target": {"type": "service", "name": target, "namespace": "shop"}, "faults": [fault]}
    cpu = {"fault_type": "resource_exhaustion", "duration": "30s", "cpu_percent": 50}
    kill = {"fault_type": "process_kill", "duration": "30s"}
    return {"name": name, "gap_seconds": 20, "stages": [{"steps": [step("cart", cpu), step("redis", cpu)]},
                                                         {"steps": [step("cart", kill)]}]}


def test_the_first_read_seeds_the_built_ins_once_and_a_delete_sticks(client):
    names = [t["name"] for t in client.get("/v1/templates").json()["templates"]]
    assert names == [e.name for e in _CATALOG_ENTRIES]
    first = names[0]
    assert client.delete(f"/v1/templates/{first}", headers=H).json() == {"deleted": True, "name": first}
    assert first not in [t["name"] for t in client.get("/v1/templates").json()["templates"]]   # not seeded again
    assert client.post("/v1/templates/restore-builtins", headers=H).json() == {"restored": [first]}
    assert client.post("/v1/templates/restore-builtins", headers=H).json() == {"restored": []}
    assert client.delete("/v1/templates/no-such-template", headers=H).status_code == 404


def test_a_built_in_keeps_its_fault_configuration_and_no_target():
    [latency] = [r for r in fault_templates.builtin_records() if r["name"] == "Upstream dependency timeout cascade"]
    [[step]] = [stage["steps"] for stage in latency["stages"]]
    assert step["slot"] == "A" and "target" not in step
    assert {"fault_type": "network_latency", "latency": "2000ms", "jitter": "200ms"}.items() <= step["faults"][0].items()
    assert latency["source"] == "builtin" and latency["environment"] == "kubernetes" and latency["hypothesis"]
    unavailable = [r for r in fault_templates.builtin_records() if r["unavailable_reason"]]
    assert unavailable and all(r["unavailable_reason"] for r in unavailable)


def test_saving_a_kubernetes_batch_strips_targets_into_shared_slots(client):
    body = {"batch": kube_batch(), "description": "cpu then kill", "architecture": "microservices", "tags": ["cpu"],
            "hypothesis": "cart recovers"}
    assert client.post("/v1/templates", json=body, headers=H).json() == {"saved": True, "name": "checkout-chain"}
    [saved] = [t for t in client.get("/v1/templates").json()["templates"] if t["name"] == "checkout-chain"]
    assert [[s["slot"] for s in stage["steps"]] for stage in saved["stages"]] == [["A", "B"], ["A"]]
    assert "cart" not in str(saved["stages"]) and saved["stages"][0]["steps"][0]["faults"][0]["cpu_percent"] == 50
    expected = {"source": "saved", "environment": "kubernetes", "gap_seconds": 20, "architecture": "microservices",
                "tags": ["cpu"], "hypothesis": "cart recovers", "description": "cpu then kill", "saved_by": "synthetic-owner"}
    assert {k: saved[k] for k in expected} == expected
    client.post("/v1/templates", json={**body, "hypothesis": "replaced"}, headers=H)
    assert [t["hypothesis"] for t in client.get("/v1/templates").json()["templates"] if t["name"] == "checkout-chain"] == ["replaced"]


def test_a_template_with_a_bad_fault_or_no_stage_is_refused(client):
    bad = kube_batch()
    bad["stages"][0]["steps"][0]["faults"] = [{"fault_type": "no_such_fault", "duration": "30s"}]
    assert client.post("/v1/templates", json={"batch": bad}, headers=H).status_code == 422
    assert client.post("/v1/templates", json={"batch": {"name": "empty", "stages": []}}, headers=H).status_code == 422
    assert client.post("/v1/templates", json={"batch": kube_batch("")}, headers=H).status_code == 422


def test_host_scenarios_become_templates_with_unit_slots_and_checked_doses():
    request = {"name": "db-chain", "gap_seconds": 60, "stages": [
        {"steps": [{"unit": "backend-host", "fault": "db_block", "dose": 0, "seconds": 20},
                   {"unit": "frontend-host", "fault": "latency", "dose": 300, "seconds": 20}]},
        {"steps": [{"unit": "backend-host", "fault": "db_stop", "dose": 7, "seconds": 15}]}]}
    stages = fault_templates.from_host_scenario(request)
    assert stages == [{"steps": [{"slot": "A", "fault": "db_block", "dose": 0, "seconds": 20},
                                 {"slot": "B", "fault": "latency", "dose": 300, "seconds": 20}]},
                      {"steps": [{"slot": "A", "fault": "db_stop", "dose": 0, "seconds": 15}]}]
    request["stages"][0]["steps"][1]["dose"] = 99999
    with pytest.raises(fault_templates.TemplateError):
        fault_templates.from_host_scenario(request)


def test_promoted_templates_are_listed_and_deleted_through_the_same_routes(client, monkeypatch):
    entry = _CATALOG_ENTRIES[0]
    record = promoted_store.PromotedCatalogRecord(
        name="promoted-latency", description="from a run", architecture=entry.architecture, fault_type=entry.fault_type,
        experiment_spec=promoted_store.experiment_to_dict(entry.build()), promoted_at="2026-12-01T00:00:00Z",
        approved_by="synthetic-owner")
    promoted_store.get_default_store().append(record)
    [listed] = [t for t in client.get("/v1/templates").json()["templates"] if t["name"] == "promoted-latency"]
    assert listed["source"] == "promoted" and listed["saved_by"] == "synthetic-owner" and listed["stages"]
    taken = client.post("/v1/templates", json={"batch": kube_batch("promoted-latency")}, headers=H)
    assert taken.status_code == 422
    assert client.delete("/v1/templates/promoted-latency", headers=H).json()["deleted"]
    assert promoted_store.get_default_store().load_records_safe() == []


def test_cli_from_catalog_follows_the_catalog_file(tmp_path, monkeypatch):
    from click.testing import CliRunner

    from chaosgen.cli import main

    monkeypatch.chdir(tmp_path)
    micro = [e.name for e in _CATALOG_ENTRIES if e.architecture.value == "microservices" and not e.unavailable_reason]
    keep, gone = micro[0], micro[1:]
    for name in gone:
        fault_templates.delete(name)
    fault_templates.save("no-target", fault_templates.from_kubernetes_batch(kube_batch("no-target")),
                         environment="kubernetes", saved_by="synthetic-owner")
    result = CliRunner().invoke(main, ["generate", "--from-catalog", "--arch", "microservices", "--top-n", "20"])
    assert result.exit_code == 0, result.output
    built = {e.name: e.build().name for e in _CATALOG_ENTRIES if not e.unavailable_reason}
    assert built[keep] in result.output and not any(built[name] in result.output for name in gone)
    assert "1 saved template(s) skipped" in result.output
