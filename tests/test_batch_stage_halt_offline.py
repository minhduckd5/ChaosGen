"""Two chained stages through the real run path (Arm -> approve -> run_experiment); only cluster calls are faked.

Closes the offline proof for chained batches: a HALT during stage 1 stops stage 2 before anything of it is
planned or injected, and a single-service stage gets its own verdict. No adapter, probe or cluster is contacted.
"""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from chaosgen.advisor import report_store
from chaosgen.api.app import create_app
from chaosgen.config.settings import ChaosGenSettings
from chaosgen.evaluation.expectation_verdict import ExpectationCheckResult, ExpectationVerdictReport
from chaosgen.orchestrator import ChaosOrchestrator
from chaosgen.schemas.scenarios import ExperimentVerdict
from chaosgen.storage.audit import TargetClusterContext
from chaosgen.ucal import capability
from chaosgen.ucal.translator import ActionPlan

OPERATOR = {"X-Operator-Name": "stage-halt-tester"}


def _step(name, target):
    return {"name": name, "target": {"type": "service", "name": target, "namespace": "default"},
            "steady_state_check": {"claim": f"{target} recovers", "abort_if": {"query": "q"},
                                   "expectations": [{"type": "prometheus_threshold", "op": ">=", "threshold": 1,
                                                     "query": f'kube_deployment_status_replicas_available{{deployment="{target}"}}'}]},
            "faults": [{"fault_type": "process_kill", "duration": "1s"}]}


TWO_STAGES = {"name": "two-chained", "gap_seconds": 0,
              "stages": [{"steps": [_step("stage1-cart", "cart")]}, {"steps": [_step("stage2-checkout", "checkout")]}]}


def _report(verdict):
    check = ExpectationCheckResult(id="ready", check_type="prometheus_threshold", passed=verdict == "pass", message=verdict)
    return ExpectationVerdictReport(claim="c", verdict=ExperimentVerdict(verdict), rationale=verdict, checks=[check])


@pytest.fixture
def lab(monkeypatch):
    def ready(experiments, **_):
        for exp in experiments:
            exp.readiness_state, exp.readiness_reasons = "ready", []
        return experiments
    monkeypatch.setattr(capability, "annotate_experiments_readiness", ready)

    orch = ChaosOrchestrator()
    settings = ChaosGenSettings()
    settings.inject.dry_run = False
    settings.inject.kubeconfig = None
    orch._cg_settings = settings
    orch.set_audit_context(actor="stage-halt-tester")
    orch._direct_run_block_reason = lambda experiment: None
    orch._claim_mesh_run = lambda: (False, None)
    orch.get_module = lambda name: None
    orch._audit_target_context = lambda: TargetClusterContext(
        kube_context="fake", kube_namespace="default", environment_hint="kubernetes")
    orch.validator.validate = lambda check: True
    orch._baseline_expectations_hold = lambda check: True
    orch._abort_condition_is_clear = lambda spec: True
    orch._start_dead_mans_switch = lambda: None
    orch.inject_gc = lambda: None

    seen = SimpleNamespace(translated=[], executed=[], rollbacks=[], halt_on=set(),
                           verdicts={"cart": "pass", "checkout": "pass"})
    orch.translator.translate = lambda exp: seen.translated.append(exp.name) or [ActionPlan("fake", "noop", {})]

    def execute(*args):
        name = orch.current_experiment.name
        seen.executed.append(name)
        if name in seen.halt_on:  # the operator presses HALT while this stage's fault is applied
            orch.request_cancellation("stage-halt-tester")
        return {"success": True}
    orch.execute_action = execute
    orch._rollback_manifests = lambda **kwargs: seen.rollbacks.append(orch.current_experiment.name) or "pass"
    monkeypatch.setattr("chaosgen.advisor.catalog_promoter.evaluate_acceptance_detailed",
                        lambda criteria, **kw: _report(seen.verdicts[criteria["expectations"][0]["query"].split('"')[1]]))
    orch._observed_effect = lambda since, exp=None: {
        "status": "observed", "detail": f"effect on {(exp or orch.current_experiment).target.name}"}
    monkeypatch.setattr(report_store, "save_verdict_report", lambda report, *a, **k: None)

    with TestClient(create_app(orchestrator=orch, mutating_lock=threading.Lock()), headers=OPERATOR) as client:
        client.seen = seen
        yield orch, client, seen


def _arm(client, batch=TWO_STAGES):
    content_id = client.post("/v1/batch/check", json=batch).json()["content_id"]
    assert client.post("/v1/batch/queue", json={"batch": batch, "expected_content_id": content_id}).status_code == 200
    client.seen.translated.clear()  # Check plans every step; count only what Arm plans
    return client.post("/v1/batch/arm", params={"content_id": content_id}).json()


def test_a_halt_during_stage_1_stops_stage_2_before_it_is_planned_or_injected(lab):
    orch, client, seen = lab
    seen.halt_on.add("stage1-cart")
    result = _arm(client)
    assert seen.translated == ["stage1-cart"] and seen.executed == ["stage1-cart"]
    assert seen.rollbacks and set(seen.rollbacks) == {"stage1-cart"}  # stage 1's fault was cleaned up
    assert result["stopped"] == "HALT during stage 1"
    assert (result["outcome"], result["not_run"]) == ("ABORTED", ["stage2-checkout"])
    assert [(s["stage"], s["name"], s["outcome"]) for s in result["stages"]] == [(1, "stage1-cart", "ABORTED")]
    assert [s["outcome"] for s in result["verdict"]["stages"]] == ["ABORTED", "NOT_RUN"]
    assert client.get("/v1/pending").json()["pending"] == []  # stage 2 was dropped, not left armed


def test_each_single_service_stage_is_judged_on_its_own(lab):
    orch, client, seen = lab
    result = _arm(client)
    assert seen.executed == ["stage1-cart", "stage2-checkout"]
    assert (result["outcome"], result["stopped"], result["not_run"]) == ("PASS", None, [])
    rows = [(s["stage"], s["target"], s["outcome"], s["effect"]) for s in result["stages"]]
    assert rows == [(1, "default/cart", "PASS", "effect on cart"), (2, "default/checkout", "PASS", "effect on checkout")]
    assert len({s["run_id"] for s in result["stages"]}) == 2
    services = {s["target"]: s["outcome"] for s in result["verdict"]["services"]}
    assert services == {"default/cart": "PASS", "default/checkout": "PASS"}


def test_a_failing_single_service_stage_1_fails_the_batch_and_never_injects_stage_2(lab):
    orch, client, seen = lab
    seen.verdicts["cart"] = "fail"
    result = _arm(client)
    assert seen.executed == ["stage1-cart"]
    assert (result["outcome"], result["stopped"], result["not_run"]) == ("FAIL", "stage 1 ended FAIL", ["stage2-checkout"])
