"""Direct run must not be weaker than approval. All cluster probes are fakes."""

import pytest

import chaosgen.ucal.capability as cap
import chaosgen.ucal.workload_selector as workload_selector
from chaosgen.advisor.manifest_writer import ManifestWriter
from chaosgen.config.settings import ChaosGenSettings
from chaosgen.orchestrator import ChaosOrchestrator
from chaosgen.schemas.faults import ChaosExperiment

CRITERIA = {"http_health": {"url": "http://synthetic.invalid/health"}}


def _experiment(fault="process_kill", duration="30s", **target):
    return ChaosExperiment(
        name="direct",
        target={"type": "service", "name": "cart", "namespace": "default", **target},
        faults=[{"fault_type": fault, "duration": duration}],
    )


@pytest.fixture
def gate(monkeypatch):
    probes = {"target": True, "controller": True}
    monkeypatch.setattr(cap, "default_target_probe_from_settings", lambda s, t: (lambda: probes["target"]))
    monkeypatch.setattr(cap, "default_crd_lister_from_settings", lambda s: (
        lambda: ["podchaos.chaos-mesh.org", "networkchaos.chaos-mesh.org", "stresschaos.chaos-mesh.org"]))
    monkeypatch.setattr(cap, "default_controller_probe_from_settings", lambda s: (lambda: probes["controller"]))
    monkeypatch.setattr(cap, "default_run_rbac_probe_from_settings", lambda s, **k: (lambda: True))
    workloads = {"cart": {"app.kubernetes.io/component": "cart"}}  # each workload's live matchLabels
    monkeypatch.setattr(workload_selector, "is_workload_selector",
                        lambda s, t: dict(t.selector or {}) == workloads.get(t.name))
    settings = ChaosGenSettings()
    settings.inject.enabled = True
    settings.inject.default_namespace = "default"
    settings.safety.target_roles = {"default/cart": "application", "default/loadgen": "traffic_source"}
    settings.evaluation.target_criteria = {"cart": CRITERIA, "loadgen": CRITERIA}
    orch = ChaosOrchestrator()
    orch._cg_settings = settings
    orch._claim_mesh_run = lambda: (False, None)
    started = []
    orch.start_experiment = lambda: started.append(orch.current_experiment)
    return orch, probes, started


def _assert_blocked(orch, started, experiment, reason):
    result = orch.run_experiment(experiment)
    assert (result["ran"], result["outcome"], started) == (False, "BLOCKED", [])
    assert reason in result["reason"]


def test_ready_target_runs_with_configured_success_check(gate):
    orch, _, started = gate
    assert orch.run_experiment(_experiment())["ran"] is True
    assert started[0].steady_state_check == CRITERIA


def test_exact_label_selector_is_accepted(gate):
    orch, _, started = gate
    assert orch.run_experiment(_experiment(selector={"app": "cart"}))["ran"] is True


def test_the_workloads_own_selector_is_accepted(gate):
    orch, _, started = gate
    assert orch.run_experiment(_experiment(selector={"app.kubernetes.io/component": "cart"}))["ran"] is True


@pytest.mark.parametrize("target, reason", [
    ({"name": "unclassified"}, "no verified workload role"),
    ({"name": "loadgen"}, "traffic_source"),
    ({"selector": {"app": "database-master"}}, "selector must be"),
    ({"selector": {"tier": "backend"}}, "selector must be"),
    ({"selector": {"app.kubernetes.io/component": "cart", "tier": "backend"}}, "selector must be"),
    ({"selector": {"app": "cart", "pinned_pod": "loadgen-abc"}}, "selector must be"),
])
def test_target_gates(gate, target, reason):
    orch, _, started = gate
    _assert_blocked(orch, started, _experiment(**target), reason)


def test_empty_namespace_is_checked_where_it_would_be_injected(gate):
    orch, _, started = gate
    orch._cg_settings.inject.default_namespace = "monitoring"
    _assert_blocked(orch, started, _experiment(namespace=None), "monitoring")


def test_unresolvable_target_is_blocked(gate):
    orch, probes, started = gate
    probes["target"] = False
    _assert_blocked(orch, started, _experiment(), "requires_setup")


def test_unhealthy_mesh_is_blocked(gate):
    orch, probes, started = gate
    probes["controller"] = False
    _assert_blocked(orch, started, _experiment(fault="network_latency"), "requires_setup")


def test_disabled_inject_fails_closed(gate, monkeypatch):
    orch, _, started = gate
    orch._cg_settings.inject.enabled = False
    monkeypatch.setattr(cap, "default_target_probe_from_settings", lambda s, t: None)
    _assert_blocked(orch, started, _experiment(), "requires_setup")


def test_missing_success_check_is_blocked(gate):
    orch, _, started = gate
    orch._cg_settings.evaluation.target_criteria = {}
    _assert_blocked(orch, started, _experiment(), "no success check is set")


def _threshold(query, op=">=", threshold=1):
    return {"expectations": [{"type": "prometheus_threshold", "query": query, "op": op, "threshold": threshold}]}


READY = 'kube_deployment_status_replicas_ready{namespace="default",deployment="cart"}'


@pytest.mark.parametrize("check, reason", [
    (_threshold("vector(1)"), "no label selector"),
    (_threshold('up{job=~".+"}'), "global heartbeat"),
    (_threshold('kube_deployment_status_replicas_ready{deployment="checkout"}'), "does not select the target"),
    (_threshold(READY, ">=", 0), "always true"),
    (_threshold(READY, ">", -1), "always true"),
    ({"expectations": [{"type": "prometheus_exists", "query": READY}]}, "existence check"),
])
def test_payload_success_check_that_cannot_fail_is_blocked(gate, check, reason):
    orch, _, started = gate
    experiment = _experiment()
    experiment.steady_state_check = check
    _assert_blocked(orch, started, experiment, reason)


def test_payload_success_check_on_the_target_runs(gate):
    orch, _, started = gate
    experiment = _experiment()
    experiment.steady_state_check = _threshold(READY)
    assert orch.run_experiment(experiment)["ran"] is True


def test_caller_cannot_declare_itself_ready(gate):
    orch, _, started = gate
    experiment = _experiment(name="unclassified")
    experiment.readiness_state = "ready"
    experiment.steady_state_check = CRITERIA
    _assert_blocked(orch, started, experiment, "no verified workload role")


def test_profile_pin_mismatch_is_blocked(gate):
    orch, _, started = gate
    experiment = _experiment()
    experiment.pinned_infra_id = "connect-kubernetes:other"
    # A pin to a profile that is not in the settings cannot become the run target.
    _assert_blocked(orch, started, experiment, "no Kubernetes Connect profile 'other'")


def test_mesh_claim_refusal_is_blocked(gate):
    orch, _, started = gate
    orch._claim_mesh_run = lambda: (False, "tearing_down")
    _assert_blocked(orch, started, _experiment(), "tearing_down")


def test_mesh_claim_is_released_when_the_run_raises(gate):
    orch, _, _ = gate
    released = []
    orch._mesh_lab_session = type("Session", (), {"release_run_claim": lambda self: released.append(True)})()
    orch._claim_mesh_run = lambda: (True, None)
    orch.start_experiment = lambda: (_ for _ in ()).throw(RuntimeError("boom"))
    with pytest.raises(RuntimeError):
        orch.run_experiment(_experiment())
    assert released == [True]


def test_halt_during_the_probes_stops_the_run(gate):
    orch, _, started = gate
    assert orch.claim_api_run()

    def halted_while_probing(experiment):
        orch.request_cancellation(actor="operator")

    orch._direct_run_block_reason = halted_while_probing
    assert orch.run_experiment(_experiment())["outcome"] == "ABORTED"
    assert started == []


def test_suite_stops_at_a_blocked_member(gate):
    orch, _, started = gate
    result = orch.run_experiment_suite([_experiment(name="unclassified"), _experiment()])
    assert result["outcome"] == "BLOCKED"
    assert started == []


@pytest.mark.parametrize("bad", [
    '30s"\n  selector:\n    namespaces: ["kube-system"]',
    "30s\u2028x", "30s\\", '30s"',
])
def test_manifest_values_cannot_rewrite_the_selector(tmp_path, bad):
    experiment = _experiment(fault="resource_exhaustion", duration=bad)
    with pytest.raises(ValueError, match="Unsafe characters"):
        ManifestWriter(str(tmp_path)).write_chaosmesh_fault(experiment, experiment.faults[0])
