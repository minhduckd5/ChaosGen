"""History, cleanup records and HALT during verification. Nothing here contacts a cluster or Prometheus."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from chaosgen.evaluation.expectation_verdict import (
    ExpectationCheckResult, ExpectationVerdictEngine, ExpectationVerdictReport,
)
from chaosgen.evaluation.recovery_timing import measure
from chaosgen.orchestrator import ChaosOrchestrator
from chaosgen.schemas.faults import ChaosExperiment, FaultType, ProcessFaultSpec, TargetSpec, TargetType
from chaosgen.schemas.scenarios import ExperimentVerdict
from chaosgen.storage.audit import AuditStore
from chaosgen.storage.run_resolver import resolve_run_history

START = ("inject_started", None)
DONE = ("inject_finished", "success")
HALT = ("halt", "aborted")


def history(*events):
    store = AuditStore()
    for event in events:
        kind, outcome, *rest = event
        store.emit(actor="tester", event_type=kind, outcome=outcome, run_id="run-1", experiment_name="x",
                   path_used="api_halt" if kind == "halt" else "api_hitl", notes=rest[0] if rest else None)
    row, = resolve_run_history(audit_store=store)
    return row["outcome"], row["halted"]


@pytest.mark.parametrize("events, expected", [
    ([START, DONE], ("NOT_JUDGED", False)),
    ([START, DONE, ("verdict", "pass")], ("PASS", False)),
    ([START, DONE, ("verdict", "fail")], ("FAIL", False)),
    ([START, DONE, ("verdict", "inconclusive")], ("INCONCLUSIVE", False)),
    ([START, DONE, ("verdict", "fail"), ("verdict", "pass")], ("FAIL", False)),
    ([START, DONE, ("verdict", "pass"), ("rollback", "failure")], ("INCONCLUSIVE", False)),
    ([START, ("inject_finished", "failure"), ("rollback", "success")], ("ERROR", False)),
    ([START, ("inject_finished", "aborted", "kubectl-chaos.apply_manifest failed"), ("rollback", "success")],
     ("ERROR", False)),
    ([START, ("rollback", "success")], ("ERROR", False)),
    ([START, ("inject_finished", "aborted", "aborted during injection: HALT by x"), HALT], ("ABORTED", True)),
    ([START, DONE, ("rollback", "success"), HALT], ("ABORTED", True)),
    ([START, DONE, ("verdict", "aborted")], ("ABORTED", True)),
    ([START, DONE, ("verdict", "pass"), HALT], ("PASS", False)),
    ([START, ("inject_finished", "dry_run"), ("verdict", "pass")], ("DRY_RUN", False)),
    ([START], (None, False)),
])
def test_history_judges_only_from_a_verdict(events, expected):
    assert history(*events) == expected


def test_tool_calls_and_model_selection_are_not_runs():
    store = AuditStore()
    store.emit(actor="tester", event_type="inject_finished", outcome="success", run_id="tool-1",
               path_used="module_direct", notes="kubectl-chaos.list_contexts")
    store.emit(actor="tester", event_type="llm_resolve", outcome="success", path_used="api_hitl", notes="provider")
    store.emit(actor="tester", event_type="model_selection", outcome="success", path_used="api_hitl",
               notes="mode=frozen;reason=OWNER_PILOT_REFERENCE")
    store.emit(actor="tester", event_type="model_selection", outcome="success", path_used="api_hitl",
               run_id="earlier-run", notes="mode=selected")
    assert [e.event_type for e in store.read_events()].count("model_selection") == 2
    assert resolve_run_history(audit_store=store) == []


def item(run="run-1"):
    return {"kind": "StressChaos", "name": "cpu", "namespace": "ns", "run_id": run, "uid": "u"}


def cleanup_orchestrator(monkeypatch, objects):
    answers = iter(objects)
    native = SimpleNamespace(get_chaos_object=lambda *a: next(answers), ownership_matches=lambda *a, **k: True)
    kube = SimpleNamespace(_native=native, execute=lambda *a, **k: {"success": True})
    orch = ChaosOrchestrator()
    orch.orphans = []
    monkeypatch.setattr(orch, "get_module", lambda name: kube)
    monkeypatch.setattr(orch, "_persist_orphans", orch.orphans.extend)
    orch.manifest_intents = [{**item(), "ownership": "apply_verified"}]
    orch.active_manifests = [item()]
    return orch


LIVE = {"metadata": {"uid": "u"}}


@pytest.mark.parametrize("objects", [[None], [LIVE, None]])
def test_confirmed_cleanup_closes_the_record(monkeypatch, objects):
    orch = cleanup_orchestrator(monkeypatch, objects)
    assert orch._rollback_manifests() == "pass"
    orch.active_manifests = []
    assert orch._rollback_manifests() == "pass"
    assert orch.orphans == [] and orch.manifest_intents[0]["uid"] == "u"


def test_an_object_still_present_stays_outstanding(monkeypatch):
    orch = cleanup_orchestrator(monkeypatch, [LIVE, LIVE])
    assert orch._rollback_manifests() != "pass"
    assert orch.manifest_intents[0]["ownership"] == "apply_verified" and orch.orphans


def test_cleanup_does_not_close_another_runs_record(monkeypatch):
    orch = cleanup_orchestrator(monkeypatch, [None])
    orch.manifest_intents.append({**item("run-0"), "ownership": "apply_verified"})
    orch._rollback_manifests()
    assert [intent["ownership"] for intent in orch.manifest_intents] == ["cleaned", "apply_verified"]


def test_recovery_timing_stops_promptly():
    stop = threading.Event()
    threading.Timer(0.3, stop.set).start()
    started = time.monotonic()
    result = measure(lambda a, b: [], lambda value: True, time.time(), 60, 5, stop=stop.is_set)
    assert result.status == "inconclusive" and time.monotonic() - started < 2


def test_untimed_polling_stops_promptly(monkeypatch):
    engine = ExpectationVerdictEngine()
    monkeypatch.setattr(engine, "_query_prometheus_scalar", lambda *a: 0.0)
    stop = threading.Event()
    threading.Timer(0.3, stop.set).start()
    check = {"type": "prometheus_threshold", "url": "http://prom.invalid", "query": "q", "threshold": 1,
             "window_seconds": 60, "sample_interval_seconds": 5}
    started = time.monotonic()
    engine.evaluate({"expectations": [check]}, should_stop=stop.is_set)
    assert time.monotonic() - started < 2


@pytest.fixture
def verifying(monkeypatch):
    orch = ChaosOrchestrator()
    orch.set_audit_context(actor="tester", path_used="operator_direct")
    orch.current_experiment = ChaosExperiment(
        name="x", target=TargetSpec(type=TargetType.SERVICE, name="svc", namespace="ns"),
        faults=[ProcessFaultSpec(fault_type=FaultType.PROCESS_KILL, duration="10s")],
        steady_state_check={"expectations": [{"type": "prometheus_threshold", "query": "q", "threshold": 1}]},
    )
    orch._run_id = "run-1"
    orch._cancel_requested.clear()
    orch.state = "verifying"
    orch.last_rollback_status = None
    orch._inject_started_at = None
    orch.saved = []
    orch.cleanups = []
    monkeypatch.setattr("chaosgen.advisor.report_store.save_verdict_report", orch.saved.append)
    monkeypatch.setattr("chaosgen.config.telemetry_endpoints.resolve_prometheus_url", lambda *a, **k: None)
    monkeypatch.setattr(orch, "_rollback_manifests", lambda **k: orch.cleanups.append(k) or "pass")
    monkeypatch.setattr(orch, "verification_complete", lambda: setattr(orch, "state", "idle"))
    return orch


def test_halt_during_verification_stops_it_and_leaves_cleanup_to_rollback(verifying, monkeypatch):
    def evaluate(criteria, should_stop=None, **_):
        verifying._cancel_requested.set()
        assert should_stop()
        verifying.state = "idle"  # the HALT's rollback closed the run
        verifying.last_rollback_status = "pass"
        return ExpectationVerdictReport(claim="c", verdict=ExperimentVerdict.PASS, rationale="r")

    monkeypatch.setattr("chaosgen.advisor.catalog_promoter.evaluate_acceptance_detailed", evaluate)
    verifying._run_verification()
    assert verifying.last_outcome == "ABORTED" and verifying.cleanups == []
    assert verifying.saved[-1].metadata["cleanup_status"] == "pass"
    events = [(e.event_type, e.outcome) for e in AuditStore().read_events()]
    assert events == [("verdict", "aborted")]


@pytest.mark.parametrize("verdict, checks, expected", [
    ("pass", True, "pass"), ("pass", False, "inconclusive"), ("fail", True, "fail"),
])
def test_verification_records_the_verdict_for_history(verifying, monkeypatch, verdict, checks, expected):
    result = ExpectationCheckResult(id="c", check_type="prometheus_threshold", passed=verdict == "pass",
                                    required=True, message="m")
    monkeypatch.setattr(
        "chaosgen.advisor.catalog_promoter.evaluate_acceptance_detailed",
        lambda *a, **k: ExpectationVerdictReport(claim="c", verdict=ExperimentVerdict(verdict), rationale="r",
                                                 checks=[result] if checks else []),
    )
    verifying._run_verification()
    assert [(e.event_type, e.outcome) for e in AuditStore().read_events()] == [("verdict", expected)]
