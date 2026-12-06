"""VM power fault (B3): planning, the Proxmox transport and the watchdog with a fake API. No Proxmox is contacted."""
import json

import pytest

from chaosgen.config.settings import HostConnectProfile
from chaosgen.evaluation.host_fault_plan import plan_host_fault
from chaosgen.evaluation.host_scenario import check_scenario
from chaosgen.lab import vm_power
from chaosgen.lab.host_fault_executor import TransportError

PROXMOX = {"api_url": "https://pve.example:8006", "node": "pve", "token_id": "aio@pve!power",
           "vmids": {"10.50.1.230": 230, "10.50.1.231": 231}}


def plan12(proxmox=PROXMOX, db_role="target"):
    return HostConnectProfile.model_validate({
        "profile_id": "0a3597336475", "name": "plan12", "hostname": "10.50.1.230", "user": "aio-chaos",
        "telemetry": {"max_fault_seconds": 300, "proxmox": proxmox, "units": [
            {"name": "frontend-host", "ssh_host": "10.50.1.230", "service": "nginx.service", "role": "target",
             "allowed_faults": ["vm_stop", "latency"]},
            {"name": "backend-jvm", "ssh_host": "10.50.1.231", "service": "petclinic.service", "role": "target",
             "allowed_faults": ["vm_stop", "kill"]},
            {"name": "backend-host", "ssh_host": "10.50.1.231", "service": "postgresql@16-plan12.service",
             "role": db_role, "allowed_faults": ["db_stop"] if db_role == "target" else []},
        ]}})


def failed(result):
    return {c["check"] for c in result["checks"] if c["status"] == "fail"}


def test_vm_stop_plans_the_whole_host_and_never_carries_the_secret():
    result = plan_host_fault(plan12(), "backend-jvm", "vm_stop", 0, 90)
    assert result["valid"], result["checks"]
    plan = result["plan"]
    assert plan["executor"] == "local" and "shares_host" not in plan
    assert plan["affects"] == ["backend-host", "backend-jvm"]
    assert plan["power"] == {"api_url": "https://pve.example:8006", "node": "pve", "token_id": "aio@pve!power",
                             "verify_tls": True, "vmid": 231}
    assert plan["wrapper_argv"][:4] == ["chaosgen", "local", "power", "arm"] and "secret" not in json.dumps(plan)


@pytest.mark.parametrize("change,check", [
    ({"api_url": "http://pve.example:8006"}, "proxmox"),
    ({"token_id": "root"}, "proxmox"),
    ({"vmids": {"10.50.1.230": 230}}, "vm"),
])
def test_vm_stop_refuses_an_incomplete_proxmox_setup(change, check):
    assert check in failed(plan_host_fault(plan12({**PROXMOX, **change}), "backend-jvm", "vm_stop", 0, 90))


def test_vm_stop_refuses_a_host_that_also_runs_a_protected_unit():
    assert "whole host" in failed(plan_host_fault(plan12(db_role="protected"), "backend-jvm", "vm_stop", 0, 90))


def test_two_hosts_on_one_vm_id_is_rejected():
    with pytest.raises(ValueError):
        plan12({**PROXMOX, "vmids": {"10.50.1.230": 231, "10.50.1.231": 231}})


def test_vm_stop_counts_as_a_whole_host_fault_in_a_scenario_stage():
    step = lambda unit, fault: {"unit": unit, "fault": fault, "dose": 0, "seconds": 60}  # noqa: E731
    same = check_scenario(plan12(), {"name": "x", "gap_seconds": 30,
                                     "stages": [{"steps": [step("backend-jvm", "vm_stop"), step("backend-host", "db_stop")]}]})
    assert "one fault per host" in {c["check"] for c in same["checks"] if c["status"] == "fail"}


class FakeApi:
    def __init__(self, status="running", fail=()):
        self.state, self.calls, self.fail = status, [], set(fail)

    def status(self, vmid):
        self.calls.append(("status", vmid))
        if "status" in self.fail:
            raise TransportError("Proxmox API GET: URLError")
        return self.state

    def stop(self, vmid):
        self.calls.append(("stop", vmid))
        self.state = "stopped"

    def start(self, vmid):
        self.calls.append(("start", vmid))
        if "start" in self.fail:
            raise TransportError("Proxmox API POST: HTTP 500")
        self.state = "running"


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


W = ["chaosgen", "local", "power"]


def test_arm_starts_the_watchdog_before_the_stop_and_revert_waits_for_running():
    api, clock, order = FakeApi(), Clock(), []
    t = vm_power.VmPowerTransport(api, 231, watchdog=lambda deadline, run_id: order.append(("watchdog", deadline)) or 99,
                                  clock=clock, sleep=clock.sleep)
    api_stop = api.stop
    api.stop = lambda vmid: order.append(("stop", vmid)) or api_stop(vmid)
    assert t.call([*W, "identity", "petclinic.service"]) == {"vmid": 231, "status": "running"}
    armed = t.call([*W, "arm", "vm_stop", "petclinic.service", "0", "90", "r1"])
    assert armed["armed"] is True and armed["watchdog_pid"] == 99
    assert order == [("watchdog", clock.now + 90 + vm_power.WATCHDOG_GRACE_SECONDS), ("stop", 231)]
    assert t.call([*W, "identity", "petclinic.service"])["status"] == "stopped"
    answer = t.call([*W, "revert", "r1"])
    assert "reverted" in answer and api.state == "running" and ("start", 231) in api.calls


def test_no_watchdog_means_nothing_is_stopped():
    def broken(deadline, run_id):
        raise OSError("no python")

    api = FakeApi()
    armed = vm_power.VmPowerTransport(api, 231, watchdog=broken).call([*W, "arm", "vm_stop", "s", "0", "90", "r"])
    assert "refused" in armed and ("stop", 231) not in api.calls


def test_a_stopped_vm_is_never_armed_and_a_vm_that_will_not_start_is_not_reverted():
    assert "refused" in vm_power.VmPowerTransport(FakeApi("stopped"), 231).call([*W, "arm", "vm_stop", "s", "0", "90", "r"])
    clock = Clock()
    stuck = FakeApi("stopped")
    stuck.start = lambda vmid: None  # Proxmox accepts the start but the VM never comes up
    answer = vm_power.VmPowerTransport(stuck, 231, clock=clock, sleep=clock.sleep).call([*W, "revert", "r"])
    assert "error" in answer and "reverted" not in answer


def test_watchdog_starts_a_vm_still_stopped_after_the_deadline(tmp_path):
    api, clock = FakeApi("stopped"), Clock()
    args = ["--api-url", "https://pve.example:8006", "--node", "pve", "--token-id", "aio@pve!power", "--vmid", "231",
            "--deadline", str(int(clock.now + 150)), "--run-id", "r1", "--log-dir", str(tmp_path)]
    result = vm_power.watchdog_main(args, api=api, clock=clock, sleep=clock.sleep)
    assert result["event"] == "started" and clock.now >= 1_800_000_150 and api.state == "running"
    events = [json.loads(line)["event"] for line in (tmp_path / "vm-watchdog-r1.jsonl").read_text().splitlines()]
    assert events == ["armed", "started"]
    again = vm_power.watchdog_main(args, api=FakeApi("running"), clock=clock, sleep=clock.sleep)
    assert again["event"] == "nothing to do"


def test_watchdog_retries_and_says_when_it_gave_up(tmp_path):
    clock = Clock()
    args = ["--api-url", "https://pve.example:8006", "--node", "pve", "--token-id", "aio@pve!power", "--vmid", "231",
            "--deadline", str(int(clock.now)), "--run-id", "r2", "--log-dir", str(tmp_path)]
    result = vm_power.watchdog_main(args, api=FakeApi("stopped", fail={"start"}), clock=clock, sleep=clock.sleep)
    assert result["event"] == "gave up"


def test_api_sends_the_token_header_and_maps_http_errors():
    seen = []

    def opener(request, timeout):
        seen.append((request.get_method(), request.full_url, request.get_header("Authorization")))
        return {"status": "running"}

    api = vm_power.ProxmoxApi("https://pve.example:8006", "pve", "aio@pve!power", "s3cr3t-uuid", opener=opener)
    assert api.status(231) == "running"
    assert seen == [("GET", "https://pve.example:8006/api2/json/nodes/pve/qemu/231/status/current",
                     "PVEAPIToken=aio@pve!power=s3cr3t-uuid")]
    with pytest.raises(TransportError, match="no Proxmox API token"):
        vm_power.transport_for({"power": {**PROXMOX, "vmid": 231}}, None, None)


def test_token_endpoint_is_write_only_and_checks_the_profile(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from chaosgen.api.routes import telemetry
    from chaosgen.config import secrets, settings

    saved = {}
    monkeypatch.setattr(secrets, "save_secret", lambda key, value: saved.update({key: value}))
    monkeypatch.setattr(settings, "load_settings", lambda: settings.ChaosGenSettings.model_validate(
        {"connect": {"host_profiles": [plan12().model_dump(mode="json")]}}))
    from threading import Lock
    from types import SimpleNamespace

    monkeypatch.delenv("CHAOSGEN_GATEWAY_SECRET", raising=False)
    app = FastAPI()
    app.include_router(telemetry.router)
    app.state.orchestrator = SimpleNamespace(pending_experiments=[], set_audit_context=lambda **k: None)
    app.state.mutating_lock = Lock()
    client = TestClient(app, headers={"X-Operator-Name": "synthetic"})
    ok = client.put("/v1/telemetry/systems/0a3597336475/proxmox-token", json={"secret": "1234abcd-5678-efgh"})
    assert ok.status_code == 200 and "secret" not in ok.text
    assert saved == {"CHAOSGEN_PROFILE_0A3597336475_PROXMOX_TOKEN": "1234abcd-5678-efgh"}
    assert client.put("/v1/telemetry/systems/nope/proxmox-token", json={"secret": "1234abcd-5678"}).status_code == 404
    assert client.put("/v1/telemetry/systems/0a3597336475/proxmox-token", json={"secret": "bad value;x"}).status_code == 422


def test_watchdog_gets_the_secret_only_through_its_environment(monkeypatch, tmp_path):
    seen = {}

    class Popen:
        def __init__(self, argv, env, **kw):
            seen.update(argv=argv, env=env, kw=kw)
            self.pid = 4321

    monkeypatch.setattr(vm_power.subprocess, "Popen", Popen)
    pid = vm_power.spawn_watchdog({**PROXMOX, "vmid": 231}, "s3cr3t-uuid", 1_800_000_150, "r1", tmp_path)
    assert pid == 4321 and "s3cr3t-uuid" not in " ".join(seen["argv"])
    assert seen["env"][vm_power.TOKEN_ENV] == "s3cr3t-uuid"
    assert seen["argv"][1:3] == ["-m", "chaosgen.lab.vm_power"] and "--vmid" in seen["argv"]
    assert seen["kw"]["stdin"] is vm_power.subprocess.DEVNULL
