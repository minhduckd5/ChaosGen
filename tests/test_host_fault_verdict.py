"""Verdict of a Bare Metal fault, rebuilt from its receipt: resilient / recovered / collapsed / untested. No host."""
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from chaosgen.evaluation.host_fault_verdict import load_receipt, verdict_from_receipt

PLAN = {"run_id": "0123456789abcdef", "unit": "backend-jvm", "fault": "cpu", "dose": 20, "seconds": 60,
        "dose_unit": "% of one core"}
HEALTHY = {"at": 15, "problems": []}


def receipt(**change):
    base = {"schema": "chaosgen-host-fault-receipt/1", "run_id": PLAN["run_id"], "plan": PLAN, "approved_by": "owner",
            "abort_error_percent": 5.0, "fault_window": {"start": 100, "end": 160}, "abort_reason": None,
            "revert": {"ok": True, "attempts": 1}, "outcome": "success",
            "recovery": {"recovered": True, "seconds": 60, "polls": [HEALTHY] * 4}}
    return {**base, **change}


def test_a_clean_run_is_resilient_and_passes():
    report = verdict_from_receipt(receipt())
    assert report.verdict.value == "pass"
    assert report.metadata["resilience"] == "resilient"
    assert {c.id for c in report.checks} == {"revert_confirmed", "error_budget", "no_collateral", "recovered"}
    assert "cpu 20 % of one core on backend-jvm for 60s" in report.claim


def test_unhealthy_polls_after_the_revert_mean_recovered_not_resilient():
    polls = [{"at": 15, "problems": ["frontend-nginx 502"]}] + [HEALTHY] * 4
    report = verdict_from_receipt(receipt(recovery={"recovered": True, "seconds": 75, "polls": polls,
        "access_logs": [{"first_clean_after_revert_s": 33}, {"first_clean_after_revert_s": None}]}))
    assert (report.verdict.value, report.metadata["resilience"]) == ("pass", "recovered")
    clean = next(c for c in report.checks if c.id == "first_clean_request")
    assert (clean.required, clean.observed) == (False, 33.0)


def test_an_error_budget_abort_fails_the_claim_but_records_the_recovery():
    report = verdict_from_receipt(receipt(abort_reason="error share over 5.0% for 30s: frontend-nginx", outcome="aborted"))
    assert report.verdict.value == "fail"
    assert report.metadata["resilience"] == "recovered"
    assert not next(c for c in report.checks if c.id == "error_budget").passed
    assert "error_budget" in report.rationale


def test_no_recovery_within_the_window_is_collapsed():
    report = verdict_from_receipt(receipt(recovery={"recovered": False, "seconds": 300,
                                                    "polls": [{"at": 15, "problems": ["no traffic"]}]}))
    assert (report.verdict.value, report.metadata["resilience"]) == ("fail", "collapsed")


SILENT = {"at": 15, "error_share": {"backend-api": None, "frontend-nginx": None}, "down_units": [],
          "problems": ["backend-api no traffic", "frontend-nginx no traffic"]}


def test_a_recovery_window_with_no_traffic_anywhere_is_not_measured_never_collapsed():
    # run 1734a24c: the loader's p95 guard stopped it mid-fault, so every poll after the revert saw silence
    silent = receipt(recovery={"recovered": False, "seconds": 303, "polls": [SILENT] * 20},
                     preflight={"sample": {}, "problems": [], "samples": 1}, traffic_last_seen_s=95)
    report = verdict_from_receipt(silent)
    assert report.metadata["resilience"] == "untested"
    assert (report.metadata["run_outcome"], report.metadata["recovery_status"]) == ("INCONCLUSIVE", "not measured (no traffic)")
    assert report.rationale.startswith("The fault ran, but no traffic")
    # the client gave up mid-fault: named as user impact, optional, never a pass and never the resilience class
    assert [(c.id, c.passed, c.required) for c in report.checks] == [("fault_ran", False, True), ("client_stopped", False, False)]
    assert "last request was seen 95s into the 60s fault" in report.checks[1].message
    assert report.metadata["client_stopped"] is True
    assert report.metadata["resilience_reason"].startswith("Recovery not measured") and "Users were affected" in report.rationale

    # a receipt from before traffic_last_seen_s (run 1734a24c) still names the stopped client, without a time
    old = {k: v for k, v in silent.items() if k != "traffic_last_seen_s"}
    assert "revert. A client" in verdict_from_receipt(old).checks[1].message

    from chaosgen.evaluation.host_fault_verdict import scenario_verdict
    step = {"fault": "heap", "unit": "backend-jvm"}
    row = {"plan": {"run_id": "fedcba9876543210", "name": "heap-then-kill",
                    "stages": [{"steps": [{**step, "run_id": PLAN["run_id"]}]}, {"steps": [{**step, "run_id": "1" * 16}]}]}}
    blocked = receipt(run_id="1" * 16, outcome="blocked", recovery=None, fault_window=None,
                      preflight={"problems": ["an entry point has no traffic, so impact cannot be watched"]})
    scenario = scenario_verdict(row, {PLAN["run_id"]: silent, "1" * 16: blocked})
    assert scenario.metadata["resilience"] == "untested" and scenario.metadata["client_stopped"] is True
    assert scenario.rationale.startswith("No step gave a usable answer, so the claim was not tested (s1 heap on backend-jvm: no traffic")
    assert "s2 heap on backend-jvm: an entry point has no traffic" in scenario.rationale
    assert scenario.rationale.endswith("Users were affected: the client stopped sending during s1.")
    assert "Outcome blocked: an entry point has no traffic, so impact cannot be watched." in [c.message.split(": ", 1)[1] for c in scenario.checks]


def test_a_blocked_run_says_why_and_never_repeats_its_outcome():
    report = verdict_from_receipt(receipt(outcome="blocked", recovery=None, preflight={"problems": []}))
    assert report.checks[0].message == "Outcome blocked: no reason recorded."
    assert "client_stopped" not in report.metadata


@pytest.mark.parametrize("bad", [
    {**SILENT, "error_share": {"backend-api": None, "frontend-nginx": 0.4}, "problems": ["backend-api no traffic", "frontend-nginx 40% errors"]},
    {**SILENT, "down_units": ["backend-jvm"]},
    {"at": 15, "problems": ["telemetry unreadable: URLError"]},
])
def test_any_poll_with_a_real_problem_or_no_reading_keeps_a_missed_recovery_collapsed(bad):
    report = verdict_from_receipt(receipt(recovery={"recovered": False, "seconds": 303, "polls": [SILENT] * 19 + [bad]}))
    assert (report.verdict.value, report.metadata["resilience"]) == ("fail", "collapsed")


def test_collateral_and_an_unconfirmed_revert_fail():
    report = verdict_from_receipt(receipt(abort_reason="non-target unit restarted (identity changed): backend-host",
                                          outcome="aborted", revert={"ok": False, "attempts": 3}))
    failed = {c.id for c in report.checks if not c.passed}
    assert failed == {"no_collateral", "revert_confirmed"}
    assert report.metadata["cleanup_status"] == "host expiry"


@pytest.mark.parametrize("change,run_outcome", [
    ({"outcome": "blocked", "preflight": {"error": "telemetry unreadable: URLError"}, "recovery": None}, "INCONCLUSIVE"),
    ({"abort_reason": "operator halt", "outcome": "aborted"}, "ABORTED"),
    ({"abort_reason": "target host 10.50.1.231 unreachable over ssh on 2 polls in a row", "outcome": "aborted"}, "ABORTED"),
])
def test_runs_that_say_nothing_about_the_system_are_untested(change, run_outcome):
    report = verdict_from_receipt(receipt(**change))
    assert report.metadata["resilience"] == "untested"
    assert report.metadata["run_outcome"] == run_outcome
    assert [c.inconclusive for c in report.checks] == [True]


def test_old_receipts_without_polls_never_claim_resilient():
    report = verdict_from_receipt(receipt(recovery={"recovered": True, "seconds": 105}))
    assert report.metadata["resilience"] == "recovered"


def test_the_run_verdict_route_rebuilds_a_bare_metal_verdict_from_its_receipt(tmp_path, monkeypatch):
    from chaosgen.api.routes import verdict as route
    from chaosgen.config import paths

    folder = tmp_path / "host_fault_receipts"
    folder.mkdir()
    (folder / f"host-fault-{PLAN['run_id']}.json").write_text(json.dumps(receipt()), encoding="utf-8")
    monkeypatch.setattr(paths, "CONFIG_DIR", tmp_path)
    app = FastAPI()
    app.include_router(route.router)
    client = TestClient(app)
    body = client.get(f"/v1/verdict/run/{PLAN['run_id']}").json()
    assert body["metadata"]["resilience"] == "resilient"
    assert body["presentation"]["status_label"] == "PASS"
    assert client.get("/v1/verdict/run/fedcba9876543210").status_code == 404
    assert load_receipt(folder, PLAN["run_id"])["run_id"] == PLAN["run_id"]
    with pytest.raises(ValueError):
        load_receipt(folder, "../etc")


# --- G4: Analyze over the run's own window ---
from chaosgen.evaluation.host_fault_verdict import effect_window, summarize_effect, with_effect  # noqa: E402

REPORT = {"user_impact": {"windows": [{"service": "frontend-nginx", "signal": "latency_p95", "first_minute_end": 1260,
                                       "last_minute_end": 1440, "peak": 0.098, "minutes": 4,
                                       "baseline_p95": 0.02, "material_limit": 0.04}]},
          "eligible_ranking": [{"service": "backend-jvm", "rank": 1}],
          "services": [{"service": "backend-jvm", "triage": {"deviations": [{"signal": "restarts"}]}},
                       {"service": "frontend-host", "triage": {"deviations": []}}],
          "network_paths": [{"caller": "frontend-nginx", "callee": "backend-api", "status": "callee_unknown"}],
          "log_cross_check": [{"access_log": "nginx-access", "status": "agree"}]}


def test_the_effect_window_covers_the_fault_and_recovery_with_a_baseline_before_it():
    window = effect_window(receipt(fault_window={"start": 1000, "end": 1031}, recovery={"recovered": True, "seconds": 136}))
    assert window == {"observation_start": 900, "observation_minutes": 10, "baseline_end": 900}  # +136 s recovery +300 s tail
    long = effect_window(receipt(fault_window={"start": 1000, "end": 1120}, recovery={"recovered": True, "seconds": 400}))
    assert long["observation_minutes"] == 16  # 900 → 1820 rounded up to whole minutes
    assert effect_window(receipt(fault_window=None)) is None


def test_the_summary_keeps_what_the_verdict_needs_and_marks_the_target():
    effect = summarize_effect(REPORT, {"observation_start": 900}, "backend-jvm")
    assert effect["status"] == "observed" and effect["target_flagged"]
    assert effect["eligible"] == [{"unit": "backend-jvm", "rank": 1, "signals": ["restarts"]}]
    assert "frontend-nginx latency_p95" in effect["detail"] and "#1 backend-jvm" in effect["detail"]
    # the detector's bar travels with the window, so the verdict can size the impact against normal
    assert effect["impact_windows"][0] | {} == {"service": "frontend-nginx", "signal": "latency_p95",
                                                "first_minute_end": 1260, "last_minute_end": 1440, "peak": 0.098,
                                                "minutes": 4, "baseline_p95": 0.02, "material_limit": 0.04}
    quiet = summarize_effect({"user_impact": {"windows": []}, "services": []}, {}, "backend-jvm")
    assert quiet["status"] == "none" and quiet["traffic"] == {"status": "unknown", "ratios": {}}
    workload = {"status": "different", "services": {"gateway": {"ratio": 0.38281, "status": "different"},
                                                    "web": {"ratio": None, "status": "different"}}}
    fell = summarize_effect({"user_impact": {"windows": [], "workload": workload}, "services": []}, {}, "backend-jvm")
    assert fell["traffic"] == {"status": "different", "ratios": {"gateway": 0.38}}
    assert fell["target_restarts"] == []
    lifecycle = {"signal": "pod_lifecycle", "last_minute_end": 1797002280}
    services = [{"service": "application", "triage": {"deviations": [lifecycle, {"signal": "jvm_cpu"}]}},
                {"service": "postgres", "triage": {"deviations": [dict(lifecycle)]}}]
    crashed = summarize_effect({"user_impact": {"windows": []}, "services": services}, {}, "application")
    assert crashed["target_restarts"] == [{"unit": "application", "signal": "pod_lifecycle", "minute_end": 1797002280}]


def test_the_effect_adds_an_optional_check_and_never_flips_the_verdict():
    report = with_effect(verdict_from_receipt(receipt()), {"status": "none", "detail": "nothing"})
    check = next(c for c in report.checks if c.id == "effect_observed")
    assert (check.required, check.passed, report.verdict.value) == (False, False, "pass")
    pending = with_effect(verdict_from_receipt(receipt()), {"status": "pending", "detail": "later"})
    assert "effect_observed" not in {c.id for c in pending.checks}


def test_user_impact_the_polls_missed_lowers_resilience_like_a_kubernetes_run():
    # S3 (run dac8330d, 2026-12-06): error share stayed 0 on every poll, but p95 latency hit 2.4 s during the fault
    window = {"observation_start": 1000, "observation_minutes": 15}
    ended = {"status": "observed", "detail": "latency", "window": window,
             "impact_windows": [{"service": "frontend-nginx", "signal": "latency_p95", "first_minute_end": 1060,
                                 "last_minute_end": 1180, "peak": 2.42}]}
    clean = verdict_from_receipt(receipt())
    assert clean.metadata["resilience"] == "resilient"
    report = with_effect(clean, ended)
    assert report.metadata["resilience"] == "recovered" and report.verdict.value == "pass"
    assert "frontend-nginx latency p95" in report.metadata["resilience_reason"] and "run window" in report.rationale
    still = dict(ended, impact_windows=[dict(ended["impact_windows"][0], last_minute_end=1000 + 15 * 60)])
    assert with_effect(verdict_from_receipt(receipt()), still).metadata["resilience"] == "collapsed"
    # the run window never raises a class, and no impact leaves it alone
    assert with_effect(verdict_from_receipt(receipt()), {"status": "none", "detail": "-", "window": window,
                                                         "impact_windows": []}).metadata["resilience"] == "resilient"


def _route(tmp_path, monkeypatch, **change):
    from chaosgen.api.routes import verdict as route
    from chaosgen.config import paths
    from chaosgen.storage import host_fault_queue

    folder = tmp_path / "host_fault_receipts"
    folder.mkdir(exist_ok=True)
    (folder / f"host-fault-{PLAN['run_id']}.json").write_text(json.dumps(receipt(**change)), encoding="utf-8")
    monkeypatch.setattr(paths, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(host_fault_queue, "load", lambda path=None: [{"plan": {"run_id": PLAN["run_id"]}, "profile_id": "p12"}])
    app = FastAPI()
    app.include_router(route.router)
    return TestClient(app), folder


def test_the_route_analyzes_the_settled_run_window_once_and_caches_it(tmp_path, monkeypatch):
    from chaosgen.api.routes import telemetry

    calls = []

    async def analyze(system, minutes, hours, start, inspect, baseline_end):
        calls.append((system, minutes, hours, start, inspect, baseline_end))
        return {"report": {"user_impact": {"windows": []}} if minutes == 120 else REPORT}  # 120: the baseline check
    monkeypatch.setattr(telemetry, "_analyze_system_live", analyze)
    client, folder = _route(tmp_path, monkeypatch)
    body = client.get(f"/v1/verdict/run/{PLAN['run_id']}").json()
    assert calls == [("p12", 120, 2, -7200, False, -7200), ("p12", 9, 2, 0, False, 0)]  # fault 100..160 + 60 s recovery + 300 s tail → 00:00 for 9 min
    assert body["metadata"]["effect"]["status"] == "observed"
    assert any(c["id"] == "effect_observed" and c["passed"] for c in body["checks"])
    assert body["metadata"]["effect"]["faults"] == [{"name": "cpu on backend-jvm", "target": "backend-jvm", "start": 100,
                                                     "end": 160, "closed": True, "recovered": 220}]  # timeline lane
    again = client.get(f"/v1/verdict/run/{PLAN['run_id']}").json()
    assert len(calls) == 2 and (folder / f"host-fault-run-window-{PLAN['run_id']}.json").exists()
    assert again["metadata"]["effect"]["faults"][0]["recovered"] == 220  # added on read, also over the cache
    cached = json.loads((folder / f"host-fault-run-window-{PLAN['run_id']}.json").read_text(encoding="utf-8"))
    assert "faults" not in cached


def test_a_run_whose_client_stopped_still_gets_its_run_window_evidence(tmp_path, monkeypatch):
    # S2 (run 27ceac44, 2026-12-06): nginx's limiter answered the loader 429 and it stopped; the verdict says users were
    # affected, so the window it cites is read, while the class stays untested
    from chaosgen.api.routes import telemetry

    async def analyze(system, minutes, hours, start, inspect, baseline_end):
        return {"report": {"user_impact": {"windows": []}} if minutes == 120 else REPORT}
    monkeypatch.setattr(telemetry, "_analyze_system_live", analyze)
    client, _ = _route(tmp_path, monkeypatch, recovery={"recovered": False, "seconds": 303, "polls": [SILENT] * 20},
                       preflight={"sample": {}, "problems": [], "samples": 1}, traffic_last_seen_s=95)
    body = client.get(f"/v1/verdict/run/{PLAN['run_id']}").json()
    assert body["metadata"]["client_stopped"] is True and body["metadata"]["effect"]["status"] == "observed"
    assert body["metadata"]["resilience"] == "untested"


def test_two_reads_at_once_analyze_the_run_window_once_and_both_get_the_effect(tmp_path, monkeypatch):
    import asyncio

    from chaosgen.api.routes import telemetry
    from chaosgen.api.routes import verdict as route

    calls = []

    async def analyze(system, minutes, hours, start, inspect, baseline_end):
        calls.append(minutes)
        await asyncio.sleep(0.05)  # the second read arrives while this one is still analyzing
        return {"report": {"user_impact": {"windows": []}} if minutes == 120 else REPORT}
    monkeypatch.setattr(telemetry, "_analyze_system_live", analyze)
    _, folder = _route(tmp_path, monkeypatch)

    async def both():
        return await asyncio.gather(route._run_effect(receipt(), folder), route._run_effect(receipt(), folder))
    first, second = asyncio.run(both())
    assert calls == [120, 9]  # one baseline check and one run-window Analyze, not two of each
    assert first["status"] == second["status"] == "observed"


def test_fault_spans_skip_steps_that_never_ran_and_omit_an_unknown_recovery():
    from chaosgen.evaluation.host_fault_verdict import fault_spans

    spans = fault_spans([receipt(fault_window=None), receipt(recovery=None, fault_window={"start": 50, "end": 80})])
    assert spans == [{"name": "cpu on backend-jvm", "target": "backend-jvm", "start": 50, "end": 80, "closed": True}]


def test_the_route_reports_pending_before_the_window_settles_and_survives_a_failed_analyze(tmp_path, monkeypatch):
    import time

    from fastapi import HTTPException

    from chaosgen.api.routes import telemetry

    now = int(time.time())
    client, _ = _route(tmp_path, monkeypatch, fault_window={"start": now - 30, "end": now})
    assert client.get(f"/v1/verdict/run/{PLAN['run_id']}").json()["metadata"]["effect"]["status"] == "pending"

    async def busy(*args):
        raise HTTPException(429, "Another analysis is running; try again after it finishes")
    monkeypatch.setattr(telemetry, "_analyze_system_live", busy)
    client, folder = _route(tmp_path, monkeypatch)
    body = client.get(f"/v1/verdict/run/{PLAN['run_id']}").json()
    assert body["metadata"]["effect"]["status"] == "not_measured"
    assert body["presentation"]["status_label"] == "PASS"
    assert not (folder / f"host-fault-run-window-{PLAN['run_id']}.json").exists()  # retried on the next request


def test_history_judges_bare_metal_runs_from_receipts_and_drops_unarmed_removals(tmp_path, monkeypatch):
    from chaosgen.api.routes import experiments
    from chaosgen.config import paths
    from chaosgen.storage import host_fault_queue

    folder = tmp_path / "host_fault_receipts"
    folder.mkdir()
    aborted = receipt(abort_reason="error share over 5.0% for 30s: web", outcome="aborted")
    for run_id, body in (("0123456789abcdef", receipt()), ("1111111111111111", {**aborted, "run_id": "1111111111111111"})):
        (folder / f"host-fault-{run_id}.json").write_text(json.dumps(body), encoding="utf-8")
    monkeypatch.setattr(paths, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(host_fault_queue, "load", lambda path=None: [{"plan": {"run_id": "2222222222222222"}, "state": "queued"}])
    host = lambda run_id: {"run_id": run_id, "infra_id": "connect-host:p12", "status": "COMPLETED", "outcome": "NOT_JUDGED"}  # noqa: E731
    pod = {"run_id": "00000000-0000-0000-0000-000000000000", "infra_id": "connect-kubernetes:x", "status": "COMPLETED", "outcome": "NOT_JUDGED"}
    runs = experiments._judge_host_runs([host("0123456789abcdef"), host("1111111111111111"),
                                         {**host("2222222222222222"), "status": "PENDING", "outcome": None},
                                         {**host("3333333333333333"), "status": "INTERRUPTED", "outcome": None}, pod])
    assert [(r["run_id"][:4], r["outcome"]) for r in runs] == [("0123", "PASS"), ("1111", "FAIL"), ("2222", None), ("0000", "NOT_JUDGED")]


def test_a_service_that_came_back_during_the_window_says_so():
    report = verdict_from_receipt(receipt(recovery={"recovered": True, "seconds": 105, "polls": [HEALTHY] * 4,
                                                    "access_logs": [{"first_clean_after_revert_s": -22}]}))
    check = next(c for c in report.checks if c.id == "first_clean_request")
    assert check.observed == -22.0 and "22s before the revert" in check.message


def test_a_partly_measured_scenario_is_inconclusive_never_failed():
    # scenarios df107f49 / 4d2ea781: s1 recovered, then the client stopped, so s2 ran unmeasured and s3 was skipped
    from chaosgen.api.routes.verdict import _presented
    from chaosgen.evaluation.host_fault_verdict import scenario_verdict

    step = {"fault": "db_block", "unit": "backend-host"}
    row = {"plan": {"run_id": "fedcba9876543210", "name": "s7", "stages": [
        {"steps": [{**step, "run_id": PLAN["run_id"]}]}, {"steps": [{**step, "run_id": "1" * 16}]},
        {"steps": [{**step, "run_id": "2" * 16}]}]}}
    recovered = receipt(recovery={"recovered": True, "seconds": 90, "polls": [{"at": 15, "problems": ["frontend-nginx errors 100.0%"]}]})
    silent = receipt(run_id="1" * 16, recovery={"recovered": False, "seconds": 302, "polls": [SILENT] * 20},
                     preflight={"sample": {}, "problems": [], "samples": 1}, traffic_last_seen_s=None)
    report = scenario_verdict(row, {PLAN["run_id"]: recovered, "1" * 16: silent})
    meta = report.metadata
    assert (meta["run_outcome"], meta["resilience"], meta["client_stopped"]) == ("INCONCLUSIVE", "untested", True)
    assert meta["measured_steps"] == ["s1 recovered"]
    assert meta["inconclusive_reasons"][-1] == "the client stopped sending during s2"
    assert report.rationale.startswith("Part of the scenario gave no usable answer") and "Measured: s1 recovered." in report.rationale
    # the unmeasured check stays visible, but it is no answer, never a miss
    assert "Missed" not in report.rationale and any(c.id == "s2:fault_ran" and c.inconclusive for c in report.checks)
    # Analyze saw nothing, yet the client gave up: never "no effect observed"
    presented = _presented(report.model_copy(update={"metadata": {**meta, "effect": {"status": "none", "detail": "x"}}}))
    assert presented["presentation"]["status_label"] == "INCONCLUSIVE"

    # a measured step that really failed still fails the scenario, whatever else gave no answer
    collapsed = receipt(recovery={"recovered": False, "seconds": 302, "polls": [{"at": 15, "problems": ["frontend-nginx errors 100.0%"]}]})
    failed = scenario_verdict(row, {PLAN["run_id"]: collapsed, "1" * 16: silent})
    assert failed.metadata["run_outcome"] == "FAIL" and failed.metadata["resilience"] == "collapsed"


def test_a_window_that_closes_in_silence_is_not_measured_even_after_early_errors():
    # scenario ce6bff1e: nginx 100 % errors for 30 s after the revert, a clean request at +26 s, two healthy polls,
    # then the loader's p95 guard stopped it and the rest of the window was silent: not collapsed
    errors = {"at": 15, "error_share": {"backend-api": None, "frontend-nginx": 1.0}, "down_units": [],
              "problems": ["frontend-nginx errors 100.0%", "backend-api no traffic"]}
    healthy = {"at": 45, "error_share": {"backend-api": 0.0, "frontend-nginx": 0.0}, "down_units": [], "problems": []}
    polls = [errors, errors, healthy, healthy] + [{**SILENT, "at": 75 + 15 * i} for i in range(16)]
    stopped = receipt(recovery={"recovered": False, "seconds": 302, "polls": polls,
                                "access_logs": [{"access_log": "nginx-access", "first_clean_after_revert_s": 26}]},
                      preflight={"sample": {}, "problems": [], "samples": 1})
    report = verdict_from_receipt(stopped)
    assert (report.metadata["resilience"], report.metadata["run_outcome"]) == ("untested", "INCONCLUSIVE")
    message = next(c.message for c in report.checks if c.id == "client_stopped")
    assert "about 75s after the revert, before recovery was confirmed" in message
    assert "A clean request was seen 26s after the revert (access log)." in message

    # too little silence at the close to have confirmed a recovery: the errors before it still mean collapsed
    short = receipt(recovery={"recovered": False, "seconds": 302, "polls": [errors] * 17 + [SILENT] * 3})
    assert verdict_from_receipt(short).metadata["resilience"] == "collapsed"


def test_an_error_budget_abort_is_an_answer_even_when_the_recovery_after_it_went_unmeasured():
    # scenario f9102be4: db_block aborted on the error budget after 50 s, then the loader's p95 guard stopped it and the
    # recovery window closed silent. The claim failed during the fault; only the recovery has no answer.
    from chaosgen.evaluation.host_fault_verdict import scenario_verdict

    errors = {"at": 15, "error_share": {"backend-api": 1.0, "frontend-nginx": 1.0}, "down_units": [],
              "problems": ["backend-api errors 100.0%", "frontend-nginx errors 100.0%"]}
    aborted = receipt(outcome="aborted", abort_reason="error share over 5.0% for 30s: backend-api, frontend-nginx",
                      recovery={"recovered": False, "seconds": 311, "polls": [errors, errors] + [SILENT] * 17,
                                "access_logs": [{"access_log": "nginx-access", "first_clean_after_revert_s": 26}]},
                      preflight={"sample": {}, "problems": [], "samples": 1})
    report = verdict_from_receipt(aborted)
    meta = report.metadata
    assert (report.verdict.value, meta["run_outcome"], meta["resilience"]) == ("fail", "FAIL", "untested")
    checks = {c.id: c for c in report.checks}
    assert not checks["error_budget"].passed and not checks["error_budget"].inconclusive
    assert checks["recovered"].inconclusive and checks["recovered"].message.startswith("Recovery not measured")
    assert "client_stopped" in checks and meta["client_stopped"] is True and meta["recovery_not_measured"] is True
    assert "Missed: error_budget." in report.rationale and "recovered" not in report.rationale.split("Missed:")[1]

    step = {"fault": "db_block", "unit": "backend-host"}
    row = {"plan": {"run_id": "fedcba9876543210", "name": "s5", "stages": [
        {"steps": [{**step, "run_id": PLAN["run_id"]}]}, {"steps": [{**step, "run_id": "1" * 16}]}]}}
    scenario = scenario_verdict(row, {PLAN["run_id"]: aborted})
    assert (scenario.verdict.value, scenario.metadata["run_outcome"], scenario.metadata["resilience"]) == ("fail", "FAIL", "untested")
    assert "Missed: s1:error_budget." in scenario.rationale


def _load_revert(errors, by_class, kinds=None):
    return {"ok": True, "attempts": 1, "answer": {"reverted": True, "load": {
        "fault": "load_ramp", "dose_rps": 50, "errors": errors, "by_class": by_class,
        **({"error_kinds": kinds} if kinds is not None else {})}}}


def test_a_load_whose_own_requests_broke_the_budget_fails_without_an_abort():
    # S2 c50ed606 (2026-12-07): the breakdown came late in the ramp, so the abort clock ran out with the fault
    report = verdict_from_receipt(receipt(revert=_load_revert(1682, {"2xx": 8401, "5xx": 1138}, {"TimeoutError": 1682})))
    budget = next(c for c in report.checks if c.id == "error_budget")
    assert report.verdict.value == "fail" and not budget.passed and budget.observed == 25.13
    assert "2820 of 11221 failed" in budget.message


def test_a_load_within_budget_passes_and_429s_are_answers_not_failures():
    report = verdict_from_receipt(receipt(revert=_load_revert(1, {"2xx": 900, "4xx": 500, "5xx": 2}, {"TimeoutError": 1})))
    budget = next(c for c in report.checks if c.id == "error_budget")
    assert report.verdict.value == "pass" and budget.passed and budget.observed == 0.21


def test_unanswered_requests_without_a_timeout_are_reported_not_counted():
    # step test aa489d1f stage 2: 88 requests lost before nginx, which counted none of them; no error kinds recorded yet
    report = verdict_from_receipt(receipt(revert=_load_revert(88, {"2xx": 1099})))
    budget = next(c for c in report.checks if c.id == "error_budget")
    assert budget.passed and budget.observed == 0.0 and "88 more got no answer" in budget.message
    reset = verdict_from_receipt(receipt(revert=_load_revert(90, {"2xx": 910}, {"RemoteDisconnected": 90})))
    assert next(c for c in reset.checks if c.id == "error_budget").passed
