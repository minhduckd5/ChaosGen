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


def test_a_failed_recovery_check_is_collapsed_without_analyze():
    assert bv.resilience(verdict(outcome="FAIL", recovery="fail"), None)["class"] == "collapsed"


@pytest.mark.parametrize("outcome", ["ABORTED", "BLOCKED", "ERROR"])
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
    assert meta["resilience"] == "recovered" and "frontend error_rate" in meta["resilience_reason"]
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
    assert last["resilience"] == "recovered" and "frontend error_rate" in last["resilience_reason"]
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
