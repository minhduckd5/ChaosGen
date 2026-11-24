"""Regression checks for live CRI selection and Chaos Mesh effect evidence."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from chaosgen.lab.live_bind import (
    CommandResult,
    probe_chaos_daemon_config,
    probe_chaos_daemon_runtime,
)
from chaosgen.orchestrator import ChaosOrchestrator
from chaosgen.schemas.faults import ChaosExperiment, FaultType, NetworkFaultSpec, TargetSpec, TargetType
from chaosgen.storage.audit import AuditStore, TargetClusterContext
from chaosgen.ucal.translator import ActionPlan


# --- START MODIFICATION ---
# Detect the target CRI before Helm can create a daemon with Docker defaults.
def test_k3s_runtime_probe_uses_containerd_socket():
    nodes = {
        "items": [
            {"status": {"nodeInfo": {
                "containerRuntimeVersion": "containerd://2.3.2-k3s2",
                "kubeletVersion": "v1.36.3+k3s1",
            }}},
        ]
    }
    runtime = probe_chaos_daemon_runtime(
        lambda _argv, _timeout: CommandResult(0, json.dumps(nodes)),
        kubeconfig="C:/kubeconfig",
        context="default",
    )
    assert runtime == ("containerd", "/run/k3s/containerd/containerd.sock")


def test_mixed_runtime_probe_refuses_prepare():
    nodes = {"items": [
        {"status": {"nodeInfo": {"containerRuntimeVersion": "containerd://1", "kubeletVersion": "v1+k3s"}}},
        {"status": {"nodeInfo": {"containerRuntimeVersion": "docker://1", "kubeletVersion": "v1"}}},
    ]}
    with pytest.raises(RuntimeError, match="mixed node runtimes"):
        probe_chaos_daemon_runtime(
            lambda _argv, _timeout: CommandResult(0, json.dumps(nodes)),
            kubeconfig="C:/kubeconfig",
            context="default",
        )


def test_post_install_daemon_config_rejects_docker():
    ds = {"spec": {"template": {"spec": {
        "containers": [{"name": "chaos-daemon", "command": [
            "chaos-daemon", "--runtime", "docker", "--runtime-socket-path", "/host-run/docker.sock",
        ], "volumeMounts": [{"name": "socket-path", "mountPath": "/host-run"}]}],
        "volumes": [{"name": "socket-path", "hostPath": {"path": "/var/run"}}],
    }}}, "status": {"desiredNumberScheduled": 3, "numberReady": 3}}
    ok, reason = probe_chaos_daemon_config(
        lambda _argv, _timeout: CommandResult(0, json.dumps(ds)),
        kubeconfig="C:/kubeconfig", context="default", namespace="chaos-mesh",
        expected=("containerd", "/run/k3s/containerd/containerd.sock"),
    )
    assert ok is False
    assert "differs" in reason


def test_created_cr_without_injected_count_is_failure():
    cr = {
        "metadata": {"uid": "uid-1", "labels": {"chaosgen.io/run-id": "run-1"},
                     "deletionTimestamp": "2026-09-23T10:27:18Z"},
        "status": {
            "conditions": [{"type": "AllInjected", "status": "False"}],
            "experiment": {"desiredPhase": "Stop", "containerRecords": [{
                "id": "default/cartservice-1", "injectedCount": 0,
                "events": [{"operation": "Apply", "type": "Failed",
                            "message": "expected docker:// but got container"}],
            }]},
        },
    }
    native = SimpleNamespace(
        get_chaos_object=lambda *_args: cr,
        ownership_matches=lambda _obj, run_id: run_id == "run-1",
    )
    orch = ChaosOrchestrator()
    orch.get_module = lambda _name: SimpleNamespace(_native=native)
    result = orch._await_chaos_injected({
        "kind": "NetworkChaos", "name": "fallback-cartservice-c2-network-latency-0",
        "namespace": "default", "uid": "uid-1", "run_id": "run-1",
    })
    assert result["success"] is False
    assert "expected docker://" in result["error"]


def test_all_injected_with_record_confirms_effect():
    cr = {
        "metadata": {"uid": "uid-1"},
        "status": {
            "conditions": [{"type": "AllInjected", "status": "True"}],
            "experiment": {"containerRecords": [{"id": "default/cartservice-1", "injectedCount": 1}]},
        },
    }
    native = SimpleNamespace(
        get_chaos_object=lambda *_args: cr,
        ownership_matches=lambda _obj, run_id: run_id == "run-1",
    )
    orch = ChaosOrchestrator()
    orch.get_module = lambda _name: SimpleNamespace(_native=native)
    result = orch._await_chaos_injected({
        "kind": "NetworkChaos", "name": "n1", "namespace": "default",
        "uid": "uid-1", "run_id": "run-1",
    })
    assert result == {"success": True, "injected_records": 1, "injected_pods": ["default/cartservice-1"]}


def test_apply_ack_without_injection_emits_failure_and_rolls_back(tmp_path, monkeypatch):
    """The operator path must not turn a created CR into a success audit row."""
    orch = ChaosOrchestrator()
    monkeypatch.chdir(tmp_path)
    kubeconfig = tmp_path / "invented-kubeconfig.yaml"
    kubeconfig.write_text("apiVersion: v1\nkind: Config\nclusters: []\ncontexts: []\nusers: []\n", encoding="utf-8")
    orch.set_audit_context(actor="test-operator", audit_store=AuditStore(tmp_path / "audit.jsonl"))
    orch.current_experiment = ChaosExperiment(
        name="fallback-cartservice-c2",
        target=TargetSpec(type=TargetType.SERVICE, name="cartservice", namespace="default"),
        faults=[NetworkFaultSpec(fault_type=FaultType.NETWORK_LATENCY,
                                 duration="1s", latency="200ms")],
    )
    orch._run_id = "run-1"
    orch._cg_settings.inject.dry_run = False
    orch._audit_target_context = lambda: TargetClusterContext(
        kube_context="default", kube_namespace="default", environment_hint="kubernetes"
    )
    orch.translator.translate = lambda _exp: [ActionPlan(
        tool_name="kubectl-chaos", action="apply_manifest", params={"fault_index": 0}
    )]
    orch.get_module = lambda _name: SimpleNamespace(kubeconfig=str(kubeconfig))
    orch.execute_action = lambda *_args: {"success": True, "uid": "uid-1"}
    orch._resolve_manifest_tracking = lambda declared, _result: {
        **declared, "uid": "uid-1", "ownership": "apply_verified"
    }
    orch._await_chaos_injected = lambda _tracked: {
        "success": False, "error": "expected docker:// but got container"
    }
    rolled_back: list[bool] = []
    orch.trigger_rollback = lambda: rolled_back.append(True)
    path = tmp_path / "fault.yaml"
    path.write_text(
        "apiVersion: chaos-mesh.org/v1alpha1\nkind: NetworkChaos\n"
        "metadata:\n  name: fallback-cartservice-c2-network-latency-0\n"
        "  namespace: default\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "chaosgen.advisor.manifest_writer.ManifestWriter.write_chaosmesh_fault",
        lambda *_args, **_kwargs: path,
    )
    orch._execute_injection()
    finished = [e for e in orch.audit_store.read_events() if e.event_type == "inject_finished"]
    assert len(finished) == 1
    assert finished[0].outcome == "failure"
    # the fault never took effect on the container: an error, not a partly held claim
    assert orch.last_outcome == "ERROR"
    assert finished[0].notes.endswith("error: expected docker:// but got container")
    assert rolled_back == [True]
# --- END MODIFICATION ---
