"""Pod failure, packet corrupt/duplicate, bandwidth limit and absolute memory stress, end to end offline."""

from __future__ import annotations

import pytest
import yaml

from chaosgen.advisor.manifest_writer import ManifestWriter
from chaosgen.evaluation import observed_effect
from chaosgen.evaluation.batch_check import check_batch
from chaosgen.schemas.faults import ChaosExperiment, FaultType
from chaosgen.ucal.capability import crd_markers_for_fault, mesh_required
from chaosgen.ucal.translator import ChaosTranslator, ExecutionEnvironment

CHECK = {"http_health": "http://synthetic.invalid", "abort_if": {"query": "q"}}


def _exp(fault):
    return ChaosExperiment(name="wave", target={"type": "service", "name": "cart", "namespace": "default"}, faults=[fault])


def _render(tmp_path, fault):
    exp = _exp(fault)
    return yaml.safe_load(ManifestWriter(output_dir=str(tmp_path)).write_chaosmesh_fault(exp, exp.faults[0], run_id="r")
                          .read_text(encoding="utf-8"))


@pytest.mark.parametrize("fault, kind, expected", [
    ({"fault_type": "pod_failure", "duration": "30s"}, "PodChaos", {"action": "pod-failure"}),
    ({"fault_type": "packet_corrupt", "duration": "30s", "corrupt_percentage": 20}, "NetworkChaos",
     {"action": "corrupt", "corrupt": {"corrupt": "20.0", "correlation": "0"}}),
    ({"fault_type": "packet_duplicate", "duration": "30s", "duplicate_percentage": 15}, "NetworkChaos",
     {"action": "duplicate", "duplicate": {"duplicate": "15.0", "correlation": "0"}}),
    ({"fault_type": "bandwidth_limit", "duration": "30s", "rate": "1mbps"}, "NetworkChaos",
     {"action": "bandwidth", "bandwidth": {"rate": "1mbps", "limit": 20971520, "buffer": 10000}}),
    ({"fault_type": "resource_exhaustion", "duration": "30s", "memory_bytes": "256Mi"}, "StressChaos",
     # the webhook refuses "256Mi" (invalid suffix 'mi'), so the writer adds the B Chaos Mesh needs
     {"stressors": {"memory": {"workers": 1, "size": "256MiB"}}}),
])
def test_each_fault_renders_its_chaos_mesh_spec(tmp_path, fault, kind, expected):
    doc = _render(tmp_path, fault)
    assert doc["kind"] == kind
    assert {key: doc["spec"][key] for key in expected} == expected
    assert doc["spec"]["selector"]["labelSelectors"] == {"app": "cart"} and doc["spec"]["duration"] == "30s"


def test_pod_kill_is_unchanged_and_pod_failure_has_no_grace_period(tmp_path):
    kill = _render(tmp_path, {"fault_type": "process_kill", "duration": "30s"})["spec"]
    assert (kill["action"], kill["gracePeriod"]) == ("pod-kill", 0)
    assert "gracePeriod" not in _render(tmp_path, {"fault_type": "pod_failure", "duration": "30s"})["spec"]


@pytest.mark.parametrize("fault_type, crd", [
    (FaultType.POD_FAILURE, "podchaos.chaos-mesh.org"), (FaultType.PACKET_CORRUPT, "networkchaos.chaos-mesh.org"),
    (FaultType.PACKET_DUPLICATE, "networkchaos.chaos-mesh.org"), (FaultType.BANDWIDTH_LIMIT, "networkchaos.chaos-mesh.org"),
])
def test_gate_requires_the_right_crd_and_translator_renders_through_chaos_mesh(fault_type, crd):
    assert crd in crd_markers_for_fault(fault_type) and mesh_required(fault_type)
    fault = {"fault_type": fault_type.value, "duration": "30s", "corrupt_percentage": 1, "duplicate_percentage": 1,
             "rate": "1mbps"}
    plans = ChaosTranslator(ExecutionEnvironment.KUBERNETES).translate(_exp(fault))
    assert [(p.tool_name, p.action, p.params["render"]) for p in plans] == [("kubectl-chaos", "apply_manifest", "chaosmesh")]


def test_pod_failure_is_refused_on_the_delete_pod_backend():
    from types import SimpleNamespace

    translator = ChaosTranslator(ExecutionEnvironment.KUBERNETES,
                                 inject_settings=SimpleNamespace(chaos_backend="delete_pod", default_namespace="default"))
    with pytest.raises(ValueError, match="needs Chaos Mesh"):
        translator.translate(_exp({"fault_type": "pod_failure", "duration": "30s"}))


def _check(fault):
    batch = {"name": "wave", "stages": [{"steps": [{"name": "a", "target": {"type": "service", "name": "cart"},
                                                     "faults": [fault]}]}]}

    def gate(exp):
        exp.steady_state_check = CHECK
    report = check_batch(batch, gate=gate, blast=lambda exp: None)
    return report, {c["check"]: c for c in report["checks"]}


@pytest.mark.parametrize("fault, problem", [
    ({"fault_type": "packet_corrupt", "duration": "30s"}, "corrupt_percentage is required"),
    ({"fault_type": "packet_duplicate", "duration": "30s"}, "duplicate_percentage is required"),
    ({"fault_type": "bandwidth_limit", "duration": "30s"}, "rate is required"),
    ({"fault_type": "resource_exhaustion", "duration": "30s", "memory_bytes": "8Gi"}, "over the 4096Mi limit"),
    ({"fault_type": "resource_exhaustion", "duration": "30s", "memory_bytes": "lots"}, "must look like 256Mi"),
])
def test_check_requires_each_faults_parameter_and_bounds_memory(fault, problem):
    report, checks = _check(fault)
    assert not report["valid"] and problem in checks["params"]["detail"]


@pytest.mark.parametrize("fault", [
    {"fault_type": "pod_failure", "duration": "30s"},
    {"fault_type": "bandwidth_limit", "duration": "30s", "rate": "500kbps"},
    {"fault_type": "resource_exhaustion", "duration": "30s", "memory_bytes": "512Mi"},
])
def test_valid_new_faults_pass_check(fault):
    report, _ = _check(fault)
    assert report["valid"], report["checks"]


STEADY = [(10, 5000.0), (20, 5200.0), (30, 4900.0), (40, 5100.0), (50, 5000.0)]


def _effect(fault, after):
    wanted = observed_effect.network_queries("default", "cart")
    series = {wanted["transmit"]: STEADY + after}
    return observed_effect.measure_effect("http://prometheus.invalid", "default", "cart", [fault], 100, 200,
                                          read=lambda url, query, start, end: series.get(query, []))


def test_duplicate_effect_is_a_traffic_rise_and_the_others_a_drop():
    assert _effect("packet_duplicate", [(150, 12000.0), (165, 13000.0)])["status"] == "observed"
    assert _effect("packet_duplicate", [(150, 900.0), (165, 800.0)])["status"] == "none"
    for fault in ("packet_corrupt", "bandwidth_limit"):
        assert _effect(fault, [(150, 900.0), (165, 800.0)])["status"] == "observed"


@pytest.mark.parametrize("typed, written", [("256Mi", "256MiB"), ("1Gi", "1GiB"), ("256MB", "256MB"), ("25%", "25%")])
def test_memory_sizes_are_written_in_a_format_the_chaos_mesh_webhook_accepts(typed, written):
    from chaosgen.advisor.manifest_writer import chaos_mesh_size

    assert chaos_mesh_size(typed) == written
