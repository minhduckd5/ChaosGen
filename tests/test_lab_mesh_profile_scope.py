"""Lab Mesh per Kubernetes profile: own ledger, tunnelled kubectl/helm, Chaos Mesh scope. Mock runners only."""

from __future__ import annotations

import json
import threading
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from chaosgen.api.app import create_app
from chaosgen.config.settings import KubernetesConnectProfile, MeshScopeSettings
from chaosgen.lab import live_bind
from chaosgen.lab.live_bind import (
    CommandResult,
    HelmResolution,
    mesh_scope_install_args,
    probe_chaos_daemon_runtime,
    cluster_ledger_path,
    tunnel_command_runner,
)
from chaosgen.lab.mesh_session import MeshSessionStore
from chaosgen.orchestrator import ChaosOrchestrator
from tests.test_lab_mesh_live_bind import FP_KEY, MANIFEST, SESSION_ID, _ns_items, _ready_ledger

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

PID = "e4160290662c"


def test_mesh_scope_accepts_comma_text_dedupes_and_rejects_bad_names():
    scope = MeshScopeSettings(namespaces=" lab-modulith, lab-modulith ,", daemon_nodes=["node4"])
    assert scope.namespaces == ["lab-modulith"]
    assert scope.daemon_nodes == ["node4"]
    with pytest.raises(ValidationError):
        MeshScopeSettings(namespaces=["Lab_Modulith"])
    with pytest.raises(ValidationError):
        MeshScopeSettings(daemon_nodes=["node4; rm -rf /"])
    assert KubernetesConnectProfile(name="x").mesh.namespaces == []


def test_empty_scope_adds_no_install_args_and_full_scope_pins_filter_and_affinity():
    assert mesh_scope_install_args(MeshScopeSettings()) == []
    args = mesh_scope_install_args(MeshScopeSettings(namespaces=["lab-monolith"], daemon_nodes=["node4"]))
    assert args[:2] == ["--set", "controllerManager.enableFilterNamespace=true"]
    assert args[2] == "--set-json"
    affinity = json.loads(args[3].split("=", 1)[1])
    term = affinity["nodeAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"]["nodeSelectorTerms"][0]
    assert term["matchExpressions"][0] == {"key": "kubernetes.io/hostname", "operator": "In", "values": ["node4"]}


def test_cluster_ledger_is_shared_per_cluster_and_reuses_the_boutique_ledger(tmp_path: Path, monkeypatch):
    default = tmp_path / "mesh_lab_session.json"
    monkeypatch.setattr("chaosgen.lab.mesh_session.default_ledger_path", lambda: default)
    school = cluster_ledger_path("https://school:6443|uid-1")
    assert school.parent == tmp_path and school != default
    assert cluster_ledger_path("https://school:6443|uid-1") == school
    assert cluster_ledger_path("https://other:6443|uid-2") != school
    _ready_ledger(default)
    assert cluster_ledger_path(FP_KEY) == default


def _node(name: str, runtime: str = "containerd://1.7.2") -> dict:
    return {"metadata": {"labels": {"kubernetes.io/hostname": name}},
            "status": {"nodeInfo": {"containerRuntimeVersion": runtime, "kubeletVersion": "v1.30.0"}}}


def test_runtime_probe_reads_only_the_daemon_nodes():
    nodes = {"items": [_node("node4"), _node("node1", "docker://24")]}
    run = lambda argv, t: CommandResult(0, json.dumps(nodes))  # noqa: E731
    with pytest.raises(RuntimeError, match="mixed"):
        probe_chaos_daemon_runtime(run, kubeconfig="k", context="c")
    assert probe_chaos_daemon_runtime(run, kubeconfig="k", context="c", only_nodes=["node4"]) == (
        "containerd", "/run/containerd/containerd.sock")
    with pytest.raises(RuntimeError, match="not in the cluster"):
        probe_chaos_daemon_runtime(run, kubeconfig="k", context="c", only_nodes=["node9"])


def test_tunnel_runner_points_kubectl_and_helm_at_the_forward_but_not_config_view(monkeypatch):
    leased: list[object] = []

    @contextmanager
    def lease(config):
        leased.append(config)
        yield SimpleNamespace(api_port=40123)

    monkeypatch.setattr("chaosgen.modules.profile_tunnel.TUNNELS", SimpleNamespace(lease=lease))
    monkeypatch.setattr("chaosgen.modules.profile_tunnel.config_from_profile", lambda saved: SimpleNamespace(
        kubeconfig="k.yaml", context="ctx"))
    monkeypatch.setattr("chaosgen.modules.profile_tunnel.kubeconfig_tls_name", lambda kc, ctx: "kubernetes")
    seen: list[list[str]] = []
    run = tunnel_command_runner(lambda argv, t: seen.append(list(argv)) or CommandResult(0),
                                SimpleNamespace(model_dump=lambda mode: {}))
    run(["kubectl", "--kubeconfig", "k.yaml", "get", "ns"], 30)
    run(["kubectl", "--kubeconfig", "k.yaml", "config", "view", "--minify"], 30)
    run(["C:/tools/helm.exe", "status", "chaos-mesh"], 30)
    assert seen[0][:5] == ["kubectl", "--server", "https://127.0.0.1:40123", "--tls-server-name", "kubernetes"]
    assert "--server" not in seen[1]
    assert seen[2][-4:] == ["--kube-apiserver", "https://127.0.0.1:40123", "--kube-tls-server-name", "kubernetes"]
    assert len(leased) == 3


def _scoped_profile(kubeconfig: str) -> KubernetesConnectProfile:
    return KubernetesConnectProfile(profile_id=PID, name="school-modulith", kubeconfig=kubeconfig, context="school",
                                    mesh={"namespaces": ["lab-modulith"], "daemon_nodes": ["node4"]})


SCHOOL_FP = "https://10.60.0.10:6443|0f1e2d3c-0000-4000-8000-000000000001"


def _scoped_runner(calls: list[list[str]]):
    def runner(argv, _timeout):
        args = [str(a) for a in argv]
        calls.append(args)
        text = " ".join(args)
        if "jsonpath={.clusters[0].cluster.server}" in text:
            return CommandResult(0, SCHOOL_FP.split("|")[0])
        if "kube-system" in text:
            return CommandResult(0, SCHOOL_FP.split("|")[1])
        if "annotate" in args:
            return CommandResult(0, "namespace/lab-modulith annotated")
        if "nodes" in args and "json" in args:
            return CommandResult(0, json.dumps({"items": [_node("node4"), _node("node1", "docker://24")]}))
        if "daemonset" in args and "chaos-daemon" in args:
            return CommandResult(0, json.dumps({
                "spec": {"template": {"spec": {
                    "containers": [{"name": "chaos-daemon", "command": [
                        "chaos-daemon", "--runtime", "containerd", "--runtime-socket-path", "/host-run/containerd.sock",
                    ], "volumeMounts": [{"name": "socket-path", "mountPath": "/host-run"}]}],
                    "volumes": [{"name": "socket-path", "hostPath": {"path": "/run/containerd"}}],
                }}},
                "status": {"desiredNumberScheduled": 1, "numberReady": 1},
            }))
        if "status" in args:
            return CommandResult(1, "", "Error: release: not found")
        if "upgrade" in args:
            return CommandResult(0, "deployed")
        if "-o" in args and args[args.index("-o") + 1] == "name":
            return CommandResult(0, "")
        if "manifest" in args:
            return CommandResult(0, MANIFEST)
        if "stresschaos" in text:
            return CommandResult(0, json.dumps({"items": []}))
        if "crd" in args:
            return CommandResult(0, json.dumps({"items": [
                {"kind": "CustomResourceDefinition", "metadata": {"name": "stresschaos.chaos-mesh.org"}}]}))
        if "deploy,ds,sts,svc,cm" in text:
            return CommandResult(0, json.dumps({"items": _ns_items()}))
        if "-o" in args and args[args.index("-o") + 1] == "json":
            return CommandResult(0, json.dumps({"items": []}))
        raise AssertionError(text)

    return runner


def _client(tmp_path: Path, monkeypatch, runner):
    kubeconfig = tmp_path / "kubeconfig"
    kubeconfig.write_text("apiVersion: v1\nkind: Config\n", encoding="utf-8")
    default_ledger = tmp_path / "mesh_lab_session.json"
    monkeypatch.setattr("chaosgen.lab.mesh_session.default_ledger_path", lambda: default_ledger)
    real_bind = live_bind.bind_from_orchestrator

    def _bind(orch, profile_id=None):
        return real_bind(orch, command_runner=runner, profile_id=profile_id,
                         helm_resolution=HelmResolution(path=str(tmp_path / "helm-mock"), searched=["test"]),
                         cli_worker_probe=lambda: [], orphan_rows=[], list_chaos_crs=lambda: [])

    monkeypatch.setattr("chaosgen.api.routes.lab_mesh.bind_from_orchestrator", _bind)
    orch = ChaosOrchestrator()
    boutique = KubernetesConnectProfile(profile_id="boutiq01aaaa", name="boutique", kubeconfig=str(kubeconfig),
                                        context="default")
    orch._cg_settings = SimpleNamespace(connect=SimpleNamespace(
        kubernetes_profiles=[boutique, _scoped_profile(str(kubeconfig))], active_kubernetes_profile_id="boutiq01aaaa"))
    app = create_app(orchestrator=orch, mutating_lock=threading.Lock())
    return TestClient(app), orch, default_ledger


def test_unknown_profile_is_unavailable_and_binds_nothing(tmp_path: Path, monkeypatch):
    client, orch, _ = _client(tmp_path, monkeypatch, _scoped_runner([]))
    with client:
        body = client.get("/v1/lab/mesh", params={"system": "nope00000000"}).json()
    assert body["state"] == "unavailable"
    assert "no kubernetes connect profile with that id" in body["binding"]["reasons"]
    assert getattr(orch, "_mesh_lab_session", None) is None


def test_scoped_prepare_annotates_first_installs_with_scope_and_keeps_the_boutique_ledger(tmp_path: Path, monkeypatch):
    calls: list[list[str]] = []
    client, orch, default_ledger = _client(tmp_path, monkeypatch, _scoped_runner(calls))
    _ready_ledger(default_ledger)
    boutique_before = default_ledger.read_text(encoding="utf-8")
    with client:
        status = client.get("/v1/lab/mesh", params={"system": PID}).json()
        assert status["binding"]["profile_id"] == PID
        assert status["state"] == "absent"
        resp = client.post("/v1/lab/mesh/prepare", params={"system": PID}, headers={"X-Operator-Name": "lab-op"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["prepared"] is True
    assert body["recompile"] == {"triggered": False, "reason": "not_active_profile", "ready": 0}
    annotate = next(i for i, c in enumerate(calls) if "annotate" in c)
    upgrade = next(i for i, c in enumerate(calls) if "upgrade" in c)
    assert annotate < upgrade
    assert calls[annotate][-3:] == ["lab-modulith", "chaos-mesh.org/inject=enabled", "--overwrite"]
    assert "controllerManager.enableFilterNamespace=true" in calls[upgrade]
    assert any(part.startswith("chaosDaemon.affinity=") and "node4" in part for part in calls[upgrade])
    assert "chaosDaemon.runtime=containerd" in calls[upgrade]
    scoped = MeshSessionStore(cluster_ledger_path(SCHOOL_FP)).load()
    assert scoped is not None and scoped.state == "ready" and scoped.session_id != SESSION_ID
    assert scoped.fingerprint_key == SCHOOL_FP
    assert default_ledger.read_text(encoding="utf-8") == boutique_before
    assert getattr(orch, "_mesh_lab_session", None) is None


def _cr_runner(crd_names: str):
    def run(argv, _t):
        if "crd" in argv:
            return CommandResult(0, crd_names)
        return CommandResult(1, "", 'error: the server doesn\'t have a resource type "stresschaos"')
    return run


def test_cluster_without_any_chaos_crd_has_no_experiment_crs():
    assert live_bind._kubectl_chaos_crs(_cr_runner("customresourcedefinition.apiextensions.k8s.io/x.example.org\n"),
                                        kubeconfig="k", context="c") == []


def test_partial_chaos_crds_still_fail_closed():
    with pytest.raises(RuntimeError):
        live_bind._kubectl_chaos_crs(_cr_runner("customresourcedefinition.apiextensions.k8s.io/podchaos.chaos-mesh.org\n"),
                                     kubeconfig="k", context="c")
