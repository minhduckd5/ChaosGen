"""Lab Mesh PR2 — capability / readiness (adapter + dep + RBAC + target)."""

from __future__ import annotations

from unittest.mock import MagicMock

from chaosgen.schemas.faults import (
    ChaosExperiment,
    FaultType,
    NetworkFaultSpec,
    ResourceFaultSpec,
    TargetSpec,
    TargetType,
)
from chaosgen.schemas.scenarios import AdvisorReport
from chaosgen.ucal.capability import (
    annotate_experiments_readiness,
    evaluate_fault_capability,
    evaluate_target_injectable,
)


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


def test_network_latency_requires_setup_without_mesh():
    r = evaluate_fault_capability(
        FaultType.NETWORK_LATENCY,
        mesh_present=False,
        controller_healthy=True,
        run_rbac_ok=True,
        target_ok=True,
    )
    assert r.state == "requires_setup"
    assert r.can_prepare is True
    assert r.arm_allowed is False


def test_network_latency_crd_alone_not_ready():
    r = evaluate_fault_capability(
        FaultType.NETWORK_LATENCY,
        mesh_present=True,
        controller_healthy=None,
        run_rbac_ok=None,
        target_ok=True,
    )
    assert r.state == "requires_setup"
    assert r.arm_allowed is False


def test_network_latency_ready_full_contract():
    r = evaluate_fault_capability(
        FaultType.NETWORK_LATENCY,
        mesh_present=True,
        controller_healthy=True,
        run_rbac_ok=True,
        target_ok=True,
    )
    assert r.state == "ready"
    assert r.arm_allowed is True


def test_unverified_target_never_defaults_ready():
    r = evaluate_fault_capability(
        FaultType.NETWORK_LATENCY,
        mesh_present=True,
        controller_healthy=True,
        run_rbac_ok=True,
        target_ok=None,
        target_error="target selector/namespace not verified",
    )
    assert r.state == "requires_setup"
    assert r.arm_allowed is False


def test_evaluate_target_unprobed_is_false():
    ok, err = evaluate_target_injectable("cartservice", target_resolvable=None)
    assert ok is False
    assert err and "not verified" in err


def test_evaluate_target_blocked_namespace():
    ok, err = evaluate_target_injectable(
        "cartservice",
        namespace="kube-system",
        target_resolvable=True,
        blocked_namespaces=["kube-system"],
    )
    assert ok is False
    assert err and "blocked" in err


def test_controller_unhealthy_requires_setup():
    r = evaluate_fault_capability(
        FaultType.NETWORK_LATENCY,
        mesh_present=True,
        controller_healthy=False,
        controller_error="controller down",
        run_rbac_ok=True,
        target_ok=True,
    )
    assert r.state == "requires_setup"


def test_rbac_denied_insufficient_permissions():
    r = evaluate_fault_capability(
        FaultType.NETWORK_LATENCY,
        mesh_present=True,
        controller_healthy=True,
        run_rbac_ok=False,
        run_rbac_error="insufficient_permissions:denied",
        target_ok=True,
    )
    assert r.state == "insufficient_permissions"
    assert r.arm_allowed is False


def test_system_target_blocks_ready():
    r = evaluate_fault_capability(
        FaultType.NETWORK_LATENCY,
        mesh_present=True,
        controller_healthy=True,
        run_rbac_ok=True,
        target_ok=False,
        target_error="target 'coredns' is system/infra (non-injectable)",
    )
    assert r.state == "requires_setup"
    assert r.arm_allowed is False


def test_delete_pod_kill_ready_without_mesh():
    r = evaluate_fault_capability(
        FaultType.SERVICE_FAILURE,
        mesh_present=False,
        chaos_backend="delete_pod",
        target_ok=True,
    )
    assert r.state == "ready"


def test_annotate_requires_target_probe():
    exp = ChaosExperiment(
        name="ai-network_latency-cartservice",
        target=TargetSpec(type=TargetType.SERVICE, name="cartservice", namespace="default"),
        faults=[
            NetworkFaultSpec(fault_type=FaultType.NETWORK_LATENCY, duration="30s", latency="200ms")
        ],
    )
    # No target probe → non-ready even with Mesh deps OK
    annotate_experiments_readiness(
        [exp],
        list_crds=lambda: ["networkchaos.chaos-mesh.org"],
        check_controller=lambda: True,
        check_run_rbac=lambda: True,
    )
    assert exp.readiness_state == "requires_setup"
    assert any("not verified" in r or "no_target" in r for r in exp.readiness_reasons)

    annotate_experiments_readiness(
        [exp],
        list_crds=lambda: ["networkchaos.chaos-mesh.org"],
        check_controller=lambda: True,
        check_run_rbac=lambda: True,
        target_resolvable=True,
    )
    assert exp.readiness_state == "ready"


def test_annotate_resolve_target_zero_pods():
    exp = ChaosExperiment(
        name="ai-network_latency-ghost",
        target=TargetSpec(type=TargetType.SERVICE, name="ghost", namespace="default"),
        faults=[
            NetworkFaultSpec(fault_type=FaultType.NETWORK_LATENCY, duration="30s", latency="200ms")
        ],
    )
    annotate_experiments_readiness(
        [exp],
        list_crds=lambda: ["networkchaos.chaos-mesh.org"],
        check_controller=lambda: True,
        check_run_rbac=lambda: True,
        resolve_target=lambda _e: False,
    )
    assert exp.readiness_state == "requires_setup"
    assert any("not resolvable" in r for r in exp.readiness_reasons)


def test_annotate_resource_exhaustion():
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


def test_annotate_resource_exhaustion_ready_with_stresschaos():
    exp = ChaosExperiment(
        name="ai-resource_exhaustion-cartservice",
        target=TargetSpec(type=TargetType.SERVICE, name="cartservice"),
        faults=[ResourceFaultSpec(fault_type=FaultType.RESOURCE_EXHAUSTION, duration="30s")],
    )
    annotate_experiments_readiness(
        [exp],
        list_crds=lambda: ["networkchaos.chaos-mesh.org", "stresschaos.chaos-mesh.org"],
        check_controller=lambda: True,
        check_run_rbac=lambda: True,
        target_resolvable=True,
    )
    assert exp.readiness_state == "ready"


def test_annotate_system_target():
    exp = ChaosExperiment(
        name="ai-network_latency-coredns",
        target=TargetSpec(type=TargetType.SERVICE, name="coredns", namespace="kube-system"),
        faults=[
            NetworkFaultSpec(fault_type=FaultType.NETWORK_LATENCY, duration="30s", latency="200ms")
        ],
    )
    annotate_experiments_readiness(
        [exp],
        list_crds=lambda: ["networkchaos.chaos-mesh.org"],
        check_controller=lambda: True,
        check_run_rbac=lambda: True,
        target_resolvable=True,
    )
    assert exp.readiness_state == "requires_setup"
    assert any("coredns" in r or "system" in r.lower() for r in exp.readiness_reasons)


def test_catalog_queue_path_annotates_readiness():
    from chaosgen.orchestrator import ChaosOrchestrator
    import chaosgen.ucal.capability as cap

    orch = ChaosOrchestrator()
    exp = ChaosExperiment(
        name="catalog-network-latency",
        target=TargetSpec(type=TargetType.SERVICE, name="cartservice", namespace="default"),
        faults=[
            NetworkFaultSpec(fault_type=FaultType.NETWORK_LATENCY, duration="30s", latency="200ms")
        ],
    )
    original = cap.annotate_experiments_readiness

    def _annotate(exps, **kwargs):
        return original(
            exps,
            list_crds=lambda: ["networkchaos.chaos-mesh.org"],
            check_controller=lambda: True,
            check_run_rbac=lambda: True,
            target_resolvable=True,
        )

    cap.annotate_experiments_readiness = _annotate  # type: ignore[assignment]
    try:
        orch.run_ai_experiment(
            AdvisorReport(anomalies_found=0, generated_experiments=[exp])
        )
    finally:
        cap.annotate_experiments_readiness = original  # type: ignore[assignment]

    queued = orch.pending_experiments[0]
    assert queued.readiness_state == "ready"


def test_approve_fresh_probe_blocks_capability_drift():
    from chaosgen.orchestrator import ChaosOrchestrator
    import chaosgen.ucal.capability as cap

    orch = ChaosOrchestrator()
    exp = ChaosExperiment(
        name="ai-network_latency-cart",
        target=TargetSpec(type=TargetType.SERVICE, name="cartservice", namespace="default"),
        faults=[
            NetworkFaultSpec(fault_type=FaultType.NETWORK_LATENCY, duration="30s", latency="200ms")
        ],
    )
    # MODIFIED: drift test enters the Arm gate with a valid target baseline.
    exp.steady_state_check = {"http_health": {"url": "http://cartservice/health"}}
    calls = {"n": 0}
    original = cap.annotate_experiments_readiness

    def _annotate(exps, **kwargs):
        calls["n"] += 1
        present = calls["n"] == 1
        return original(
            exps,
            list_crds=lambda: ["networkchaos.chaos-mesh.org"] if present else [],
            check_controller=lambda: True,
            check_run_rbac=lambda: True,
            target_resolvable=True,
        )

    cap.annotate_experiments_readiness = _annotate  # type: ignore[assignment]
    try:
        orch.run_ai_experiment(
            AdvisorReport(anomalies_found=1, generated_experiments=[exp])
        )
        assert orch.pending_experiments[0].readiness_state == "ready"
        orch.approve_experiment = MagicMock()  # type: ignore[method-assign]
        result = orch.approve_and_run(0)
    finally:
        cap.annotate_experiments_readiness = original  # type: ignore[assignment]

    assert result["ran"] is False
    assert "Arm blocked" in (result.get("reason") or "")
    assert orch.pending_experiments[0].readiness_state == "requires_setup"


def test_approve_blocks_when_target_probe_fails():
    """Approve path must re-probe target; zero matches → non-ready."""
    from chaosgen.orchestrator import ChaosOrchestrator
    import chaosgen.ucal.capability as cap

    orch = ChaosOrchestrator()
    exp = ChaosExperiment(
        name="ai-net-missing-pods",
        target=TargetSpec(type=TargetType.SERVICE, name="cartservice", namespace="default"),
        faults=[
            NetworkFaultSpec(fault_type=FaultType.NETWORK_LATENCY, duration="30s", latency="200ms")
        ],
    )
    # MODIFIED: selector drift is evaluated after baseline authorization.
    exp.steady_state_check = {"http_health": {"url": "http://cartservice/health"}}
    calls = {"n": 0}
    original = cap.annotate_experiments_readiness

    def _annotate(exps, **kwargs):
        calls["n"] += 1
        return original(
            exps,
            list_crds=lambda: ["networkchaos.chaos-mesh.org"],
            check_controller=lambda: True,
            check_run_rbac=lambda: True,
            # queue: resolvable; approve: not
            target_resolvable=(calls["n"] == 1),
        )

    cap.annotate_experiments_readiness = _annotate  # type: ignore[assignment]
    try:
        orch.run_ai_experiment(
            AdvisorReport(anomalies_found=1, generated_experiments=[exp])
        )
        assert orch.pending_experiments[0].readiness_state == "ready"
        orch.approve_experiment = MagicMock()  # type: ignore[method-assign]
        result = orch.approve_and_run(0)
    finally:
        cap.annotate_experiments_readiness = original  # type: ignore[assignment]

    assert result["ran"] is False
    assert orch.pending_experiments[0].readiness_state == "requires_setup"


def test_target_probe_strips_pr4_pin_metadata_from_label_selector(monkeypatch):
    """Pin fields must not be sent as Kubernetes label selectors (live Arm block root cause)."""
    from types import SimpleNamespace

    import chaosgen.ucal.capability as cap

    captured: dict[str, str] = {}

    class _Items:
        # MODIFIED: selector match is actionable only for a Running, Ready pod.
        items = [SimpleNamespace(
            metadata=SimpleNamespace(deletion_timestamp=None),
            status=SimpleNamespace(
                phase="Running",
                conditions=[SimpleNamespace(type="Ready", status="True")],
            ),
        )]

    class _ClientMod:
        class CoreV1Api:
            def __init__(self, _api_client):
                pass

            def list_namespaced_pod(self, ns, label_selector=None, _request_timeout=10):
                captured["ns"] = ns
                captured["label_selector"] = label_selector or ""
                return _Items()

    class _Backend:
        def __init__(self, **_kwargs):
            pass

        def _client(self):
            return object()

    monkeypatch.setattr(
        "chaosgen.modules.k8s_native.NativeK8sBackend",
        _Backend,
    )
    import sys

    # MODIFIED: Keep the fake Kubernetes modules scoped to this test.
    monkeypatch.setitem(sys.modules, "kubernetes", SimpleNamespace(client=_ClientMod))
    monkeypatch.setitem(sys.modules, "kubernetes.client", _ClientMod)

    settings = SimpleNamespace(
        inject=SimpleNamespace(
            enabled=True,
            kubeconfig=None,
            context=None,
            default_namespace="default",
            label_key="app",
        )
    )
    target = TargetSpec(
        type=TargetType.SERVICE,
        name="cartservice",
        namespace="default",
        selector={
            "app": "cartservice",
            "pinned_pod": "cartservice-776d548597-57gdf",
            "pod_uid": "ac8c21d8-11a0-447f-a9ae-21f3a3c9d38d",
            "pod_ip": "10.42.2.51",
        },
    )
    probe = cap.default_target_probe_from_settings(settings, target)
    assert probe is not None
    assert probe() is True
    assert captured["label_selector"] == "app=cartservice"
    assert "pinned_pod" not in captured["label_selector"]
    assert "pod_uid" not in captured["label_selector"]
    assert "pod_ip" not in captured["label_selector"]


def test_target_probe_rejects_pending_pod(monkeypatch):
    # MODIFIED: a Pending loadgenerator pod must not satisfy target inventory.
    from types import SimpleNamespace
    import sys
    import chaosgen.ucal.capability as cap

    class _ClientMod:
        class CoreV1Api:
            def __init__(self, _api_client):
                pass

            def list_namespaced_pod(self, *_args, **_kwargs):
                pod = SimpleNamespace(
                    metadata=SimpleNamespace(deletion_timestamp=None),
                    status=SimpleNamespace(phase="Pending", conditions=[]),
                )
                return SimpleNamespace(items=[pod])

    class _Backend:
        def __init__(self, **_kwargs):
            pass

        def _client(self):
            return object()

    monkeypatch.setattr("chaosgen.modules.k8s_native.NativeK8sBackend", _Backend)
    monkeypatch.setitem(sys.modules, "kubernetes", SimpleNamespace(client=_ClientMod))
    monkeypatch.setitem(sys.modules, "kubernetes.client", _ClientMod)
    settings = SimpleNamespace(inject=SimpleNamespace(
        enabled=True, kubeconfig=None, context=None,
        default_namespace="default", label_key="app",
    ))
    target = TargetSpec(type=TargetType.SERVICE, name="loadgenerator", namespace="default")
    probe = cap.default_target_probe_from_settings(settings, target)
    assert probe is not None
    assert probe() is False


def test_live_readiness_rejects_unclassified_target_even_with_healthy_mesh():
    # MODIFIED: selector and Mesh health do not imply permission to Arm.
    from chaosgen.config.settings import ChaosGenSettings

    settings = ChaosGenSettings()
    settings.inject.enabled = True
    experiment = ChaosExperiment(
        name="ai-resource_exhaustion-loadgenerator",
        target=TargetSpec(type=TargetType.SERVICE, name="loadgenerator", namespace="default"),
        faults=[NetworkFaultSpec(
            fault_type=FaultType.NETWORK_LATENCY, duration="30s", latency="200ms",
        )],
    )
    annotate_experiments_readiness(
        [experiment], settings=settings,
        list_crds=lambda: ["networkchaos.chaos-mesh.org"],
        check_controller=lambda: True,
        check_run_rbac=lambda: True,
        target_resolvable=True,
    )
    assert experiment.readiness_state == "requires_setup"
    assert any("no verified workload role" in reason for reason in experiment.readiness_reasons)
