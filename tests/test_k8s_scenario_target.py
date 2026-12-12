"""The Boutique lab as a scenario-generator target: generated scenarios become Chaos Mesh batches checked by the Run
builder's batch Check, and Approve sends that exact batch to the queue. Synthetic data only; nothing is injected."""
import threading

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from chaosgen.api.routes.host_faults import auto_generate as REAL_AUTO_GENERATE  # conftest turns it off for other tests
from chaosgen.evaluation import k8s_scenario_target as k8s
from chaosgen.evaluation.host_scenario_generator import generate
from chaosgen.storage import host_proposals

H = {"X-Operator-Name": "synthetic-owner"}
SERVICES = ["frontend", "productcatalogservice", "loadgenerator"]
REPORT = {"user_impact": {"windows": []}, "network_paths": [], "services": [
    {"service": "productcatalogservice", "triage": {"experiment_eligible": True, "corroborating_impact": [],
                                                    "deviations": [{"signal": "cpu_usage_total", "outside_minutes": 9}]}},
    {"service": "loadgenerator", "triage": {"experiment_eligible": True, "corroborating_impact": [],
                                            "deviations": [{"signal": "cpu_usage_total", "outside_minutes": 9}]}},
]}


def passing(batch):
    return {"valid": True, "content_id": "c" * 64, "checks": [], "plan": [], "estimated_seconds": 60}


def request(*stages, name="Repro CPU!"):
    return {"name": name, "gap_seconds": 30, "stages": [{"steps": list(s)} for s in stages]}


def test_to_batch_builds_steps_as_the_run_builder_does():
    batch = k8s.to_batch(request(
        [{"unit": "productcatalogservice", "fault": "cpu", "dose": 10, "seconds": 60},
         {"unit": "frontend", "fault": "latency", "dose": 100, "seconds": 60}],
        [{"unit": "frontend", "fault": "kill", "dose": 0, "seconds": 30}]), "default", "connect-kubernetes:p1")
    assert batch["name"] == "repro-cpu" and batch["gap_seconds"] == 30
    first, second = batch["stages"]
    assert [s["name"] for s in first["steps"]] == ["repro-cpu-s1a", "repro-cpu-s1b"]
    assert second["steps"][0]["name"] == "repro-cpu-s2"
    assert first["steps"][0]["target"] == {"type": "service", "name": "productcatalogservice", "namespace": "default"}
    assert first["steps"][0]["faults"] == [{"fault_type": "resource_exhaustion", "duration": "60s", "cpu_percent": 10}]
    assert first["steps"][1]["faults"][0] == {"fault_type": "network_latency", "duration": "60s", "latency": "100ms",
                                              "jitter": "0ms"}
    assert second["steps"][0]["faults"] == [{"fault_type": "process_kill", "duration": "30s"}]
    assert all(s["rollback"] and s["pinned_infra_id"] == "connect-kubernetes:p1"
               for stage in batch["stages"] for s in stage["steps"])


def test_check_refuses_unknown_faults_and_crowded_stages_without_calling_batch_check():
    calls = []
    target = k8s.target("boutique-lab", "default", SERVICES, lambda b: calls.append(b) or passing(b))
    bad = target.check(request([{"unit": "frontend", "fault": "db_stop", "dose": 0, "seconds": 30}]), 3)
    crowded = target.check(request([{"unit": u, "fault": "kill", "dose": 0, "seconds": 30} for u in SERVICES]), 2)
    assert not bad["valid"] and not crowded["valid"] and calls == []
    good = target.check(request([{"unit": "frontend", "fault": "kill", "dose": 0, "seconds": 30}]), 3)
    assert good["valid"] and good["batch"] == calls[0]


def test_the_load_generator_is_protected():
    target = k8s.target("boutique-lab", "default", SERVICES, passing)
    roles = {u.name: (u.role, u.allowed_faults) for u in target.telemetry.units}
    assert roles["loadgenerator"] == ("protected", ())
    assert roles["frontend"] == ("target", k8s.FAULTS)


def test_generator_plans_a_kubernetes_scenario_and_keeps_the_checked_batch():
    target = k8s.target("boutique-lab", "default", SERVICES, passing)
    out = generate(REPORT, target, max_parallel=3)
    assert out["kind"] == "kubernetes" and out["status"] == "generated"
    [scenario] = out["scenarios"]
    steps = [st for stage in scenario["batch"]["stages"] for st in stage["steps"]]
    assert [(s["target"]["name"], s["faults"][0]["fault_type"]) for s in steps] == \
        [("productcatalogservice", "resource_exhaustion")]
    assert scenario["content_id"] == "c" * 64


class Orch:
    state = "idle"


@pytest.fixture
def client(monkeypatch):
    from chaosgen.api.routes import host_faults

    monkeypatch.delenv("CHAOSGEN_GATEWAY_SECRET", raising=False)
    monkeypatch.setattr(host_faults, "_is_boutique", lambda system: system == "boutique-lab")
    monkeypatch.setattr(host_faults, "_kubernetes_target",
                        lambda system, orch: k8s.target(system, "default", SERVICES, passing))
    app = FastAPI()
    app.include_router(host_faults.router)
    app.state.mutating_lock = threading.Lock()
    app.state.orchestrator = Orch()
    return TestClient(app)


def file_one():
    target = k8s.target("boutique-lab", "default", SERVICES, passing)
    return host_proposals.file("boutique-lab", generate(REPORT, target, max_parallel=3), {}, created_by="o",
                               trigger="manual")[0]


def test_approve_sends_the_checked_batch_to_the_queue(client, monkeypatch):
    from chaosgen.api.routes import batch

    proposal = file_one()
    assert proposal["kind"] == "kubernetes"
    sent = []
    monkeypatch.setattr(batch, "queue", lambda body, orch, lock, operator: sent.append((body, operator)) or
                        {"queued": True, "injected": False, "queue_id": "q1", "names": []})
    reply = client.post(f"/v1/host-proposals/{proposal['id']}/approve", headers=H)
    assert reply.status_code == 200 and reply.json() == {"approved": True, "queue_id": "q1"}
    [(body, operator)] = sent
    assert body.batch == proposal["scenario"]["batch"] and body.expected_content_id == "c" * 64
    assert operator == "synthetic-owner" and host_proposals.get(proposal["id"])["state"] == "approved"


def test_kubernetes_proposals_are_not_saved_as_bare_metal_batches(client):
    proposal = file_one()
    for route in ("batch", "template"):
        assert client.post(f"/v1/host-proposals/{proposal['id']}/{route}", headers=H).status_code == 409
    assert host_proposals.get(proposal["id"])["state"] == "proposed"


def test_generate_route_uses_the_boutique_collector(client, monkeypatch):
    from chaosgen.api.routes import telemetry

    async def boutique(minutes, hours, start, inspect, baseline_end):
        return {"report": REPORT, "live_window": {"observation_start": start}}
    monkeypatch.setattr(telemetry, "_analyze_boutique_live", boutique)
    reply = client.post("/v1/telemetry/systems/boutique-lab/generate-scenarios", headers=H,
                        json={"observation_start": 600, "observation_minutes": 10})
    assert reply.status_code == 200, reply.text
    assert reply.json()["kind"] == "kubernetes" and len(reply.json()["filed"]) == 1
    assert host_proposals.load()[0]["profile_id"] == "boutique-lab"


def test_automatic_generation_after_a_boutique_analyze_files_kubernetes_proposals(client, monkeypatch):
    import asyncio

    from chaosgen.api.routes import host_faults

    def broken_model():
        raise RuntimeError("model offline")
    monkeypatch.setattr(host_faults, "_provider_factory", broken_model)
    assert REAL_AUTO_GENERATE("boutique-lab", {"report": REPORT}, "o")["status"] == "not_available"   # no orchestrator

    async def run():
        started = REAL_AUTO_GENERATE("boutique-lab", {"report": REPORT, "live_window": {}}, "o", Orch())
        await asyncio.gather(*host_faults._AUTO_TASKS)
        return started
    assert asyncio.run(run())["status"] == "started"
    [proposal] = host_proposals.load()
    assert proposal["kind"] == "kubernetes" and proposal["trigger"] == "auto" and proposal["scenario"]["batch"]


SCHOOL_REPORT = {"user_impact": {"windows": []}, "network_paths": [], "services": [
    {"service": "application", "triage": {"experiment_eligible": True, "corroborating_impact": [],
                                          "deviations": [{"signal": "jvm_cpu", "outside_minutes": 9}]}}]}


def school_profile(*, container=False):
    from chaosgen.config.settings import KubernetesConnectProfile

    units = [{"name": "application", "resources": "jvm_actuator", "namespace": "lab-monolith"}]
    if container:
        units.append({"name": "app-container", "resources": "container", "namespace": "lab-monolith",
                      "workload": "application"})
    return KubernetesConnectProfile(profile_id="school1", name="school monolith", default_namespace="lab-monolith",
                                    telemetry={"enabled": True, "units": units})


def test_a_profile_without_container_metrics_offers_only_what_its_scrape_can_measure():
    assert k8s.profile_faults(school_profile()) == ("kill", "cpu", "latency")
    assert "memory" in k8s.profile_faults(school_profile(container=True))


def test_check_refuses_a_fault_the_unit_does_not_allow_without_calling_batch_check():
    calls = []
    target = k8s.target("school1", "lab-monolith", ["application"], lambda b: calls.append(b) or passing(b),
                        faults=k8s.SCRAPE_ONLY_FAULTS)
    refused = target.check(request([{"unit": "application", "fault": "memory", "dose": 512, "seconds": 60}]), 3)
    assert not refused["valid"] and "does not allow memory" in refused["checks"][0]["detail"] and calls == []
    assert target.check(request([{"unit": "application", "fault": "cpu", "dose": 20, "seconds": 30}]), 3)["valid"]


def test_a_school_profile_becomes_a_target_on_its_own_namespace_and_pin(monkeypatch):
    from chaosgen.api.routes import host_faults

    monkeypatch.setattr(host_faults, "_batch_check", lambda orch: passing)
    target = host_faults._profile_target(school_profile(), Orch())
    assert target.namespace == "lab-monolith" and target.infra_id == "connect-kubernetes:school1"
    assert [(u.name, u.role, u.allowed_faults) for u in target.telemetry.units] == [
        ("application", "target", ("kill", "cpu", "latency"))]
    generated = generate(SCHOOL_REPORT, target, max_parallel=3)
    assert generated["kind"] == "kubernetes" and generated["scenarios"]
    step = generated["scenarios"][0]["batch"]["stages"][0]["steps"][0]
    assert step["target"] == {"type": "service", "name": "application", "namespace": "lab-monolith"}
    assert step["pinned_infra_id"] == "connect-kubernetes:school1"


def test_generate_route_plans_a_school_profile_from_its_own_analyze(client, monkeypatch):
    from chaosgen.api.routes import host_faults, telemetry

    monkeypatch.setattr(host_faults, "_kubernetes_profile", lambda system: school_profile() if system == "school1" else None)
    monkeypatch.setattr(host_faults, "_batch_check", lambda orch: passing)

    async def analyze(system, minutes, hours, start, inspect, baseline_end):
        assert system == "school1"
        return {"report": SCHOOL_REPORT, "live_window": {"observation_start": start}}
    monkeypatch.setattr(telemetry, "_analyze_system_live", analyze)
    reply = client.post("/v1/telemetry/systems/school1/generate-scenarios", headers=H,
                        json={"observation_start": 600, "observation_minutes": 10})
    assert reply.status_code == 200, reply.text
    assert reply.json()["kind"] == "kubernetes" and len(reply.json()["filed"]) == 1
    [proposal] = host_proposals.load()
    assert proposal["profile_id"] == "school1" and proposal["kind"] == "kubernetes"


def test_generated_batches_are_checked_by_the_run_builders_check_on_their_pin(monkeypatch):
    """The route Check binds the run target to the steps' pin, so a non-active school profile is checked there."""
    from chaosgen.api.routes import batch, host_faults

    seen = []
    monkeypatch.setattr(batch, "check", lambda payload, orch: seen.append((payload, orch)) or passing(payload))
    orch = Orch()
    target = host_faults._profile_target(school_profile(), orch)
    assert target.check(request([{"unit": "application", "fault": "cpu", "dose": 20, "seconds": 30}]), 3)["valid"]
    [(payload, used)] = seen
    assert used is orch and payload["stages"][0]["steps"][0]["pinned_infra_id"] == "connect-kubernetes:school1"


def test_a_container_unit_runs_its_fault_on_its_workload_service(monkeypatch):
    from chaosgen.api.routes import host_faults

    monkeypatch.setattr(host_faults, "_batch_check", lambda orch: passing)
    target = host_faults._profile_target(school_profile(container=True), Orch())
    assert {u.name: (u.service, "memory" in u.allowed_faults) for u in target.telemetry.units} == {
        "application": ("application", True), "app-container": ("application", True)}
    report = {"user_impact": {"windows": []}, "network_paths": [], "services": [
        {"service": "app-container", "triage": {"experiment_eligible": True, "corroborating_impact": [],
                                                "deviations": [{"signal": "container_memory", "outside_minutes": 9}]}}]}
    generated = generate(report, target, max_parallel=3)
    step = generated["scenarios"][0]["batch"]["stages"][0]["steps"][0]
    assert step["target"]["name"] == "application" and "memory_bytes" in step["faults"][0]
