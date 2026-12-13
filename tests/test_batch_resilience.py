"""Survive / recover / collapse for Kubernetes batches and Chaos Mesh runs (Track B gap, 2026-12-04)."""
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from chaosgen.evaluation import batch_verdict as bv

RUN = "e36572bc-c88d-4f48-beb0-d8b8c42e8ec4"
CONTENT = "a" * 64


def verdict(outcome="PASS", recovery="pass", run_id=RUN):
    return {"batch": "b", "content_id": CONTENT, "outcome": outcome, "headline": "h", "stopped": None,
            "stages": [{"stage": 1, "mode": "chain", "outcome": outcome, "steps": [
                {"step": 1, "name": "b-s1", "target": "default/productcatalogservice", "run_id": run_id,
                 "outcome": outcome, "effect": None, "recovery": recovery, "cleanup": "pass", "reason": None}]}],
            "services": []}


WINDOW = {"observation_start": 600, "observation_minutes": 10, "baseline_end": 600}


def effect(*impact):
    return {"status": "observed" if impact else "none", "window": WINDOW, "impact_windows": list(impact)}


def impact(first, last):
    return {"service": "frontend", "signal": "error_rate", "first_minute_end": first, "last_minute_end": last, "peak": 0.67}


def test_no_user_impact_is_resilient():
    assert bv.resilience(verdict(), effect())["class"] == "resilient"


def test_impact_that_ends_inside_the_window_is_recovered_like_track_b():
    rating = bv.resilience(verdict(), effect(impact(720, 780)))
    assert rating["class"] == "recovered" and "2 impact minute(s)" in rating["reason"]


def test_impact_still_running_when_the_window_closes_is_collapsed():
    assert bv.resilience(verdict(), effect(impact(720, 1200)))["class"] == "collapsed"


def test_a_collapse_says_how_big_the_impact_was_against_normal_and_when_it_began():
    # S1 two-stage, run 06f7588a (2026-12-06): "collapsed" came from a 0.24 s warm-up tail at the window edge, and the
    # reason named only the signal, so the operator could not tell a tail from users still failing
    window = {"observation_start": 0, "observation_minutes": 18, "baseline_end": 0}
    tail = {"service": "frontend-nginx", "signal": "latency_p95", "first_minute_end": 960, "last_minute_end": 1080,
            "minutes": 3, "peak": 0.2425, "baseline_p95": 0.041, "material_limit": 0.0615}
    errors = {"service": "frontend-nginx", "signal": "error_rate", "first_minute_end": 120, "last_minute_end": 240,
              "minutes": 3, "peak": 0.0444, "baseline_p95": 0.0, "material_limit": 1 / 6}
    faults = [{"name": "vm_stop on backend-jvm", "start": 76, "end": 170, "closed": True},
              {"name": "vm_stop on backend-jvm", "start": 488, "end": 580, "closed": True}]
    reason = bv.impact_class({"status": "observed", "window": window, "impact_windows": [tail, errors],
                              "faults": faults})["reason"]
    rating = bv.impact_class({"status": "observed", "window": window, "impact_windows": [tail, errors], "faults": faults})
    assert rating["summary"] == "Users were still affected when the run window closed at 00:18 UTC (frontend-nginx latency p95)."
    assert reason.startswith("Users were still affected when the run window closed at 00:18 UTC: "
                             "frontend-nginx latency p95 00:15–00:18 UTC (3 min), peak 242 ms"
                             ", 5.9x the normal 41 ms, counted as impact above 62 ms, "
                             "began about 5 min after vm_stop on backend-jvm ended (00:09).")
    # earlier windows follow, in time order; a zero normal gets no ratio; errors read per minute and per second
    assert reason.endswith("Earlier, and ended inside the window: frontend-nginx error rate 00:01–00:04 UTC (3 min), "
                           "peak 2.7/min (0.0444/s), normal 0/min (0/s), counted as impact above 10/min (0.167/s), "
                           "during vm_stop on backend-jvm (00:01–00:02).")


def test_a_recovery_lists_every_window_and_old_run_windows_without_the_bar_still_read():
    window = {"observation_start": 0, "observation_minutes": 10, "baseline_end": 0}
    old = {"service": "frontend", "signal": "latency_p95", "first_minute_end": 120, "last_minute_end": 180, "peak": 1.5}
    rating = bv.impact_class({"status": "observed", "window": window, "impact_windows": [old]})
    assert rating == {"class": "recovered", "reason": "Users were affected (2 impact minute(s)) and it ended before the "
                      "run window closed at 00:10 UTC: frontend latency p95 00:01–00:03 UTC (2 min), peak 1.50 s.",
                      "summary": "Users were affected (2 impact minute(s)) and it ended before the run window closed at "
                      "00:10 UTC."}


def test_a_failed_recovery_check_is_collapsed_without_analyze():
    assert bv.resilience(verdict(outcome="FAIL", recovery="fail"), None)["class"] == "collapsed"


@pytest.mark.parametrize("outcome", ["ABORTED", "BLOCKED", "ERROR", "INCONCLUSIVE"])
def test_a_batch_that_did_not_run_to_an_answer_is_untested(outcome):
    assert bv.resilience(verdict(outcome=outcome), effect())["class"] == "untested"
    assert bv.resilience(verdict(run_id=None), effect())["class"] == "untested"


@pytest.mark.parametrize("status", ["pending", "not_measured", "not_applicable"])
def test_without_run_window_evidence_it_is_not_judged(status):
    rating = bv.resilience(verdict(), {"status": status, "detail": "why"})
    assert rating["class"] == "not_judged" and rating["reason"].endswith("why")


def test_span_window_and_targets_come_from_the_audited_runs():
    runs = [{"run_id": RUN, "start": 1000, "end": 1078, "closed": True, "infra_id": "connect-kubernetes:k1"},
            {"run_id": "other", "start": 5, "end": 9, "closed": True, "infra_id": None}]
    span = bv.run_span(verdict(), runs)
    assert span == {"start": 1000, "end": 1078, "closed": True, "infra_ids": ["connect-kubernetes:k1"]}
    assert bv.effect_window(span) == {"observation_start": 900, "observation_minutes": 8, "baseline_end": 900}
    assert bv.targets(verdict()) == ["productcatalogservice"]
    assert bv.run_span(verdict(), runs[1:]) is None


def test_fault_spans_give_each_step_that_ran_its_audited_start_and_stop():
    runs = [{"run_id": RUN, "start": 1000, "end": 1078, "closed": False, "infra_id": None}]
    assert bv.fault_spans(verdict(), runs) == [
        {"name": "b-s1", "target": "default/productcatalogservice", "start": 1000, "end": 1078, "closed": False}]
    assert bv.fault_spans(verdict(), []) == []  # no audit record: no lane, never an invented one
    assert bv.fault_spans(verdict(run_id=None), runs) == []


# --- routes: analyzed once over the settled window, cached, never live in tests ---

@pytest.fixture
def routes(tmp_path, monkeypatch):
    from chaosgen.advisor import report_store
    from chaosgen.api.routes import batch, telemetry, verdict as verdict_route

    monkeypatch.setattr(report_store, "LAST_VERDICT_FILE", tmp_path / "last_verdict.json")
    monkeypatch.setattr(telemetry, "_audited_experiments", lambda profile_id=None: [
        {"run_id": RUN, "start": 1000, "end": 1078, "closed": True, "infra_id": "connect-kubernetes:k1"}])
    monkeypatch.setattr(telemetry, "_boutique_linked_profiles", lambda: [type("P", (), {"profile_id": "k1"})()])
    calls = []

    async def analyze(minutes, hours, start, inspect, baseline_end):
        calls.append((minutes, hours, start, inspect, baseline_end))
        if minutes == 120:  # the clean-baseline check of the 2 h before the run: no impact of its own
            return {"report": {"user_impact": {"windows": []}}}
        return {"report": {"user_impact": {"windows": [impact(960, 1080)]}, "eligible_ranking": [], "services": []}}
    monkeypatch.setattr(telemetry, "_analyze_boutique_live", analyze)
    app = FastAPI()
    app.include_router(batch.router)
    app.include_router(verdict_route.router)
    return TestClient(app), calls, tmp_path


def test_batch_verdict_route_rates_the_batch_once_and_caches_the_analyze(routes):
    from chaosgen.advisor.report_store import save_batch_verdict

    client, calls, _ = routes
    save_batch_verdict(verdict())
    body = client.get(f"/v1/batch/verdict/{CONTENT}").json()
    assert calls == [(120, 2, -6300, False, -6300), (8, 2, 900, False, 900)]
    assert body["resilience"]["class"] == "recovered" and body["outcome"] == "PASS"
    assert client.get("/v1/batch/verdict").json()["resilience"]["class"] == "recovered"
    assert len(calls) == 2


def test_a_run_read_before_keeps_its_cached_evidence_and_is_not_analyzed_again(routes):
    # 2026-12-11: new run windows keep traffic and target restarts under a new cache key; an earlier window must not
    # be analyzed again, so a run rated before keeps the evidence and class it had
    import hashlib

    from chaosgen.advisor.report_store import batch_verdict_path, save_batch_verdict

    client, calls, _ = routes
    save_batch_verdict(verdict())
    parts = [CONTENT, [RUN], "clean-baseline"]
    earlier = batch_verdict_path(CONTENT).with_name(
        f"effect-{hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:16]}.json")
    earlier.parent.mkdir(parents=True, exist_ok=True)
    earlier.write_text(json.dumps(effect()), encoding="utf-8")
    assert client.get(f"/v1/batch/verdict/{CONTENT}").json()["resilience"]["class"] == "resilient"
    assert calls == []


def test_batch_on_another_system_is_not_judged_and_not_analyzed(routes, monkeypatch):
    from chaosgen.advisor.report_store import save_batch_verdict
    from chaosgen.api.routes import telemetry

    client, calls, _ = routes
    monkeypatch.setattr(telemetry, "_boutique_linked_profiles", lambda: [])
    save_batch_verdict(verdict())
    body = client.get(f"/v1/batch/verdict/{CONTENT}").json()
    assert body["resilience"]["class"] == "not_judged" and calls == []


def test_run_verdict_of_a_chaos_mesh_run_gets_a_resilience_class_and_run_window(routes):
    from chaosgen.advisor.report_store import save_verdict_report
    from chaosgen.evaluation.expectation_verdict import ExpectationVerdictReport

    client, calls, _ = routes
    save_verdict_report(ExpectationVerdictReport(
        claim="c", verdict="pass", rationale="r", checks=[], experiment_name="b-s1",
        metadata={"run_id": RUN, "run_outcome": "PASS", "recovery_status": "pass", "cleanup_status": "pass",
                  "effect": {"status": "observed", "detail": "Chaos Mesh killed default/productcatalogservice-x"}}))
    meta = client.get(f"/v1/verdict/run/{RUN}").json()["metadata"]
    assert meta["resilience"] == "recovered" and "frontend error rate" in meta["resilience_reason"]
    assert meta["effect"]["detail"].startswith("Chaos Mesh killed")  # the injection effect is untouched
    assert meta["run_window"]["window"] == {"observation_start": 900, "observation_minutes": 8, "baseline_end": 900}
    assert meta["run_window"]["faults"] == [
        {"name": "b-s1", "target": None, "start": 1000, "end": 1078, "closed": True}]  # the timeline's fault lane
    assert calls == [(120, 2, -6300, False, -6300), (8, 2, 900, False, 900)]
    stored = json.loads((routes[2] / "verdicts" / f"{RUN}.json").read_text(encoding="utf-8"))
    assert "resilience" not in stored["metadata"]  # rated on read, never written into the saved verdict


def test_latest_verdict_is_rated_like_the_run_verdict(routes):
    """The Verdict page's "latest saved verdict" and the batch view must agree on one run (was: NOT RATED vs RECOVERED)."""
    from chaosgen.advisor.report_store import save_verdict_report
    from chaosgen.evaluation.expectation_verdict import ExpectationVerdictReport

    client, calls, tmp_path = routes
    save_verdict_report(ExpectationVerdictReport(
        claim="c", verdict="pass", rationale="r", checks=[], experiment_name="b-s1",
        metadata={"run_id": RUN, "run_outcome": "PASS", "recovery_status": "pass", "cleanup_status": "pass"}))
    last = client.get("/v1/verdict/last").json()["metadata"]
    assert last["resilience"] == "recovered" and "frontend error rate" in last["resilience_reason"]
    assert last["run_window"]["window"] == {"observation_start": 900, "observation_minutes": 8, "baseline_end": 900}
    assert client.get(f"/v1/verdict/run/{RUN}").json()["metadata"]["resilience"] == "recovered"
    assert len(calls) == 2  # one cached Analyze (and its baseline check) serves both views
    assert "resilience" not in json.loads((tmp_path / "last_verdict.json").read_text(encoding="utf-8"))["metadata"]


def test_latest_verdict_without_a_kubernetes_run_id_is_left_unrated(routes):
    from chaosgen.advisor.report_store import save_verdict_report
    from chaosgen.evaluation.expectation_verdict import ExpectationVerdictReport

    client, calls, _ = routes
    save_verdict_report(ExpectationVerdictReport(
        claim="c", verdict="pass", rationale="r", checks=[], experiment_name="legacy", metadata={}))
    last = client.get("/v1/verdict/last").json()["metadata"]
    assert "resilience" not in last and "resilience_pending" not in last and calls == []


def _traffic(status, **ratios):
    return {"status": status, "ratios": ratios}


def test_traffic_against_the_baseline_is_shown_but_never_rated():
    # monolith CPU runs c90abd5c0f32 / c792d81e60ce (2026-12-11): 0.42x only because the baseline was class hours
    fell = _traffic("different", gateway=0.42)
    assert bv.resilience(verdict(), dict(effect(), traffic=fell))["class"] == "resilient"
    assert bv.resilience(verdict(), dict(effect(impact(720, 780)), traffic=fell))["class"] == "recovered"


RESTART = [{"unit": "application", "signal": "pod_lifecycle", "minute_end": 1797002280}]


def test_a_target_that_crashed_unseen_under_a_fault_that_does_not_restart_it_is_untested():
    # school monolith 8ab966a46042 (2026-12-11): OOM-killed under memory stress, traffic 0.8x (comparable), no impact
    quiet = dict(effect(), traffic=_traffic("comparable", gateway=0.82), target_restarts=RESTART, restart_planned=False)
    rating = bv.resilience(verdict(), quiet)
    assert rating["class"] == "untested"
    assert "application (pod lifecycle, 15:17 UTC)" in rating["reason"] and "crashed" in rating["reason"]


def test_a_planned_restart_an_unknown_batch_or_seen_impact_keep_their_class():
    planned = dict(effect(), target_restarts=RESTART, restart_planned=True)  # a pod kill restarts its target by design
    assert bv.resilience(verdict(), planned)["class"] == "resilient"
    assert bv.resilience(verdict(), dict(effect(), target_restarts=RESTART))["class"] == "resilient"  # faults unknown
    seen = dict(effect(impact(720, 780)), target_restarts=RESTART, restart_planned=False)
    assert bv.resilience(verdict(), seen)["class"] == "recovered"


def test_the_fault_types_that_restart_their_target_on_purpose():
    assert {"pod_failure", "container_kill", "process_kill"} <= bv.RESTARTING_FAULTS
    assert not {"resource_exhaustion", "network_latency", "packet_loss"} & bv.RESTARTING_FAULTS


def test_restart_planned_reads_the_approved_batch_and_stays_unknown_without_it(monkeypatch):
    from chaosgen.advisor import report_store
    from chaosgen.api.routes import batch as batch_routes

    def step(kind):
        return {"faults": [{"fault_type": kind}]}

    saved = {"q1": {"stages": [{"steps": [step("resource_exhaustion")]}]},
             "q2": {"stages": [{"steps": [step("network_latency")]}, {"steps": [step("pod_failure")]}]}}

    def load(queue_id, part):
        if queue_id not in saved:
            raise FileNotFoundError(queue_id)
        return saved[queue_id]
    monkeypatch.setattr(report_store, "load_batch_run", load)
    assert batch_routes._restart_planned({"queue_id": "q1"}) is False
    assert batch_routes._restart_planned({"queue_id": "q2"}) is True
    assert batch_routes._restart_planned({"queue_id": "q3"}) is None and batch_routes._restart_planned({}) is None


def test_a_step_of_a_batch_is_rated_as_its_batch_on_the_run_verdict(routes, monkeypatch):
    """Modulith OOM run d8298eb0207c (2026-12-12): its batch read untested (a crash nobody saw), while the same step
    opened on the Verdict page was rated alone, without the batch's faults, and read survived."""
    from chaosgen.advisor.report_store import save_batch_run_request, save_batch_verdict, save_verdict_report
    from chaosgen.api.routes import telemetry
    from chaosgen.evaluation.expectation_verdict import ExpectationVerdictReport

    client, calls, _ = routes
    restart = {"unit": "productcatalogservice", "signal": "pod_lifecycle", "minute_end": 1080}

    async def analyze(minutes, hours, start, inspect, baseline_end):
        calls.append(minutes)
        return {"report": {"user_impact": {"windows": []}, "eligible_ranking": [], "services": []}}
    monkeypatch.setattr(telemetry, "_analyze_boutique_live", analyze)
    monkeypatch.setattr("chaosgen.evaluation.host_fault_verdict.summarize_effect",
                        lambda report, window, targets: {"status": "none", "window": window, "impact_windows": [],
                                                         "target_restarts": [restart]})
    save_batch_run_request("0123456789ab", {"stages": [{"steps": [{"faults": [{"fault_type": "memory_stress"}]}]}]})
    save_batch_verdict({**verdict(), "queue_id": "0123456789ab", "finished_at": "2026-12-12T16:30:00Z"})
    save_verdict_report(ExpectationVerdictReport(
        claim="c", verdict="pass", rationale="r", checks=[], experiment_name="b-s1",
        metadata={"run_id": RUN, "run_outcome": "PASS", "recovery_status": "pass", "cleanup_status": "pass"}))
    batch = client.get(f"/v1/batch/verdict/{CONTENT}").json()["resilience"]
    meta = client.get(f"/v1/verdict/run/{RUN}").json()["metadata"]
    assert batch["class"] == meta["resilience"] == "untested"
    assert meta["resilience_reason"].startswith("The target restarted during a fault that does not restart it")
    assert len(calls) == 2  # the step reuses the batch's cached window: no second Analyze


def test_a_failed_recovery_keeps_its_class_and_still_shows_its_run_window(routes):
    """School pod-failure run 878289919e5d (2026-12-12): FAIL on a failed recovery check. The class comes from the
    steps, but the run window is evidence too, as on Bare Metal; it was never read, so the page had no timeline."""
    from chaosgen.advisor.report_store import save_batch_verdict, save_verdict_report
    from chaosgen.evaluation.expectation_verdict import ExpectationVerdictReport

    client, calls, _ = routes
    save_batch_verdict({**verdict(outcome="FAIL", recovery="fail"), "queue_id": "0123456789ab"})
    body = client.get(f"/v1/batch/verdict/{CONTENT}").json()["resilience"]
    assert body["class"] == "collapsed" and body["reason"].endswith("failed the recovery check.")
    assert body["effect"]["window"] == {"observation_start": 900, "observation_minutes": 8, "baseline_end": 900}
    save_verdict_report(ExpectationVerdictReport(
        claim="c", verdict="fail", rationale="r", checks=[], experiment_name="b-s1",
        metadata={"run_id": RUN, "run_outcome": "FAIL", "recovery_status": "fail", "cleanup_status": "pass"}))
    meta = client.get(f"/v1/verdict/run/{RUN}").json()["metadata"]
    assert meta["resilience"] == "collapsed" and meta["run_window"]["impact_windows"]
    assert len(calls) == 2  # one cached Analyze serves both views


def test_a_run_with_no_answer_reads_no_window(routes):
    from chaosgen.advisor.report_store import save_batch_verdict

    client, calls, _ = routes
    save_batch_verdict(verdict(outcome="ABORTED"))
    body = client.get(f"/v1/batch/verdict/{CONTENT}").json()["resilience"]
    assert body["class"] == "untested" and body["effect"] is None and calls == []
