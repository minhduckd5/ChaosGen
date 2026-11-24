"""Expectations are evaluated before injection. No Prometheus is contacted."""

from types import SimpleNamespace

import pytest

from chaosgen.evaluation.expectation_verdict import ExpectationVerdictEngine
from chaosgen.orchestrator import ChaosOrchestrator
from chaosgen.schemas.faults import ChaosExperiment


def _experiment(check=None):
    return ChaosExperiment(name="baseline", target={"type": "service", "name": "cart", "namespace": "default"},
                           faults=[{"fault_type": "process_kill"}], steady_state_check=check)


@pytest.mark.parametrize("observed, injects", [(1.0, True), (0.0, False), (None, False)])
def test_expectations_are_checked_before_injection(monkeypatch, observed, injects):
    monkeypatch.setattr(ExpectationVerdictEngine, "_query_prometheus_scalar", lambda self, url, query: observed)
    orch = ChaosOrchestrator()
    orch.current_experiment = _experiment({"expectations": [{
        "id": "ready", "type": "prometheus_threshold", "url": "http://prometheus.invalid",
        "query": "ready", "op": ">=", "threshold": 1, "window_seconds": 60}]})
    orch.get_module = lambda name: None
    orch.blast_radius_controller = SimpleNamespace(validate_experiment=lambda experiment: True)
    orch._start_dead_mans_switch = lambda: None
    calls = []
    orch.check_passed = lambda: calls.append("inject")
    orch._abort_steady_state = lambda: calls.append("abort")
    orch._run_steady_state_check()
    assert calls == (["inject"] if injects else ["abort"])
