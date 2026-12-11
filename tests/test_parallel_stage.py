"""A parallel batch stage: one run injects every step, judges each, and cleans up together. All fakes."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from chaosgen.advisor import report_store
from chaosgen.config.settings import ChaosGenSettings
from chaosgen.evaluation.expectation_verdict import ExpectationCheckResult, ExpectationVerdictReport
from chaosgen.orchestrator import ChaosOrchestrator, _worst
from chaosgen.schemas.faults import ChaosExperiment
from chaosgen.schemas.scenarios import ExperimentVerdict
from chaosgen.storage.audit import TargetClusterContext
from chaosgen.ucal.translator import ActionPlan


def _step(name, target):
    return ChaosExperiment(name=name, target={"type": "service", "name": target, "namespace": "default"},
                           faults=[{"fault_type": "process_kill", "duration": "1s"}],
                           steady_state_check={"claim": f"{target} recovers", "abort_if": {"query": "q"},
                                               "expectations": [{"type": "prometheus_threshold", "query": target,
                                                                 "threshold": 1}]})


def _report(verdict):
    check = ExpectationCheckResult(id="ready", check_type="prometheus_threshold", passed=verdict == "pass", message=verdict)
    return ExpectationVerdictReport(claim="c", verdict=ExperimentVerdict(verdict), rationale=verdict, checks=[check])


@pytest.fixture
def run(monkeypatch):
    orch = ChaosOrchestrator()
    settings = ChaosGenSettings()
    settings.inject.dry_run = False
    settings.inject.kubeconfig = None
    orch._cg_settings = settings
    orch._direct_run_block_reason = lambda experiment: None
    orch._claim_mesh_run = lambda: (False, None)
    orch.get_module = lambda name: None
    orch._audit_target_context = lambda: TargetClusterContext(
        kube_context="fake", kube_namespace="default", environment_hint="kubernetes")
    translated = []
    orch.translator.translate = lambda exp: translated.append(exp.name) or [ActionPlan("fake", "noop", {})]
    orch.validator.validate = lambda check: True
    orch._baseline_expectations_hold = lambda check: True
    orch._abort_condition_is_clear = lambda spec: True
    orch._start_dead_mans_switch = lambda: None
    orch.inject_gc = lambda: None
    rollbacks = []
    orch._rollback_manifests = lambda **kwargs: rollbacks.append(1) or "pass"
    verdicts = {"cart": "pass", "checkout": "pass", "ads": "pass"}
    effects = {"cart": "observed", "checkout": "observed", "ads": "observed"}

    def evaluate(criteria, **kwargs):
        return _report(verdicts[criteria["expectations"][0]["query"]])
    monkeypatch.setattr("chaosgen.advisor.catalog_promoter.evaluate_acceptance_detailed", evaluate)
    orch._observed_effect = lambda since, exp=None: {
        "status": effects[(exp or orch.current_experiment).target.name], "detail": f"effect on {(exp or orch.current_experiment).target.name}"}
    executed = []
    orch.execute_action = lambda *args: executed.append(args) or {"success": True}
    monkeypatch.setattr(report_store, "save_verdict_report", lambda report, *a, **k: None)

    def start(peers):
        orch._parallel_peers = peers
        orch.claim_api_run()
        try:
            return orch.run_experiment(_step("primary", "cart"))
        finally:
            orch._parallel_peers = []
            orch.release_api_run()
    return orch, start, SimpleNamespace(translated=translated, executed=executed, rollbacks=rollbacks,
                                        verdicts=verdicts, effects=effects)


def test_every_step_is_injected_in_one_run_and_judged_on_its_own(run):
    orch, start, seen = run
    result = start([_step("peer-a", "checkout"), _step("peer-b", "ads")])
    assert seen.translated == ["primary", "peer-a", "peer-b"] and len(seen.executed) == 3
    assert result["outcome"] == "PASS" and len(seen.rollbacks) == 1  # one shared cleanup
    peers = orch.last_verdict_report.metadata["peers"]
    assert [(p["name"], p["outcome"], p["effect"]["detail"]) for p in peers] == [
        ("peer-a", "PASS", "effect on checkout"), ("peer-b", "PASS", "effect on ads")]
    assert "criteria" not in peers[0]


@pytest.mark.parametrize("change, outcome", [
    ({"verdicts": {"ads": "fail"}}, "FAIL"),
    ({"effects": {"checkout": "none"}}, "INCONCLUSIVE"),
])
def test_the_stage_is_only_as_good_as_its_worst_step(run, change, outcome):
    orch, start, seen = run
    for field, values in change.items():
        getattr(seen, field).update(values)
    result = start([_step("peer-a", "checkout"), _step("peer-b", "ads")])
    assert result["outcome"] == outcome


def test_a_peer_whose_baseline_fails_means_nothing_is_injected(run):
    orch, start, seen = run
    orch.validator.validate = lambda check: "checkout" not in str(check)
    result = start([_step("peer-a", "checkout")])
    assert result["outcome"] == "INCONCLUSIVE" and seen.executed == []


def test_the_abort_guard_watches_every_parallel_step(monkeypatch):
    orch = ChaosOrchestrator()
    orch.current_experiment = _step("primary", "cart")
    orch._parallel_peers = [_step("peer-a", "checkout")]
    monkeypatch.setattr("chaosgen.safety.abort_guard.AbortGuard.tripped", lambda self: False)
    started = []
    monkeypatch.setattr("chaosgen.orchestrator.DeadMansSwitch", lambda **kw: SimpleNamespace(
        start=lambda: started.append(kw), **kw))
    orch.validator.validate = lambda check: "checkout" not in str(check)
    orch._start_dead_mans_switch()
    assert started and started[0]["check_fn"]() is False  # the peer's check failing trips the guard


def test_worst_outcome_order():
    assert _worst(["PASS", "INCONCLUSIVE", "PASS"]) == "INCONCLUSIVE"
    assert _worst(["PASS", "FAIL", "INCONCLUSIVE"]) == "FAIL"
    assert _worst(["ABORTED", "FAIL"]) == "ABORTED"
    assert _worst([None, "PASS"]) == "PASS"


def test_stage_targets_are_not_another_deployment_for_each_other():
    from chaosgen.api.routes.settings import _others_unready_query
    from chaosgen.safety.abort_guard import excluding_stage_targets

    spec = {"query": _others_unready_query("default", "cart"), "op": ">", "threshold": 0}
    query = excluding_stage_targets(spec, ["cart", "check.out"])["query"]
    assert query.count(r'deployment!~"cart|check\\.out"') == 2 and 'deployment!="' not in query
    assert excluding_stage_targets(spec, ["cart"])["query"].count('deployment!~"cart"') == 2
    custom = {"query": 'up{job="x"}'}
    assert excluding_stage_targets(custom, ["cart", "ads"]) is custom


def test_the_abort_guard_of_a_parallel_stage_ignores_its_own_targets(monkeypatch):
    from chaosgen.api.routes.settings import _others_unready_query

    orch = ChaosOrchestrator()
    orch.current_experiment, orch._parallel_peers = _step("primary", "cart"), [_step("peer-a", "checkout")]
    for step in (orch.current_experiment, *orch._parallel_peers):
        step.steady_state_check["abort_if"] = {"url": "http://p", "query": _others_unready_query("default", step.target.name),
                                               "op": ">", "threshold": 0, "for_seconds": 5}
    queries = []
    monkeypatch.setattr("chaosgen.orchestrator.DeadMansSwitch", lambda **kw: SimpleNamespace(start=lambda: None, **kw))
    monkeypatch.setattr("chaosgen.safety.abort_guard.AbortGuard.tripped", lambda self: queries.append(self.spec["query"]))
    orch.validator.validate = lambda check: True
    orch._start_dead_mans_switch()
    assert orch.dead_mans_switch.check_fn() is True
    assert len(queries) == 2 and all('deployment!~"cart|checkout"' in q or 'deployment!~"checkout|cart"' in q
                                     for q in queries)


def test_a_step_the_backend_refuses_to_plan_is_blocked_not_partial(run):
    orch, start, seen = run

    def refuse(exp):
        raise ValueError("container_kill needs Chaos Mesh; deleting the pod is a different fault")
    orch.translator.translate = refuse
    result = start([])
    assert result["outcome"] == "BLOCKED" and seen.executed == []


def test_every_steps_checks_are_measured_at_the_same_time(run, monkeypatch):
    """Each live check waits for a fresh scrape; one after another, a 3-step stage waited three times."""
    orch, start, seen = run
    meeting = threading.Barrier(3, timeout=5)  # main + 2 peers must all be inside a check together
    threads = set()

    def evaluate(criteria, **kwargs):
        threads.add(threading.current_thread().name)
        meeting.wait()  # breaks, and the run turns INCONCLUSIVE, if the checks run in turn
        return _report(seen.verdicts[criteria["expectations"][0]["query"]])
    monkeypatch.setattr("chaosgen.advisor.catalog_promoter.evaluate_acceptance_detailed", evaluate)

    result = start([_step("peer-a", "checkout"), _step("peer-b", "ads")])
    assert result["outcome"] == "PASS"  # both phases met: hypothesis while applied, recovery after cleanup
    assert sum(name.startswith("peer-verify") for name in threads) >= 2
    peers = orch.last_verdict_report.metadata["peers"]
    assert [(p["name"], p["outcome"], p["recovery"]) for p in peers] == [("peer-a", "PASS", "pass"), ("peer-b", "PASS", "pass")]


def test_the_main_step_keeps_its_own_outcome_when_a_peer_is_worse(run):
    orch, start, seen = run
    seen.effects["checkout"] = "none"  # peer-a's fault showed no effect: INCONCLUSIVE
    result = start([_step("peer-a", "checkout"), _step("peer-b", "ads")])
    meta = orch.last_verdict_report.metadata
    assert result["outcome"] == "INCONCLUSIVE" and meta["run_outcome"] == "INCONCLUSIVE"
    assert meta["main_outcome"] == "PASS"  # the main step itself passed
    assert {p["name"]: p["outcome"] for p in meta["peers"]} == {"peer-a": "INCONCLUSIVE", "peer-b": "PASS"}


def test_an_inconclusive_parallel_stage_names_the_step_that_made_it_so(run):
    orch, start, seen = run
    seen.effects["checkout"] = "none"
    start([_step("peer-a", "checkout"), _step("peer-b", "ads")])
    report = orch.last_verdict_report
    assert report.metadata["inconclusive_reasons"] == [
        "parallel step peer-a on default/checkout was INCONCLUSIVE (effect on checkout)"]
    assert report.rationale.endswith("; run inconclusive: parallel step peer-a on default/checkout was INCONCLUSIVE "
                                     "(effect on checkout)")
    assert "cleanup/recovery" not in report.rationale  # cleanup and recovery passed


def test_the_main_steps_own_missing_effect_is_named_too(run):
    orch, start, seen = run
    seen.effects["cart"] = "none"
    start([_step("peer-a", "checkout")])
    assert orch.last_verdict_report.metadata["inconclusive_reasons"] == [
        "the fault had no visible effect (effect on cart)"]


class _FakeClock:
    """The watch window passes instantly: sleep advances the monotonic clock."""

    def __init__(self):
        import time as real
        self._real, self.now = real, 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def time(self):
        return self._real.time()


def _kill(name, target, **fault):
    step = _step(name, target)
    step.faults = [type(step.faults[0]).model_validate({"fault_type": "process_kill", "duration": "30s", **fault})]
    return step


def test_a_repeated_kill_is_applied_again_every_interval_of_the_window(run, monkeypatch):
    import chaosgen.orchestrator as module

    orch, start, seen = run
    monkeypatch.setattr(module, "time", _FakeClock())
    audited = []
    orch._audit_emit = lambda event, **fields: audited.append((event, fields.get("notes")))
    orch.claim_api_run()
    try:
        orch.run_experiment(_kill("kill", "cart", repeat_every="10s"))
    finally:
        orch.release_api_run()
    assert len(seen.executed) == 3  # at 0 s, 10 s and 20 s of the 30 s window
    assert orch._kill_counts == {"kill": 3}
    assert ("inject_finished", "kill: 3 kill(s)") in audited


def test_a_kill_without_repeat_happens_once_and_pod_failure_never_repeats(run, monkeypatch):
    import chaosgen.orchestrator as module

    orch, start, seen = run
    monkeypatch.setattr(module, "time", _FakeClock())
    orch.claim_api_run()
    try:
        orch.run_experiment(_kill("once", "cart"))
    finally:
        orch.release_api_run()
    assert len(seen.executed) == 1 and orch._kill_counts == {}
    failure = _step("down", "cart")
    failure.faults = [type(failure.faults[0]).model_validate(
        {"fault_type": "pod_failure", "duration": "30s", "repeat_every": "10s"})]  # bypassing Check
    orch.claim_api_run()
    try:
        orch.run_experiment(failure)
    finally:
        orch.release_api_run()
    assert len(seen.executed) == 2  # one more apply, no repeats


def test_a_failed_repeat_stops_the_run_as_an_error_and_rolls_back(run, monkeypatch):
    import chaosgen.orchestrator as module

    orch, start, seen = run
    monkeypatch.setattr(module, "time", _FakeClock())
    answers = iter([{"success": True}, {"success": False, "error": "admission denied"}])
    orch.execute_action = lambda *args: seen.executed.append(args) or next(answers)
    orch.claim_api_run()
    try:
        orch.run_experiment(_kill("kill", "cart", repeat_every="10s"))
    finally:
        orch.release_api_run()
    assert orch.last_outcome == "ERROR"
    assert orch._inject_failure["error"] == "repeat kill 2 failed: admission denied"
    assert seen.rollbacks  # everything applied so far is cleaned up


def test_the_effect_names_the_pods_chaos_mesh_confirmed_it_killed(monkeypatch):
    import chaosgen.config.telemetry_endpoints as endpoints
    import chaosgen.evaluation.observed_effect as observed

    monkeypatch.setattr(endpoints, "resolve_prometheus_url", lambda *a: "http://prometheus.invalid")
    monkeypatch.setattr(observed, "measure_effect", lambda *a, **k: {"status": "observed", "detail": "the pod was replaced"})
    orch = ChaosOrchestrator()
    orch._cg_settings = ChaosGenSettings()
    orch._cg_settings.inject.dry_run = False
    kill = _kill("kill", "cart", repeat_every="10s")
    orch._confirmed_pods = {"kill": ["default/cart-abc12-xyz34", "default/cart-def56-uvw78", "default/cart-abc12-xyz34"]}
    orch._kill_counts = {"kill": 3}
    assert orch._observed_effect(0.0, kill)["detail"] == (
        "Chaos Mesh killed default/cart-abc12-xyz34, default/cart-def56-uvw78 (3 times); the pod was replaced")
    orch._kill_counts = {}
    orch._confirmed_pods = {"kill": ["default/cart-abc12-xyz34"]}
    assert orch._observed_effect(0.0, kill)["detail"] == "Chaos Mesh killed default/cart-abc12-xyz34; the pod was replaced"


def test_a_container_kill_names_the_container_not_the_whole_pod(monkeypatch):
    import chaosgen.config.telemetry_endpoints as endpoints
    import chaosgen.evaluation.observed_effect as observed

    monkeypatch.setattr(endpoints, "resolve_prometheus_url", lambda *a: "http://prometheus.invalid")
    monkeypatch.setattr(observed, "measure_effect", lambda *a, **k: {"status": "observed",
                                                                    "detail": "container restarts rose from 5 to 6"})
    orch = ChaosOrchestrator()
    orch._cg_settings = ChaosGenSettings()
    orch._cg_settings.inject.dry_run = False
    step = _kill("ck", "email", fault_type="container_kill", container_names=["server"])
    orch._confirmed_pods, orch._kill_counts = {"ck": ["default/email-77f99-84hs5"]}, {}
    assert orch._observed_effect(0.0, step)["detail"] == (
        "Chaos Mesh killed container server in default/email-77f99-84hs5; container restarts rose from 5 to 6")
