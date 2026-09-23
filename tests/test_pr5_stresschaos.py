"""PR5 offline — RESOURCE_EXHAUSTION → StressChaos (no live inject)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from chaosgen.advisor.manifest_writer import ManifestWriter
from chaosgen.lab.pr4_scenario import PinnedEndpoint
from chaosgen.lab.pr5_measure import main as pr5_main
from chaosgen.lab.pr5_scenario import (
    Pr5FaultSpec,
    default_pr5_scenario,
    load_pr5_scenario,
    stresschaos_manifest,
    validate_pr5_fault,
    validate_stresschaos_doc_against_chart_2_6_3,
)
from chaosgen.schemas.faults import (
    ChaosExperiment,
    FaultType,
    NetworkFaultSpec,
    ResourceFaultSpec,
    TargetSpec,
    TargetType,
)
from chaosgen.ucal.capability import (
    annotate_experiments_readiness,
    evaluate_fault_capability,
    probe_crd_for_fault,
)
from chaosgen.ucal.translator import ChaosTranslator


_PIN = PinnedEndpoint(
    pod_name="cartservice-776d548597-57gdf",
    pod_uid="ac8c21d8-11a0-447f-a9ae-21f3a3c9d38d",
    pod_ip="10.42.2.51",
)

_CHART_TGZ = Path("tests/fixtures/helm/official/chaos-mesh-2.6.3.tgz")


def test_probe_crd_resource_exhaustion_requires_stresschaos():
    assert probe_crd_for_fault(
        FaultType.RESOURCE_EXHAUSTION,
        list_crds=lambda: ["networkchaos.chaos-mesh.org"],
    ) == (False, None)
    assert probe_crd_for_fault(
        FaultType.RESOURCE_EXHAUSTION,
        list_crds=lambda: ["stresschaos.chaos-mesh.org"],
    ) == (True, None)


def test_probe_crd_network_latency_requires_networkchaos():
    assert probe_crd_for_fault(
        FaultType.NETWORK_LATENCY,
        list_crds=lambda: ["stresschaos.chaos-mesh.org"],
    ) == (False, None)
    assert probe_crd_for_fault(
        FaultType.NETWORK_LATENCY,
        list_crds=lambda: ["networkchaos.chaos-mesh.org"],
    ) == (True, None)


def test_resource_exhaustion_ready_when_mesh_ok():
    r = evaluate_fault_capability(
        FaultType.RESOURCE_EXHAUSTION,
        mesh_present=True,
        controller_healthy=True,
        run_rbac_ok=True,
        target_ok=True,
    )
    assert r.state == "ready"
    assert r.arm_allowed is True


def test_resource_exhaustion_requires_setup_without_mesh():
    r = evaluate_fault_capability(
        FaultType.RESOURCE_EXHAUSTION,
        mesh_present=False,
        controller_healthy=True,
        run_rbac_ok=True,
        target_ok=True,
    )
    assert r.state == "requires_setup"
    assert r.arm_allowed is False
    assert r.can_prepare is True


def test_annotate_resource_exhaustion_ready_with_stresschaos_crd():
    exp = ChaosExperiment(
        name="ai-resource_exhaustion-cartservice",
        target=TargetSpec(type=TargetType.SERVICE, name="cartservice"),
        faults=[
            ResourceFaultSpec(
                fault_type=FaultType.RESOURCE_EXHAUSTION,
                duration="30s",
                cpu_percent=80,
            )
        ],
    )
    annotate_experiments_readiness(
        [exp],
        list_crds=lambda: ["networkchaos.chaos-mesh.org", "stresschaos.chaos-mesh.org"],
        check_controller=lambda: True,
        check_run_rbac=lambda: True,
        target_resolvable=True,
    )
    assert exp.readiness_state == "ready"


def test_annotate_resource_exhaustion_networkchaos_only_not_ready():
    """Contract: NetworkChaos CRD alone must not make StressChaos ready."""
    exp = ChaosExperiment(
        name="ai-resource_exhaustion-cartservice",
        target=TargetSpec(type=TargetType.SERVICE, name="cartservice"),
        faults=[ResourceFaultSpec(fault_type=FaultType.RESOURCE_EXHAUSTION, duration="30s")],
    )
    annotate_experiments_readiness(
        [exp],
        list_crds=lambda: ["networkchaos.chaos-mesh.org"],
        check_controller=lambda: True,
        check_run_rbac=lambda: True,
        target_resolvable=True,
    )
    assert exp.readiness_state == "requires_setup"
    assert any("stresschaos" in r.lower() for r in exp.readiness_reasons)


def test_annotate_resource_exhaustion_stress_rbac_denied():
    """NetworkChaos RBAC OK is insufficient; StressChaos verbs required."""
    exp = ChaosExperiment(
        name="ai-resource_exhaustion-cartservice",
        target=TargetSpec(type=TargetType.SERVICE, name="cartservice"),
        faults=[ResourceFaultSpec(fault_type=FaultType.RESOURCE_EXHAUSTION, duration="30s")],
    )

    def _rbac_for_fault(ft: FaultType) -> bool:
        return ft != FaultType.RESOURCE_EXHAUSTION

    annotate_experiments_readiness(
        [exp],
        list_crds=lambda: ["networkchaos.chaos-mesh.org", "stresschaos.chaos-mesh.org"],
        check_controller=lambda: True,
        check_run_rbac_for_fault=_rbac_for_fault,
        target_resolvable=True,
    )
    assert exp.readiness_state == "insufficient_permissions"
    assert any("rbac" in r.lower() or "permission" in r.lower() for r in exp.readiness_reasons)


def test_annotate_network_latency_unaffected_by_missing_stresschaos():
    exp = ChaosExperiment(
        name="ai-network_latency-cartservice",
        target=TargetSpec(type=TargetType.SERVICE, name="cartservice"),
        faults=[
            NetworkFaultSpec(
                fault_type=FaultType.NETWORK_LATENCY, duration="30s", latency="200ms"
            )
        ],
    )
    annotate_experiments_readiness(
        [exp],
        list_crds=lambda: ["networkchaos.chaos-mesh.org"],
        check_controller=lambda: True,
        check_run_rbac=lambda: True,
        target_resolvable=True,
    )
    assert exp.readiness_state == "ready"


def test_translator_maps_resource_exhaustion_to_apply_manifest():
    t = ChaosTranslator(inject_settings=None)
    plan = t._map_k8s_fault(
        TargetType.SERVICE,
        ResourceFaultSpec(
            fault_type=FaultType.RESOURCE_EXHAUSTION,
            duration="60s",
            cpu_percent=80,
        ),
        TargetSpec(type=TargetType.SERVICE, name="cartservice", namespace="default"),
        0,
    )
    assert plan.action == "apply_manifest"
    assert plan.params["render"] == "chaosmesh"
    assert plan.params["fault_type"] == "resource_exhaustion"


def test_write_chaosmesh_stress_cpu_structure(tmp_path):
    writer = ManifestWriter(output_dir=str(tmp_path))
    exp = ChaosExperiment(
        name="cm-cpu-stress",
        target=TargetSpec(
            type=TargetType.SERVICE,
            name="cartservice",
            namespace="default",
            selector={
                "app": "cartservice",
                "pinned_pod": _PIN.pod_name,
                "pod_uid": _PIN.pod_uid,
                "pod_ip": _PIN.pod_ip,
            },
        ),
        faults=[
            ResourceFaultSpec(
                fault_type=FaultType.RESOURCE_EXHAUSTION,
                duration="60s",
                cpu_percent=80,
            )
        ],
    )
    path = writer.write_chaosmesh(exp)
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    validate_stresschaos_doc_against_chart_2_6_3(doc, chart_tgz=_CHART_TGZ)
    assert doc["spec"]["mode"] == "all"
    assert doc["spec"]["selector"]["pods"]["default"] == [_PIN.pod_name]
    assert doc["spec"]["stressors"] == {"cpu": {"workers": 1, "load": 80}}
    assert "memory" not in doc["spec"]["stressors"]
    assert doc["metadata"]["labels"]["chaosgen.io/owned-by"] == "aio"
    assert doc["metadata"]["annotations"]["chaosgen.io/pinned-pod-name"] == _PIN.pod_name


def test_write_chaosmesh_stress_memory_only_structure(tmp_path):
    writer = ManifestWriter(output_dir=str(tmp_path))
    exp = ChaosExperiment(
        name="cm-mem-stress",
        target=TargetSpec(
            type=TargetType.SERVICE,
            name="cartservice",
            namespace="default",
            selector={
                "pinned_pod": _PIN.pod_name,
                "pod_uid": _PIN.pod_uid,
                "pod_ip": _PIN.pod_ip,
            },
        ),
        faults=[
            ResourceFaultSpec(
                fault_type=FaultType.RESOURCE_EXHAUSTION,
                duration="45s",
                memory_bytes="256MB",
            )
        ],
    )
    path = writer.write_chaosmesh(exp)
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    validate_stresschaos_doc_against_chart_2_6_3(doc, chart_tgz=_CHART_TGZ)
    assert doc["spec"]["stressors"] == {"memory": {"workers": 1, "size": "256MB"}}
    assert "cpu" not in doc["spec"]["stressors"]


def test_stresschaos_manifest_requires_pin():
    with pytest.raises(ValueError, match="pinned"):
        stresschaos_manifest(default_pr5_scenario())


def test_stresschaos_manifest_ownership_and_cpu():
    doc = stresschaos_manifest(default_pr5_scenario(), pinned=_PIN)
    validate_stresschaos_doc_against_chart_2_6_3(doc, chart_tgz=_CHART_TGZ)
    assert doc["kind"] == "StressChaos"
    assert doc["metadata"]["labels"]["chaosgen.io/owned-by"] == "aio"
    assert doc["metadata"]["labels"]["chaosgen.io/pinned-pod-uid"] == _PIN.pod_uid
    assert doc["spec"]["mode"] == "all"
    assert doc["spec"]["selector"]["pods"]["default"] == [_PIN.pod_name]
    assert doc["spec"]["stressors"]["cpu"]["load"] == 80
    assert doc["spec"]["duration"] == "120s"  # Option A locked


def test_validate_pr5_fault_rejects_bad_mode():
    with pytest.raises(ValueError, match="mode"):
        validate_pr5_fault(
            Pr5FaultSpec(mode="one", cpu_workers=1, cpu_load=80, duration="60s", duration_s=60.0)
        )


def test_validate_pr5_fault_rejects_duration_mismatch():
    with pytest.raises(ValueError, match="duration"):
        validate_pr5_fault(
            Pr5FaultSpec(cpu_workers=1, cpu_load=80, duration="60s", duration_s=30.0)
        )


def test_validate_pr5_fault_rejects_bad_load():
    with pytest.raises(ValueError, match="cpu_load"):
        validate_pr5_fault(
            Pr5FaultSpec(cpu_workers=1, cpu_load=101, duration="60s", duration_s=60.0)
        )


def test_load_pr5_scenario_yaml():
    path = Path("architecture/phase2/pr5-scenario.yaml")
    assert path.is_file()
    spec = load_pr5_scenario(path)
    assert spec.scenario_id.startswith("pr5-")
    assert spec.fault.kind == "StressChaos"
    assert spec.fault.duration == "120s"
    assert spec.fault.duration_s == 120.0
    assert spec.end_lab_separate is True


def test_pr5_scenario_yaml_roundtrip_defaults():
    raw = yaml.safe_load(Path("architecture/phase2/pr5-scenario.yaml").read_text(encoding="utf-8"))
    assert raw["fault"]["cpu_workers"] == 1
    assert raw["fault"]["cpu_load"] == 80
    assert "measure_during" in raw["flow"]


def test_cli_emit_refuses_missing_pin(capsys):
    code = pr5_main(["--emit-stresschaos", "--scenario", "architecture/phase2/pr5-scenario.yaml"])
    assert code == 2
    err = capsys.readouterr().err
    assert "pod-name" in err.lower() or "pin" in err.lower()


def test_cli_emit_refuses_partial_pin(capsys):
    code = pr5_main(
        [
            "--emit-stresschaos",
            "--pod-name",
            "cartservice-x",
            "--pod-uid",
            "ac8c21d8-11a0-447f-a9ae-21f3a3c9d38d",
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    err = captured.err.lower()
    assert "pod-ip" in err or "incomplete" in err


def test_cli_emit_demo_pin_flag(tmp_path):
    out = tmp_path / "demo.yaml"
    code = pr5_main(
        [
            "--emit-stresschaos",
            "--demo-pin",
            "--out",
            str(out),
            "--scenario",
            "architecture/phase2/pr5-scenario.yaml",
        ]
    )
    assert code == 0
    doc = yaml.safe_load(out.read_text(encoding="utf-8"))
    assert doc["metadata"]["annotations"].get("chaosgen.io/demo-pin") == "true"
    assert doc["metadata"]["annotations"]["chaosgen.io/pinned-pod-name"] == "cartservice-offline-pin"
    validate_stresschaos_doc_against_chart_2_6_3(doc, chart_tgz=_CHART_TGZ)
