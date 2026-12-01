"""Bare Metal fault plan (ADR step 1): validation only. Nothing connects to a host."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from chaosgen.api.routes import telemetry
from chaosgen.config.settings import ChaosGenSettings, HostConnectProfile
from chaosgen.evaluation.host_fault_plan import plan_host_fault

PROFILE_ID = "0a3597336475"


def plan12(**unit):
    return HostConnectProfile.model_validate({
        "profile_id": PROFILE_ID, "name": "plan12", "hostname": "10.50.1.230", "user": "aio-chaos", "port": 22,
        "jump_hosts": ["ops@10.50.1.1"],
        "telemetry": {"max_fault_seconds": 120, "units": [
            {"name": "backend-jvm", "resources": "jvm_actuator", "job": "app", "instance": "10.50.1.231:9966",
             "ssh_host": "10.50.1.231", "service": "petclinic.service", "role": "target",
             "allowed_faults": ["cpu", "memory", "kill", "stop"], **unit},
            {"name": "observer", "resources": "node_exporter", "job": "nodes", "instance": "10.50.1.232:9100",
             "ssh_host": "10.50.1.232", "service": "prometheus.service"},
        ]}})


def failed(result):
    return {c["check"] for c in result["checks"] if c["status"] == "fail"}


def test_allowed_fault_plans_the_exact_wrapper_call_and_executes_nothing():
    result = plan_host_fault(plan12(), "backend-jvm", "cpu", 20, 120)
    assert result["valid"] and failed(result) == set()
    plan = result["plan"]
    assert plan["executes"] is False
    assert plan["ssh"] == {"host": "10.50.1.231", "user": "aio-chaos", "port": 22, "jump_hosts": ["ops@10.50.1.1"]}
    assert plan["wrapper_argv"] == ["sudo", "-n", "/usr/local/sbin/aio-fault", "arm", "cpu", "petclinic.service",
                                    "20", "120", plan["run_id"]]
    assert plan["revert_argv"][-2:] == ["revert", plan["run_id"]]


def test_protected_units_and_unlisted_faults_are_refused():
    observer = plan_host_fault(plan12(), "observer", "kill", 0, 60)
    assert not observer["valid"] and {"role", "fault"} <= failed(observer) and observer["plan"] is None
    assert failed(plan_host_fault(plan12(), "backend-jvm", "latency", 100, 60)) == {"fault"}
    assert failed(plan_host_fault(plan12(), "missing", "cpu", 10, 60)) == {"unit"}


@pytest.mark.parametrize("fault,dose,seconds,bad", [
    ("cpu", 0, 60, "dose"), ("cpu", 101, 60, "dose"), ("memory", 8, 60, "dose"),
    ("kill", 5, 60, "dose"), ("stop", 0, 121, "duration"), ("cpu", 10, 5, "duration"),
])
def test_dose_and_duration_bounds(fault, dose, seconds, bad):
    assert failed(plan_host_fault(plan12(), "backend-jvm", fault, dose, seconds)) == {bad}


@pytest.mark.parametrize("unit,bad", [
    ({"service": "petclinic; rm -rf /"}, "service"), ({"service": ""}, "service"),
    ({"ssh_host": "10.50.1.231 -oProxyCommand=x"}, "ssh_host"),
])
def test_values_that_reach_a_shell_are_closed(unit, bad):
    assert failed(plan_host_fault(plan12(**unit), "backend-jvm", "kill", 0, 60)) == {bad}


def test_a_unit_is_protected_with_no_faults_until_set():
    unit = HostConnectProfile.model_validate({"telemetry": {"units": [{"name": "x"}]}}).telemetry.units[0]
    assert (unit.role, unit.allowed_faults) == ("protected", [])


def test_route_plans_bare_metal_profiles_only(monkeypatch):
    from chaosgen.config import settings as config

    monkeypatch.delenv("CHAOSGEN_GATEWAY_SECRET", raising=False)
    document = ChaosGenSettings.model_validate({"connect": {"host_profiles": [plan12().model_dump(mode="json")]}})
    monkeypatch.setattr(config, "load_settings", lambda: document)
    app = FastAPI()
    app.include_router(telemetry.router)
    with TestClient(app) as client:
        ok = client.post(f"/v1/telemetry/systems/{PROFILE_ID}/fault-plan",
                         json={"unit": "backend-jvm", "fault": "kill", "seconds": 60})
        assert ok.status_code == 200 and ok.json()["valid"] is True
        assert client.post("/v1/telemetry/systems/e4160290662c/fault-plan",
                           json={"unit": "application", "fault": "cpu", "dose": 10, "seconds": 60}).status_code == 404


@pytest.mark.parametrize("fault,dose,ok", [
    ("loss", 5, True), ("loss", 0, False), ("loss", 101, False),
    ("partition", 1, True), ("partition", 2, True), ("partition", 3, False),
    ("db_block", 0, True), ("db_pause", 0, True), ("db_stop", 0, True), ("db_pause", 5, False),
])
def test_new_faults_plan_with_their_dose_rules(fault, dose, ok):
    profile = plan12(allowed_faults=[fault], service="postgresql@16-plan12.service" if fault.startswith("db_") else "nginx.service")
    result = plan_host_fault(profile, "backend-jvm", fault, dose, 30)
    assert result["valid"] is ok, failed(result)
    if ok:
        assert result["plan"]["wrapper_argv"][4:7] == [fault, profile.telemetry.units[0].service, str(dose)]
