"""Network partition and container kill, end to end offline."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import yaml

from chaosgen.advisor.manifest_writer import ManifestWriter
from chaosgen.api.routes import connect
from chaosgen.evaluation import observed_effect
from chaosgen.evaluation.batch_check import check_batch
from chaosgen.schemas.faults import ChaosExperiment, FaultType
from chaosgen.ucal.capability import crd_markers_for_fault, mesh_required
from chaosgen.ucal.translator import ChaosTranslator, ExecutionEnvironment

CHECK = {"http_health": "http://synthetic.invalid", "abort_if": {"query": "q"}}
PARTITION = {"fault_type": "network_partition", "duration": "30s", "partition_target": "checkout"}
KILL = {"fault_type": "container_kill", "duration": "30s", "container_names": ["server"]}


def _exp(fault, name="cart"):
    return ChaosExperiment(name="wave", target={"type": "service", "name": name, "namespace": "default"}, faults=[fault])


def _render(tmp_path, fault):
    exp = _exp(fault)
    return yaml.safe_load(ManifestWriter(output_dir=str(tmp_path)).write_chaosmesh_fault(exp, exp.faults[0], run_id="r")
                          .read_text(encoding="utf-8"))


def test_partition_cuts_the_target_off_from_the_other_service_both_ways(tmp_path):
    doc = _render(tmp_path, PARTITION)
    assert doc["kind"] == "NetworkChaos" and doc["spec"]["action"] == "partition"
    assert doc["spec"]["direction"] == "both"
    assert doc["spec"]["selector"]["labelSelectors"] == {"app": "cart"}
    assert doc["spec"]["target"] == {"mode": "all", "selector": {"namespaces": ["default"],
                                                                 "labelSelectors": {"app": "checkout"}}}
    assert _render(tmp_path, {**PARTITION, "direction": "to"})["spec"]["direction"] == "to"


def test_partition_from_itself_is_not_rendered(tmp_path):
    with pytest.raises(ValueError, match="another service"):
        _render(tmp_path, {**PARTITION, "partition_target": "cart"})


def test_container_kill_names_its_containers(tmp_path):
    spec = _render(tmp_path, {**KILL, "container_names": ["server", "proxy"]})["spec"]
    assert spec["action"] == "container-kill" and spec["containerNames"] == ["server", "proxy"]
    assert "gracePeriod" not in spec
    assert "containerNames" not in _render(tmp_path, {"fault_type": "process_kill", "duration": "30s"})["spec"]


@pytest.mark.parametrize("bad", [{"container_names": []}, {"container_names": ["Bad_Name"]},
                                 {"container_names": ["a", "b", "c", "d", "e", "f"]}])
def test_container_names_are_plain_and_bounded(bad):
    with pytest.raises(ValueError):
        _exp({**KILL, **bad})


@pytest.mark.parametrize("fault_type, crd", [(FaultType.NETWORK_PARTITION, "networkchaos.chaos-mesh.org"),
                                             (FaultType.CONTAINER_KILL, "podchaos.chaos-mesh.org")])
def test_both_need_chaos_mesh_and_render_through_it(fault_type, crd):
    assert crd in crd_markers_for_fault(fault_type) and mesh_required(fault_type)
    plans = ChaosTranslator(ExecutionEnvironment.KUBERNETES).translate(_exp(PARTITION if fault_type.value == "network_partition" else KILL))
    assert [(p.action, p.params["render"]) for p in plans] == [("apply_manifest", "chaosmesh")]


def test_container_kill_is_refused_on_the_delete_pod_backend():
    translator = ChaosTranslator(ExecutionEnvironment.KUBERNETES,
                                 inject_settings=SimpleNamespace(chaos_backend="delete_pod", default_namespace="default"))
    with pytest.raises(ValueError, match="needs Chaos Mesh"):
        translator.translate(_exp(KILL))


def _check(*steps, gate=None, blast=None, containers=None):
    def default_gate(exp):
        exp.steady_state_check = CHECK
    batch = {"name": "wave", "stages": [{"steps": [{"name": f"s{i}", "target": {"type": "service", "name": target},
                                                     "faults": [fault]} for i, (target, fault) in enumerate(steps)]}]}
    report = check_batch(batch, gate=gate or default_gate, blast=blast or (lambda exp: None), containers=containers)
    return report, {c["check"]: c for c in report["checks"]}


def test_partition_needs_its_other_side():
    report, checks = _check(("cart", {**PARTITION, "partition_target": None}))
    assert not report["valid"] and "partition_target is required" in checks["params"]["detail"]


def test_the_other_side_goes_through_the_same_gate_and_blast_radius():
    report, checks = _check(("cart", PARTITION))
    assert report["valid"] and checks["partition_target"]["status"] == "pass"

    def gate(exp):
        exp.steady_state_check = CHECK
        return "no role set" if exp.target.name == "checkout" else None
    report, checks = _check(("cart", PARTITION), gate=gate)
    assert not report["valid"] and checks["partition_target"]["detail"] == "checkout: no role set"

    def blast(exp):
        if exp.target.name == "checkout":
            raise ValueError("checkout is a protected service")
    report, checks = _check(("cart", PARTITION), blast=blast)
    assert not report["valid"] and "protected" in checks["partition_target"]["detail"]


def test_a_parallel_stage_cannot_also_fault_the_other_side_of_a_partition():
    report, checks = _check(("cart", PARTITION), ("checkout", {"fault_type": "pod_failure", "duration": "30s"}))
    assert not report["valid"] and checks["distinct_services"]["status"] == "fail"


def test_container_names_are_checked_against_the_workload():
    known = lambda namespace, name: ["proxy", "server"] if (namespace, name) == ("default", "cart") else None
    assert _check(("cart", KILL), containers=known)[0]["valid"]
    report, checks = _check(("cart", {**KILL, "container_names": ["sidecar"]}), containers=known)
    assert not report["valid"] and checks["containers"]["detail"] == "sidecar not in cart (it has proxy, server)"
    report, checks = _check(("cart", KILL), containers=lambda namespace, name: None)
    assert not report["valid"] and "could not be read" in checks["containers"]["detail"]


def test_inventory_lists_containers_and_the_lookup_reads_the_cluster_once(monkeypatch):
    item = SimpleNamespace(metadata=SimpleNamespace(namespace="default", name="cart"),
                           spec=SimpleNamespace(template=SimpleNamespace(spec=SimpleNamespace(
                               containers=[SimpleNamespace(name="server"), SimpleNamespace(name="proxy")]))))
    assert connect._container_names(item) == ("proxy", "server")
    calls = []
    monkeypatch.setattr(connect, "list_profile_workloads",
                        lambda profile: calls.append(1) or ([("default", "cart", ("proxy", "server"))], "cluster"))
    monkeypatch.setattr(connect, "resolve_infra_id_from_settings", lambda settings: "kubernetes:lab")
    monkeypatch.setattr(connect, "profile_infra_id", lambda kind, pid: f"{kind}:{pid}")
    settings = SimpleNamespace(connect=SimpleNamespace(kubernetes_profiles=[SimpleNamespace(profile_id="lab", kubeconfig="k")]))
    lookup = connect.active_profile_containers(settings)
    assert lookup("default", "cart") == ["proxy", "server"] and lookup("default", "ads") is None and calls == [1]


def test_partition_effect_is_a_traffic_drop():
    wanted = observed_effect.network_queries("default", "cart")
    steady = [(10, 5000.0), (20, 5200.0), (30, 4900.0), (40, 5100.0), (50, 5000.0)]
    series = {wanted["transmit"]: steady + [(150, 300.0), (165, 200.0)]}
    effect = observed_effect.measure_effect("http://prometheus.invalid", "default", "cart", ["network_partition"], 100, 200,
                                            read=lambda url, query, start, end: series.get(query, []))
    assert effect["status"] == "observed"


@pytest.mark.parametrize("fault, limits, problem", [
    ({"fault_type": "network_latency", "latency": "4900ms", "jitter": "200ms"}, {}, "5100ms is over the 5000ms limit"),
    ({"fault_type": "network_latency", "latency": "300ms"}, {"max_latency_ms": 200}, "300ms is over the 200ms limit"),
    ({"fault_type": "packet_loss", "loss_percentage": 60}, {}, "loss 60% is over the 50% limit"),
    ({"fault_type": "resource_exhaustion", "cpu_percent": 40}, {"max_cpu_percent": 30}, "CPU 40% is over the 30% limit"),
])
def test_per_fault_limits_from_settings(fault, limits, problem):
    from chaosgen.config.settings import BatchSettings

    batch = {"name": "wave", "stages": [{"steps": [{"name": "a", "target": {"type": "service", "name": "cart"},
                                                     "faults": [{**fault, "duration": "30s"}]}]}]}
    gate = lambda exp: setattr(exp, "steady_state_check", CHECK)
    report = check_batch(batch, gate=gate, blast=lambda exp: None, limits=BatchSettings(**limits))
    params = next(c for c in report["checks"] if c["check"] == "params")
    assert not report["valid"] and problem in params["detail"]
    relaxed = BatchSettings(max_latency_ms=60000, max_loss_percent=100, max_cpu_percent=100)
    assert check_batch(batch, gate=gate, blast=lambda exp: None, limits=relaxed)["valid"]


def test_check_refuses_a_fault_the_inject_backend_cannot_run():
    translator = ChaosTranslator(ExecutionEnvironment.KUBERNETES,
                                 inject_settings=SimpleNamespace(chaos_backend="delete_pod", default_namespace="default"))
    batch = {"name": "wave", "stages": [{"steps": [{"name": "k", "target": {"type": "service", "name": "cart"},
                                                     "faults": [KILL]}]}]}
    known = lambda namespace, name: ["server"]
    gate = lambda exp: setattr(exp, "steady_state_check", CHECK)
    report = check_batch(batch, gate=gate, blast=lambda exp: None, containers=known, translate=translator.translate)
    actuator = next(c for c in report["checks"] if c["check"] == "actuator")
    assert not report["valid"] and "needs Chaos Mesh" in actuator["detail"] and "Inject backend" in actuator["detail"]
    mesh = ChaosTranslator(ExecutionEnvironment.KUBERNETES)
    assert check_batch(batch, gate=gate, blast=lambda exp: None, containers=known, translate=mesh.translate)["valid"]


def test_check_shows_a_pod_delete_when_the_backend_deletes_the_pod():
    translator = ChaosTranslator(ExecutionEnvironment.KUBERNETES,
                                 inject_settings=SimpleNamespace(chaos_backend="delete_pod", default_namespace="default"))
    batch = {"name": "wave", "stages": [{"steps": [{"name": "k", "target": {"type": "service", "name": "cart"},
                                                     "faults": [{"fault_type": "process_kill", "duration": "30s"}]}]}]}
    gate = lambda exp: setattr(exp, "steady_state_check", CHECK)
    report = check_batch(batch, gate=gate, blast=lambda exp: None, translate=translator.translate)
    assert report["valid"] and report["plan"][0]["steps"][0]["kind"] == "Pod delete"
    mesh = check_batch(batch, gate=gate, blast=lambda exp: None, translate=ChaosTranslator(ExecutionEnvironment.KUBERNETES).translate)
    assert mesh["plan"][0]["steps"][0]["kind"] == "PodChaos"


def test_a_confirmed_partition_on_both_sides_counts_as_its_effect():
    pods = ["default/cart-6cc9ddf445-phlpl", "default/checkout-77f996875b-84hs5"]
    effect = observed_effect.partition_confirmed("default", "cart", "checkout", pods)
    assert effect["status"] == "observed" and "cart-6cc9ddf445-phlpl" in effect["detail"]
    assert observed_effect.partition_confirmed("default", "cart", "checkout", pods[:1]) is None  # one side only
    assert observed_effect.partition_confirmed("default", "cart", "checkout", ["default/cartservice-1-abcde"]) is None
    assert observed_effect.partition_confirmed("other", "cart", "checkout", pods) is None


def _orch_with_effects(monkeypatch, effects, confirmed, peer=None):
    from chaosgen.orchestrator import ChaosOrchestrator

    orch = ChaosOrchestrator()
    orch.current_experiment = _exp(PARTITION)
    orch._confirmed_pods = {"wave": confirmed}
    monkeypatch.setattr("chaosgen.config.telemetry_endpoints.resolve_prometheus_url", lambda settings: "http://p.invalid")
    monkeypatch.setattr(observed_effect, "measure_effect",
                        lambda url, ns, name, faults, since, until: effects[name])
    monkeypatch.setattr(observed_effect, "measure_peer_failures", lambda url, target, other, since, until: peer)
    return orch


def test_peer_failures_count_only_that_link_and_need_a_status():
    query = observed_effect.peer_failure_query("checkout", "cart")
    assert 'service_name="checkout"' in query and "cart/.*" in query
    assert 'rpc_response_status_code=~".+"' in query and 'rpc_response_status_code!="OK"' in query


def _series(before, after, since=10_000.0):
    return ([(since - 15 * (len(before) - i), v) for i, v in enumerate(before)]
            + [(since + 15 * i, v) for i, v in enumerate(after)])


def test_a_low_traffic_peer_shows_its_partition_as_failed_calls():
    since = 10_000.0
    def read(url, query, start, end):
        # checkout -> cart: no failure series before (none failed), then failures; cart -> checkout: none
        return [(t, v) for t, v in _series([], [0.0, 0.02, 0.03, 0.01]) if t >= since] if 'service_name="checkout"' in query else []
    effect = observed_effect.measure_peer_failures("http://p", "cart", "checkout", since, since + 60, read=read)
    assert effect["status"] == "observed" and effect["measured"] == ["peer_call_failures"]
    assert effect["detail"].startswith("checkout's calls to cart failed")


def test_peer_failures_ignore_one_blip_steady_errors_and_bad_names():
    since = 10_000.0
    blip = lambda url, query, start, end: _series([0.0] * 8, [0.0, 0.05, 0.0, 0.0])
    assert observed_effect.measure_peer_failures("http://p", "cart", "checkout", since, since + 60, read=blip) is None
    steady = lambda url, query, start, end: _series([0.02, 0.03, 0.02, 0.03] * 2, [0.02, 0.03, 0.02, 0.03])
    assert observed_effect.measure_peer_failures("http://p", "cart", "checkout", since, since + 60, read=steady) is None
    def boom(url, query, start, end):
        raise OSError("down")
    assert observed_effect.measure_peer_failures("http://p", "cart", "checkout", since, since + 60, read=boom) is None
    assert observed_effect.measure_peer_failures("http://p", "cart", 'x"}', since, since + 60, read=blip) is None


def test_the_first_failure_ever_on_a_link_is_seen_though_rate_misses_it():
    since = 10_000.0
    def reader(counts):
        # rate() never counts a new counter's first sample, so the rate series stays empty
        return lambda url, query, start, end: counts if query.startswith("sum(rpc_") else []
    born = reader([(since + 15, 1.0), (since + 30, 1.0)])
    effect = observed_effect.measure_peer_failures("http://p", "cart", "checkout", since, since + 60, read=born)
    assert effect["status"] == "observed" and "started failing (1 failed, none before)" in effect["detail"]
    old = reader([(since - 15, 3.0), (since + 15, 3.0)])  # the series already existed: no new failure
    assert observed_effect.measure_peer_failures("http://p", "cart", "checkout", since, since + 60, read=old) is None
    zero = reader([(since + 15, 0.0)])
    assert observed_effect.measure_peer_failures("http://p", "cart", "checkout", since, since + 60, read=zero) is None


def test_an_uninstrumented_link_shows_as_failed_calls_into_one_side():
    since = 10_000.0
    def read(url, query, start, end):
        # recommendation <-> catalog: neither emits client spans; frontend's calls into recommendation fail
        if "service_name=" not in query and "recommendation/.*" in query and query.startswith("sum(rate("):
            return _series([0.0] * 8, [0.0, 0.2, 0.3, 0.25])
        return []
    effect = observed_effect.measure_peer_failures("http://p", "recommendation", "catalog", since, since + 60, read=read)
    assert effect["status"] == "observed" and effect["measured"] == ["dependent_call_failures"]
    assert effect["detail"].startswith("calls into recommendation failed") and "dependent link" in effect["detail"]
    assert 'service_name' not in observed_effect.peer_failure_query(None, "recommendation")


def test_the_link_itself_wins_over_a_dependent_link():
    since = 10_000.0
    failing = lambda url, query, start, end: (_series([0.0] * 8, [0.0, 0.2, 0.3, 0.25])
                                              if query.startswith("sum(rate(") else [])
    effect = observed_effect.measure_peer_failures("http://p", "cart", "checkout", since, since + 60, read=failing)
    assert effect["measured"] == ["peer_call_failures"] and effect["detail"].startswith("checkout's calls to cart")


@pytest.mark.parametrize("direction", ["to", "from"])
def test_a_one_way_partition_gets_the_same_fallbacks(monkeypatch, direction):
    # Chaos Mesh installs rules on both sides for to/from too (selected pod OUTPUT or INPUT, targets the mirror),
    # so both sides carry containerRecords; a one-way drop also breaks TCP both ways (replies are dropped).
    none = {"status": "none", "detail": "no change", "measured": ["receive"]}
    both = ["default/cart-1a2b3c4d5-abcde", "default/checkout-1a2b3c4d5-fghij"]
    orch = _orch_with_effects(monkeypatch, {"cart": none, "checkout": none}, both)
    orch.current_experiment = _exp({**PARTITION, "direction": direction})
    assert orch._observed_effect(0.0)["measured"] == ["chaos_mesh_injection"]


def test_measured_peer_failures_come_before_the_injection_record(monkeypatch):
    none = {"status": "none", "detail": "no change", "measured": ["receive"]}
    peer = {"status": "observed", "detail": "checkout's calls to cart failed", "measured": ["peer_call_failures"]}
    both = ["default/cart-1a2b3c4d5-abcde", "default/checkout-1a2b3c4d5-fghij"]
    orch = _orch_with_effects(monkeypatch, {"cart": none, "checkout": none}, both, peer=peer)
    assert orch._observed_effect(0.0) == peer
    orch = _orch_with_effects(monkeypatch, {"cart": none, "checkout": none}, [], peer=peer)
    assert orch._observed_effect(0.0) == peer  # no Chaos Mesh record needed once the link is seen failing


def test_the_partition_effect_reads_the_far_side_then_the_injection(monkeypatch):
    none = {"status": "none", "detail": "no change", "measured": ["receive"]}
    seen = {"status": "observed", "detail": "network receive fell", "measured": ["receive"]}
    orch = _orch_with_effects(monkeypatch, {"cart": none, "checkout": seen}, [])
    assert orch._observed_effect(0.0) == {**seen, "detail": "checkout: network receive fell"}
    both = ["default/cart-1a2b3c4d5-abcde", "default/checkout-1a2b3c4d5-fghij"]
    orch = _orch_with_effects(monkeypatch, {"cart": none, "checkout": none}, both)
    assert orch._observed_effect(0.0)["measured"] == ["chaos_mesh_injection"]
    orch = _orch_with_effects(monkeypatch, {"cart": none, "checkout": none}, both[:1])
    assert orch._observed_effect(0.0) == none  # one side confirmed is not a partition
