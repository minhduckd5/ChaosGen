"""HALT, automatic abort and the disabled memory dose. Executors, clock and Prometheus are fakes."""

import threading
import time
from types import SimpleNamespace

import pytest

from chaosgen.advisor import report_store
from chaosgen.advisor.manifest_writer import ManifestWriter
from chaosgen.advisor.scenario_catalog import ScenarioCatalog
from chaosgen.api.routes.settings import _others_unready_query
from chaosgen.config.settings import ChaosGenSettings
from chaosgen.orchestrator import ChaosOrchestrator
from chaosgen.safety import abort_guard
from chaosgen.schemas.faults import ChaosExperiment
from chaosgen.storage.audit import TargetClusterContext
from chaosgen.ucal.capability import annotate_experiments_readiness
from chaosgen.ucal.translator import ActionPlan

SPEC = {"url": "http://prometheus.invalid", "query": "unready", "op": ">", "threshold": 0, "for_seconds": 5}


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
    orch.translator.translate = lambda experiment: [ActionPlan("fake", "noop", {})]
    orch.validator.validate = lambda check: True
    orch._baseline_expectations_hold = lambda check: True
    orch.inject_gc = lambda: None
    orch._rollback_manifests = lambda **kwargs: "pass"
    monkeypatch.setattr("chaosgen.advisor.catalog_promoter.evaluate_acceptance_detailed",
                        lambda *a, **k: SimpleNamespace(verdict=SimpleNamespace(value="pass")))
    injected = threading.Event()
    events, saved = [], []

    def execute(*args):
        injected.set()
        return {"success": True}

    orch.execute_action = execute
    orch._audit_emit = lambda event, *a, **kwargs: events.append((event, kwargs.get("outcome")))
    monkeypatch.setattr(report_store, "save_verdict_report", lambda report, *a, **k: saved.append(report))
    orch.claim_api_run()

    def start(check=None):
        experiment = ChaosExperiment(
            name="abort", target={"type": "service", "name": "cart", "namespace": "default"},
            faults=[{"fault_type": "process_kill", "duration": "30s"}],
            steady_state_check={"claim": "cart recovers", "expectations": [
                {"type": "prometheus_threshold", "query": "ready", "threshold": 1}], **(check or {})})
        result = {}
        thread = threading.Thread(target=lambda: result.update(orch.run_experiment(experiment)), daemon=True)
        thread.start()
        return thread, result

    return orch, start, injected, events, saved


def _assert_recorded_as_aborted(orch, result, events, saved):
    assert (result["outcome"], orch.state) == ("ABORTED", "idle")
    finished = [outcome for event, outcome in events if event == "inject_finished"]
    assert finished == ["aborted"]
    assert saved[-1].stakeholder_status_label() == "ABORTED"
    assert "not tested" in saved[-1].stakeholder_headline()


def test_halt_ends_the_wait_and_is_never_recorded_as_success(run):
    orch, start, injected, events, saved = run
    thread, result = start()
    assert injected.wait(5)
    orch.request_cancellation(actor="operator")
    orch.halt_active_experiment()
    thread.join(5)
    assert not thread.is_alive(), "HALT must not wait out the 30 s fault"
    _assert_recorded_as_aborted(orch, result, events, saved)
    assert [event for event, _ in events].count("rollback") == 1


def test_halt_accepted_before_its_rollback_still_cleans_up(run):
    orch, start, injected, events, saved = run
    thread, result = start()
    assert injected.wait(5)
    orch.request_cancellation(actor="operator")  # the lock-free half of POST /v1/halt
    thread.join(8)
    assert not thread.is_alive()
    _assert_recorded_as_aborted(orch, result, events, saved)
    assert ("rollback", "success") in events


def test_automatic_abort_is_recorded_as_aborted(run):
    orch, start, injected, events, saved = run
    thread, result = start()
    assert injected.wait(5)
    orch._automatic_abort("another deployment lost readiness")
    thread.join(5)
    assert not thread.is_alive()
    _assert_recorded_as_aborted(orch, result, events, saved)
    assert ("halt", "aborted") in events


def test_dead_mans_switch_uses_abort_if(run, monkeypatch):
    orch, start, injected, events, saved = run
    original = abort_guard.AbortGuard
    ticks = iter(range(0, 1000, 10))

    class FastGuard(original):
        def __init__(self, spec):
            super().__init__(spec, read=lambda url, query: 1.0 if injected.is_set() else 0.0, clock=lambda: next(ticks))

    monkeypatch.setattr(abort_guard, "AbortGuard", FastGuard)
    thread, result = start({"abort_if": SPEC})
    thread.join(20)
    assert not thread.is_alive()
    _assert_recorded_as_aborted(orch, result, events, saved)


@pytest.mark.parametrize("value", [1.0, None, float("nan")])
def test_met_or_blind_abort_condition_blocks_injection(run, monkeypatch, value):
    orch, start, injected, _, _ = run
    original = abort_guard.AbortGuard
    monkeypatch.setattr(abort_guard, "AbortGuard", lambda spec: original(spec, read=lambda url, query: value))
    thread, result = start({"abort_if": SPEC})
    thread.join(5)
    # nothing was injected, so the claim was not tested: no answer, never FAIL
    assert result["outcome"] == "INCONCLUSIVE" and not injected.is_set()
    assert "nothing injected" in result["reason"]


def test_invalid_abort_condition_blocks_injection(run):
    orch, start, injected, _, _ = run
    thread, result = start({"abort_if": {"query": "x"}})
    thread.join(5)
    assert result["outcome"] == "INCONCLUSIVE" and not injected.is_set()
    assert result["reason"].startswith("invalid abort rule, nothing injected")


def test_guard_needs_a_continuous_breach():
    samples = iter([1, 0, 1, 1])
    clock = iter([0, 10, 15])
    guard = abort_guard.AbortGuard(SPEC, read=lambda url, query: float(next(samples)), clock=lambda: next(clock))
    assert [guard.tripped() for _ in range(4)] == [False, False, False, True]


@pytest.mark.parametrize("value", [None, float("nan"), float("inf")])
def test_guard_without_data_is_breached(value):
    assert abort_guard.AbortGuard(SPEC, read=lambda url, query: value).breached()


def test_abort_query_leaves_out_the_target():
    assert _others_unready_query("default", "cart").count('deployment!="cart"') == 2


@pytest.mark.parametrize("dose", [{"memory_percent": 95}, {"memory_percent": 0}, {"memory_bytes": "95%"}])
def test_percent_memory_cannot_become_ready_or_render(tmp_path, dose):
    experiment = ChaosExperiment(name="memory", target={"type": "service", "name": "cart", "namespace": "default"},
                                 faults=[{"fault_type": "resource_exhaustion", **dose}])
    annotate_experiments_readiness([experiment], target_resolvable=True, list_crds=lambda: ["stresschaos.chaos-mesh.org"],
                                   check_controller=lambda: True, check_run_rbac=lambda: True)
    assert experiment.readiness_state == "missing_adapter"
    assert "disabled" in experiment.readiness_reasons[0]
    with pytest.raises(ValueError, match="disabled"):
        ManifestWriter(str(tmp_path)).write_chaosmesh_fault(experiment, experiment.faults[0])


def test_no_runnable_template_uses_percent_memory():
    runnable = [e for e in ScenarioCatalog().iter_all() if not e.unavailable_reason]
    doses = [f for e in runnable for f in e.build().faults if f.fault_type.value == "resource_exhaustion"]
    assert doses and all(getattr(f, "memory_percent", None) is None for f in doses)
    memory = next(e for e in runnable if e.name.startswith("Memory pressure")).build().faults[0]
    assert memory.memory_bytes == "512Mi"  # absolute, so the dose does not depend on the node's memory


@pytest.mark.parametrize("verdict,said", [("inconclusive", "could not be measured"), ("fail", "did not hold")])
def test_a_refused_baseline_is_inconclusive_with_its_reason_and_injects_nothing(run, monkeypatch, verdict, said):
    """2026-12-10: a baseline with no Prometheus number was recorded FAIL although nothing was injected."""
    orch, start, injected, _, _ = run
    orch._baseline_expectations_hold = ChaosOrchestrator._baseline_expectations_hold.__get__(orch)
    orch._run_prometheus = lambda: ("http://prometheus.invalid", None)
    monkeypatch.setattr("chaosgen.advisor.catalog_promoter.evaluate_acceptance_detailed",
                        lambda *a, **k: SimpleNamespace(verdict=SimpleNamespace(value=verdict),
                                                        rationale="No numeric Prometheus result"))
    thread, result = start()
    thread.join(5)
    assert result["outcome"] == "INCONCLUSIVE" and not injected.is_set()
    assert said in result["reason"] and "nothing injected" in result["reason"]


def test_stage_exclusion_keeps_every_left_out_name_and_their_pods():
    spec = {"query": _others_unready_query("default", "cart", ("loadgen",)), "op": ">", "threshold": 0}
    query = abort_guard.excluding_stage_targets(spec, ["cart", "redis"])["query"]
    assert query.count('deployment!~"cart|loadgen|redis"') == 4
    assert 'pod!~"cart-([a-z0-9]+-[a-z0-9]{5}|[0-9]+)|loadgen-' in query and "|redis-([a-z0-9]+" in query
