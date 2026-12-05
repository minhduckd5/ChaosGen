"""Multi-step Bare Metal scenarios (B1): check rules, one approval, stage order, stop on the first failed step,
EMERGENCY HALT, one verdict and history. No host: the executor is replaced."""
import json
import threading

import pytest

from chaosgen.api.routes import host_faults
from chaosgen.config.settings import ChaosGenSettings, HostConnectProfile
from chaosgen.evaluation import host_fault_verdict as hv
from chaosgen.evaluation.host_scenario import check_scenario, scenario_hash, step_ids
from chaosgen.storage import host_fault_queue as q
from tests.test_host_fault_plan import PROFILE_ID
from tests.test_host_fault_routes import HEADERS, client, settings  # noqa: F401 - pytest fixtures

FRONT = {"name": "frontend-host", "resources": "node_exporter", "job": "nodes", "instance": "10.50.1.230:9100",
         "ssh_host": "10.50.1.230", "service": "nginx.service", "role": "target", "allowed_faults": ["cpu", "latency"]}
BACK = {"name": "backend-jvm", "resources": "jvm_actuator", "job": "app", "instance": "10.50.1.231:9966",
        "ssh_host": "10.50.1.231", "service": "petclinic.service", "role": "target",
        "allowed_faults": ["cpu", "memory", "kill", "stop"]}


def two_hosts():
    return HostConnectProfile.model_validate({
        "profile_id": PROFILE_ID, "name": "plan12", "hostname": "10.50.1.230", "user": "aio-chaos", "port": 22,
        "telemetry": {"max_fault_seconds": 120, "units": [BACK, FRONT]}})


def step(unit, fault, dose=0, seconds=30):
    return {"unit": unit, "fault": fault, "dose": dose, "seconds": seconds}


SCENARIO = {"name": "surge-and-crash", "gap_seconds": 10, "stages": [
    {"steps": [step("frontend-host", "latency", 200, 60), step("backend-jvm", "cpu", 20, 60)]},
    {"steps": [step("backend-jvm", "kill")]}]}


def failed(result):
    return {(c["where"], c["check"]) for c in result["checks"] if c["status"] == "fail"}


def test_a_valid_scenario_plans_every_step_and_hashes_without_run_ids():
    result = check_scenario(two_hosts(), SCENARIO)
    assert result["valid"], failed(result)
    plan = result["plan"]
    assert [[s["fault"] for s in stage["steps"]] for stage in plan["stages"]] == [["latency", "cpu"], ["kill"]]
    assert result["estimated_seconds"] == 60 + 10 + 30
    assert check_scenario(two_hosts(), SCENARIO)["content_id"] == result["content_id"] == scenario_hash(plan)
    assert len(set(step_ids(plan))) == 3


def test_the_stage_limit_is_the_settings_batch_limit(monkeypatch):
    six = {"name": "six", "gap_seconds": 0, "stages": [{"steps": [step("backend-jvm", "cpu", 20, 20)]}] * 6}
    assert check_scenario(two_hosts(), six)["valid"]                       # over the old fixed 5
    assert ("scenario", "stages") in failed(check_scenario(two_hosts(), six, max_stages=5))
    settings = ChaosGenSettings()
    settings.batch.max_stages, settings.batch.max_parallel_faults = 4, 2
    monkeypatch.setattr("chaosgen.config.settings.load_settings", lambda *a, **k: settings)
    assert host_faults._limits() == {"max_parallel": 2, "max_stages": 4}


def test_parallel_faults_must_be_on_different_hosts_and_each_step_keeps_its_own_checks():
    same_host = {**SCENARIO, "stages": [{"steps": [step("backend-jvm", "cpu", 20), step("backend-jvm", "kill")]}]}
    assert ("stage 1", "one fault per host") in failed(check_scenario(two_hosts(), same_host))
    not_allowed = {**SCENARIO, "stages": [{"steps": [step("frontend-host", "kill")]}]}
    assert ("stage 1 step 1", "fault") in failed(check_scenario(two_hosts(), not_allowed))
    too_wide = {**SCENARIO, "stages": [{"steps": [step("frontend-host", "cpu", 10), step("backend-jvm", "cpu", 10)]}]}
    assert ("stage 1", "parallel") in failed(check_scenario(two_hosts(), too_wide, max_parallel=1))
    too_long = {**SCENARIO, "gap_seconds": 300, "stages": [{"steps": [step("backend-jvm", "cpu", 10, 120)]}] * 6}
    assert {("scenario", "stages"), ("scenario", "length")} <= failed(check_scenario(two_hosts(), too_long, max_stages=5))


@pytest.fixture
def scenario_client(client, settings, monkeypatch):  # noqa: F811
    monkeypatch.setattr(host_faults, "_run_scenario", lambda *args: client.started.append(args))
    settings["doc"] = ChaosGenSettings.model_validate({"connect": {"host_profiles": [two_hosts().model_dump(mode="json")]}})
    return client


def test_queue_needs_the_checked_content_and_arm_runs_the_scenario_once(scenario_client):
    check = scenario_client.post(f"/v1/telemetry/systems/{PROFILE_ID}/scenario-check", json=SCENARIO).json()
    assert check["valid"]
    stale = scenario_client.post(f"/v1/telemetry/systems/{PROFILE_ID}/scenario-queue",
                                 json={"scenario": {**SCENARIO, "gap_seconds": 20}, "content_id": check["content_id"]},
                                 headers=HEADERS)
    assert stale.status_code == 409
    row = scenario_client.post(f"/v1/telemetry/systems/{PROFILE_ID}/scenario-queue",
                               json={"scenario": SCENARIO, "content_id": check["content_id"]}, headers=HEADERS).json()
    assert row["kind"] == "scenario" and q.load()[0]["trusted"]
    sid = row["plan"]["run_id"]
    assert scenario_client.post(f"/v1/host-faults/{sid}/arm", headers=HEADERS).status_code == 202
    assert len(scenario_client.started) == 1 and q.load()[0]["state"] == "running"


def test_a_hand_edited_scenario_loses_its_approval(scenario_client):
    check = scenario_client.post(f"/v1/telemetry/systems/{PROFILE_ID}/scenario-check", json=SCENARIO).json()
    sid = scenario_client.post(f"/v1/telemetry/systems/{PROFILE_ID}/scenario-queue",
                               json={"scenario": SCENARIO, "content_id": check["content_id"]}, headers=HEADERS).json()["plan"]["run_id"]
    body = json.loads(q.default_path().read_text())
    body["items"][0]["plan"]["stages"][1]["steps"][0]["seconds"] = 120
    q.default_path().write_text(json.dumps(body))
    assert scenario_client.post(f"/v1/host-faults/{sid}/arm", headers=HEADERS).status_code == 409


def _queued(settings):  # noqa: F811
    plan = check_scenario(two_hosts(), SCENARIO)["plan"]
    row = {"kind": "scenario", "plan": plan, "profile_id": PROFILE_ID, "request": SCENARIO,
           "approved_hash": scenario_hash(plan), "queued_by": "synthetic-owner", "state": "running"}
    q.save([row])
    return q.load()[0]


def _fake(outcomes, calls, release=None):
    def execute_step(plan, profile_id, saved, operator, approved_by, halted, also_targeted):
        calls.append((plan["unit"], plan["fault"], also_targeted))
        outcome = outcomes.get((plan["unit"], plan["fault"]), "success")
        if release is not None:
            release.wait(2)
        reason = halted() if outcome == "halted" else None
        if outcome == "unrecovered":  # ran and reverted cleanly, but never looked healthy again
            return {"run_id": plan["run_id"], "outcome": "success", "abort_reason": None,
                    "recovery": {"recovered": False, "seconds": 300}}, f"/receipts/{plan['run_id']}"
        return {"run_id": plan["run_id"], "outcome": "aborted" if reason else outcome, "abort_reason": reason or
                ("error share over 5.0% for 30s: web" if outcome == "aborted" else None)}, f"/receipts/{plan['run_id']}"
    return execute_step


def test_stages_run_in_order_parallel_steps_know_each_other(settings, monkeypatch):  # noqa: F811
    row = _queued(settings)
    monkeypatch.setattr(host_faults, "_ACTIVE", {row["plan"]["run_id"]: threading.Event()})
    calls = []
    host_faults._run_scenario(row, two_hosts(), "synthetic-owner", host_faults._ACTIVE[row["plan"]["run_id"]],
                              execute_step=_fake({}, calls), sleep=lambda s: None)
    done = q.load()[0]
    assert done["state"] == "done" and done["outcome"] == "success"
    assert sorted(calls[:2]) == [("backend-jvm", "cpu", ("frontend-host",)), ("frontend-host", "latency", ("backend-jvm",))]
    assert calls[2][:2] == ("backend-jvm", "kill")
    assert [s["stage"] for s in done["steps"]] == [1, 1, 2] and host_faults._ACTIVE == {}


def test_the_first_failed_step_skips_the_remaining_stages(settings, monkeypatch):  # noqa: F811
    row = _queued(settings)
    monkeypatch.setattr(host_faults, "_ACTIVE", {row["plan"]["run_id"]: threading.Event()})
    calls = []
    host_faults._run_scenario(row, two_hosts(), "synthetic-owner", host_faults._ACTIVE[row["plan"]["run_id"]],
                              execute_step=_fake({("backend-jvm", "cpu"): "aborted"}, calls), sleep=lambda s: None)
    done = q.load()[0]
    assert done["outcome"] == "aborted" and len(calls) == 2
    assert [s["outcome"] for s in done["steps"]][-1] == "skipped"


def test_a_step_that_never_recovered_skips_the_remaining_stages(settings, monkeypatch):  # noqa: F811
    # run 1734a24c: stage 1 ran and reverted (outcome success) but was never seen healthy again; stage 2 was stopped
    # only by its own no-traffic preflight. The runner itself must not put the next fault on an unconfirmed system.
    row = _queued(settings)
    monkeypatch.setattr(host_faults, "_ACTIVE", {row["plan"]["run_id"]: threading.Event()})
    calls = []
    host_faults._run_scenario(row, two_hosts(), "synthetic-owner", host_faults._ACTIVE[row["plan"]["run_id"]],
                              execute_step=_fake({("backend-jvm", "cpu"): "unrecovered"}, calls), sleep=lambda s: None)
    done = q.load()[0]
    assert len(calls) == 2 and [s["outcome"] for s in done["steps"]][-1] == "skipped"
    assert {s["unit"]: s.get("recovered") for s in done["steps"] if s["stage"] == 1} == {"backend-jvm": False, "frontend-host": None}


def test_emergency_halt_reaches_a_running_scenario(settings, monkeypatch):  # noqa: F811
    row = _queued(settings)
    halt = threading.Event()
    monkeypatch.setattr(host_faults, "_ACTIVE", {row["plan"]["run_id"]: halt})
    release = threading.Event()
    calls = []
    worker = threading.Thread(target=host_faults._run_scenario, args=(row, two_hosts(), "synthetic-owner", halt),
                              kwargs={"execute_step": _fake({("frontend-host", "latency"): "halted",
                                                             ("backend-jvm", "cpu"): "halted"}, calls, release),
                                      "sleep": lambda s: None})
    worker.start()
    assert host_faults.halt_all() == [row["plan"]["run_id"]]
    release.set()
    worker.join(5)
    done = q.load()[0]
    assert done["outcome"] == "aborted" and done["abort_reason"] == "operator halt"
    assert [s["outcome"] for s in done["steps"]] == ["aborted", "aborted", "skipped"]


def _receipt(plan, **change):
    base = {"run_id": plan["run_id"], "plan": plan, "abort_error_percent": 5.0, "outcome": "success", "abort_reason": None,
            "fault_window": {"start": 1000, "end": 1000 + plan["seconds"]}, "revert": {"ok": True},
            "recovery": {"recovered": True, "seconds": 60, "polls": [{"at": 15, "problems": []}] * 4}}
    return {**base, **change}


def test_the_scenario_verdict_tags_every_step_and_takes_the_worst_resilience():
    plan = check_scenario(two_hosts(), SCENARIO)["plan"]
    lat, cpu, kill = [s for stage in plan["stages"] for s in stage["steps"]]
    receipts = {lat["run_id"]: _receipt(lat), cpu["run_id"]: _receipt(cpu),
                kill["run_id"]: _receipt(kill, recovery={"recovered": True, "seconds": 90,
                                                         "polls": [{"at": 15, "problems": ["frontend-nginx 502"]}] * 2})}
    row = {"plan": plan, "state": "done", "outcome": "success", "steps": []}
    report = hv.scenario_verdict(row, receipts)
    assert report.verdict.value == "pass" and report.metadata["resilience"] == "recovered"
    assert {"s1a:revert_confirmed", "s1b:recovered", "s2:recovered"} <= {c.id for c in report.checks}
    span = hv.scenario_window(row, receipts)
    assert span["fault_window"] == {"start": 1000, "end": 1000 + 30 + 90} and span["plan"]["unit"] == ["backend-jvm", "frontend-host"]


def test_a_skipped_stage_is_recorded_and_never_counted_as_passed():
    plan = check_scenario(two_hosts(), SCENARIO)["plan"]
    lat, cpu, _kill = [s for stage in plan["stages"] for s in stage["steps"]]
    receipts = {lat["run_id"]: _receipt(lat), cpu["run_id"]: _receipt(cpu, outcome="aborted",
                                                                        abort_reason="error share over 5.0% for 30s: web")}
    report = hv.scenario_verdict({"plan": plan, "state": "done", "outcome": "aborted", "steps": []}, receipts)
    skipped = next(c for c in report.checks if c.id == "s2:ran")
    assert (skipped.passed, skipped.required, skipped.inconclusive) == (False, False, True)
    assert report.verdict.value == "fail" and "1 step(s) did not run" in report.rationale


def test_history_shows_the_scenario_once_with_its_verdict(tmp_path, monkeypatch):
    from chaosgen.api.routes import experiments
    from chaosgen.config import paths

    plan = check_scenario(two_hosts(), SCENARIO)["plan"]
    folder = tmp_path / "host_fault_receipts"
    folder.mkdir()
    for s in [s for stage in plan["stages"] for s in stage["steps"]]:
        (folder / f"host-fault-{s['run_id']}.json").write_text(json.dumps(_receipt(s)), encoding="utf-8")
    steps = [{"run_id": s["run_id"]} for stage in plan["stages"] for s in stage["steps"]]
    monkeypatch.setattr(paths, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(q, "load", lambda path=None: [{"kind": "scenario", "plan": plan, "state": "done", "outcome": "success",
                                                       "steps": steps, "profile_id": PROFILE_ID}])
    host = lambda run_id: {"run_id": run_id, "infra_id": f"connect-host:{PROFILE_ID}", "status": "COMPLETED",  # noqa: E731
                           "outcome": "NOT_JUDGED"}
    runs = experiments._judge_host_runs([host(plan["run_id"])] + [host(s["run_id"]) for s in steps])
    assert [(r["run_id"], r["outcome"]) for r in runs] == [(plan["run_id"], "PASS")]


def test_history_times_a_scenario_from_arm_to_finish(tmp_path, monkeypatch):
    from chaosgen.api.routes import experiments
    from chaosgen.config import paths

    plan = check_scenario(two_hosts(), SCENARIO)["plan"]
    monkeypatch.setattr(paths, "CONFIG_DIR", tmp_path)
    row = {"kind": "scenario", "plan": plan, "state": "done", "outcome": "success", "steps": [], "profile_id": PROFILE_ID,
           "queued_at": 1_000, "armed_at": 1_090, "finished_at": 1_214}
    monkeypatch.setattr(q, "load", lambda path=None: [row])
    run = lambda: {"run_id": plan["run_id"], "infra_id": f"connect-host:{PROFILE_ID}", "status": "COMPLETED",  # noqa: E731
                   "outcome": "NOT_JUDGED", "started_at": "queued", "finished_at": None, "duration_seconds": None}
    [judged] = experiments._judge_host_runs([run()])
    assert judged["duration_seconds"] == 124.0
    assert judged["started_at"].startswith("1970-01-01T00:18:10") and judged["finished_at"].startswith("1970-01-01T00:20:14")

    row.update(state="running", finished_at=None)
    [running] = experiments._judge_host_runs([run()])
    assert running["duration_seconds"] is None and running["started_at"] == "queued"


def test_a_partly_measured_scenario_keeps_its_run_window_evidence(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from chaosgen.api.routes import verdict as route
    from chaosgen.config import paths

    plan = check_scenario(two_hosts(), SCENARIO)["plan"]
    lat, cpu, kill = [s for stage in plan["stages"] for s in stage["steps"]]
    folder = tmp_path / "host_fault_receipts"
    folder.mkdir()
    blocked = _receipt(kill, outcome="blocked", recovery=None, fault_window=None,
                       preflight={"problems": ["an entry point has no traffic, so impact cannot be watched"]})
    for step, body in ((lat, _receipt(lat)), (cpu, _receipt(cpu)), (kill, blocked)):
        (folder / f"host-fault-{step['run_id']}.json").write_text(json.dumps(body), encoding="utf-8")
    monkeypatch.setattr(paths, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(route, "_scenario_row", lambda run_id: {"kind": "scenario", "plan": plan, "state": "done",
                                                                 "outcome": "blocked", "steps": [{"run_id": s["run_id"]} for s in (lat, cpu, kill)]})

    async def effect(span, folder):
        return {"status": "none", "detail": "Analyze saw no user impact"}
    monkeypatch.setattr(route, "_run_effect", effect)
    app = FastAPI()
    app.include_router(route.router)
    body = TestClient(app).get(f"/v1/verdict/run/{plan['run_id']}").json()
    assert body["metadata"]["run_outcome"] == "INCONCLUSIVE" and body["metadata"]["measured_steps"] == ["s1a resilient", "s1b resilient"]
    assert body["metadata"]["effect"]["status"] == "none"
    # the measured steps are evidence of their own: never "no effect observed"
    assert body["presentation"]["status_label"] == "INCONCLUSIVE"
