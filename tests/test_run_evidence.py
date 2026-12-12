"""Queue exit, observed effect, recovery timing and run id. Prometheus and executors are fakes."""

import asyncio
from types import SimpleNamespace

import pytest

from chaosgen.advisor import report_store
from chaosgen.api.routes import verdict as verdict_route
from chaosgen.api.routes.pending import _pending_summary
from chaosgen.evaluation import observed_effect
from chaosgen.evaluation.expectation_verdict import ExpectationVerdictEngine, ExpectationVerdictReport
from chaosgen.evaluation.recovery_timing import classify, measure
from chaosgen.orchestrator import ChaosOrchestrator
from chaosgen.schemas.faults import ChaosExperiment
from chaosgen.schemas.scenarios import ExperimentVerdict

E5 = [(26, 0.0), (56, 1.0), (86, 1.0)]  # raw readiness samples of run 39317b5d, seconds after injection


def _ok(value):
    return value >= 1


@pytest.mark.parametrize("window, status", [(60, "pass"), (56, "pass"), (40, "inconclusive"), (26, "fail"), (20, "fail")])
def test_recovery_interval_decides_only_what_it_can(window, status):
    result = classify(E5, _ok, 0, window, fresh_after=60)
    assert result.status == status
    assert "between 26s and 56s" in result.detail


def test_stale_sample_cannot_pass():
    assert classify([(10, 1.0)], _ok, 0, 60, fresh_after=45) is None


def test_old_verifier_bug_late_recovery_fails():
    assert classify([(26, 0.0), (86, 0.0), (101, 1.0)], _ok, 0, 60, fresh_after=100).status == "fail"


def test_measure_gives_up_without_fresh_samples():
    now = {"t": 45.0}
    result = measure(lambda start, end: [], _ok, 0, 60, 5, clock=lambda: now["t"],
                     sleep=lambda seconds: now.update(t=now["t"] + seconds))
    assert result.status == "inconclusive"


def test_engine_reports_the_measured_interval(monkeypatch):
    engine = ExpectationVerdictEngine()
    engine._query_prometheus_samples = lambda *a: E5
    monkeypatch.setattr(measure, "__defaults__", (lambda: 60.0, lambda seconds: None))
    report = engine.evaluate({"expectations": [{"type": "prometheus_threshold", "url": "http://prometheus.invalid",
                                                "query": "ready", "threshold": 1, "window_seconds": 40}]}, since=0.0)
    assert report.verdict == ExperimentVerdict.INCONCLUSIVE
    assert report.checks[0].inconclusive


@pytest.mark.parametrize("given, sent", [(None, "1s"), ("5m", "5m"), ("1s; drop", "1s"), ("0s", "1s")])
def test_range_reader_uses_the_checks_own_lookback(monkeypatch, given, sent):
    seen = []
    engine = ExpectationVerdictEngine()
    engine._query_prometheus_samples = lambda url, query, start, end, lookback: seen.append(lookback) or E5
    monkeypatch.setattr(measure, "__defaults__", (lambda: 60.0, lambda seconds: None))
    spec = {"type": "prometheus_threshold", "url": "http://prometheus.invalid", "query": "ready", "threshold": 1,
            "window_seconds": 60, **({"lookback_delta": given} if given else {})}
    engine.evaluate({"expectations": [spec]}, since=0.0)
    assert seen and set(seen) == {sent}


def test_range_reader_sends_the_lookback_to_prometheus():
    sent = {}

    class Session:
        def get(self, url, params, timeout):
            sent.update(params)
            return SimpleNamespace(raise_for_status=lambda: None,
                                   json=lambda: {"data": {"result": [{"values": [[1, "1"]]}]}})

    engine = ExpectationVerdictEngine(session=Session())
    assert engine._query_prometheus_samples("http://p.invalid", "q", 0, 10, "5m") == [(1.0, 1.0)]
    assert sent["lookback_delta"] == "5m"


def _effect(series, faults=("resource_exhaustion",)):
    network = set(faults) <= observed_effect.NETWORK_FAULTS
    wanted = (observed_effect.network_queries("default", "cart", list(faults)) if network
              else observed_effect.queries("default", "cart"))
    by_query = {query: series.get(signal, []) for signal, query in wanted.items()}
    return observed_effect.measure_effect("http://prometheus.invalid", "default", "cart", list(faults), 100, 200,
                                          read=lambda url, query, start, end: by_query[query])


@pytest.mark.parametrize("signal, before, after", [
    ("readiness", 1, 0), ("restart", 2, 3), ("replaced", 10, 150), ("cpu", 0.002, 0.1), ("memory", 96 * 2 ** 20, 300 * 2 ** 20),
])
def test_effect_is_observed(signal, before, after):
    assert _effect({signal: [(40, before), (50, before), (150, after), (165, after)]})["status"] == "observed"


def test_small_movement_is_not_an_effect():
    assert _effect({"cpu": [(40, 0.002), (50, 0.002), (150, 0.0021), (165, 0.0022)], "restart": [(50, 2), (150, 2)]})["status"] == "none"


def test_one_sample_spike_is_not_an_effect():
    assert _effect({"cpu": [(50, 0.002), (150, 0.1), (165, 0.002)]})["status"] == "none"


def test_effect_without_data_is_not_measured():
    assert _effect({})["status"] == "not_measured"
    assert _effect({}, ("network_latency",))["status"] == "not_measured"


STEADY = [(10, 5000.0), (20, 5200.0), (30, 4900.0), (40, 5100.0), (50, 5000.0)]


@pytest.mark.parametrize("fault", ["network_latency", "packet_loss"])
def test_network_fault_effect_is_a_sustained_traffic_drop(fault):
    result = _effect({"receive": STEADY + [(150, 1200.0), (165, 900.0)]}, (fault,))
    assert result["status"] == "observed" and "network receive fell" in result["detail"]


@pytest.mark.parametrize("after", [
    [(150, 4700.0), (165, 4800.0)],   # inside normal variation
    [(150, 900.0), (165, 5000.0)],    # one-sample dip
])
def test_network_noise_is_not_an_effect(after):
    result = _effect({"receive": STEADY + after}, ("network_latency",))
    assert result["status"] == "none" and "added latency may not reduce traffic" in result["detail"]


def test_cpu_moving_during_a_network_fault_is_ignored_and_idle_traffic_is_not_measured():
    assert _effect({"cpu": [(50, 0.002), (150, 0.3), (165, 0.3)]}, ("network_latency",))["status"] == "not_measured"
    idle = [(40, 0.0), (50, 0.0), (150, 0.0), (165, 0.0)]
    assert _effect({"receive": idle, "transmit": idle}, ("packet_loss",))["status"] == "not_measured"


def _experiment(name="run"):
    return ChaosExperiment(name=name, target={"type": "service", "name": "cart", "namespace": "default"},
                           faults=[{"fault_type": "process_kill"}], steady_state_check={"http_health": "http://synthetic.invalid"})


@pytest.mark.parametrize("status, outcome", [("observed", "PASS"), ("none", "INCONCLUSIVE"), ("not_measured", "INCONCLUSIVE")])
def test_pass_needs_an_observed_effect_and_carries_the_run_id(monkeypatch, status, outcome):
    saved, timed = [], []

    def evaluate(*args, **kwargs):
        timed.append(kwargs.get("since"))
        return ExpectationVerdictReport(claim="recovers", verdict=ExperimentVerdict.PASS, rationale="ok")

    monkeypatch.setattr("chaosgen.advisor.catalog_promoter.evaluate_acceptance_detailed", evaluate)
    monkeypatch.setattr(report_store, "save_verdict_report", lambda report, *a, **k: saved.append(report))
    orch = ChaosOrchestrator()
    orch.current_experiment = _experiment()
    orch._inject_started_at, orch._run_id = 1000.0, "run-123"
    orch._rollback_manifests = lambda **k: "pass"
    orch._observed_effect = lambda since: {"status": status, "detail": "synthetic"}
    orch.verification_complete = lambda: None
    orch._run_verification()
    assert orch.last_outcome == outcome
    assert timed == [1000.0, 1000.0]
    assert saved[0].metadata["run_id"] == "run-123"
    if status == "none":
        monkeypatch.setattr(verdict_route, "load_verdict_report", lambda: saved[0])
        assert asyncio.run(verdict_route.verdict_last())["presentation"]["status_label"] == "NO EFFECT OBSERVED"


def test_finished_single_run_leaves_the_queue():
    orch = ChaosOrchestrator()
    orch.pending_experiments = [_experiment()]
    orch._consumed_approvals = {"run"}
    orch._audit_emit = lambda *a, **k: pytest.fail("a finished run was queued again")
    orch._requeue_pending_after_run()
    assert orch.pending_experiments == [] and orch.state == "idle"


def test_remaining_items_keep_their_index_and_close_the_queue_when_rejected():
    orch = ChaosOrchestrator()
    orch.pending_experiments = [_experiment("first"), _experiment("second")]
    orch._consumed_approvals = {"first"}
    orch._audit_emit = lambda *a, **k: None
    orch._requeue_pending_after_run()
    rows = _pending_summary(orch)
    assert [(row["index"], row["name"]) for row in rows] == [(1, "second")]
    assert orch.state == "pending_approval"
    assert orch.reject_pending_at(1)
    assert orch.state == "idle" and orch.pending_experiments == []


LATENCY_BEFORE = [(10, 0.002), (20, 0.0021), (30, 0.0019), (40, 0.002), (50, 0.002)]


def test_added_latency_shows_as_callers_waiting_longer_even_when_traffic_is_steady():
    result = _effect({"receive": STEADY + [(150, 5050.0), (165, 4950.0)],
                      "caller_latency": LATENCY_BEFORE + [(150, 0.102), (165, 0.101)]}, ("network_latency",))
    assert result["status"] == "observed"
    assert result["detail"] == "callers' latency to cart rose from 2 to 102 ms"


def test_caller_latency_that_does_not_move_is_reported_as_no_change():
    result = _effect({"receive": STEADY + [(150, 5000.0), (165, 5000.0)],
                      "caller_latency": LATENCY_BEFORE + [(150, 0.002), (165, 0.0021)]}, ("network_latency",))
    assert result["status"] == "none"
    assert result["detail"] == "no change in receive traffic or callers' latency to cart"


def test_the_caller_latency_query_matches_the_targets_grpc_methods_only():
    query = observed_effect.caller_latency_query("emailservice")
    assert 'rpc_method=~"(?i)([^/]*[.])?emailservice/.*"' in query
    assert query.count("rpc_client_call_duration_seconds") == 2
    assert "caller_latency" not in observed_effect.network_queries("default", "cart", ["packet_loss"])
