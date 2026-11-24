"""Live End-lab binding: mock command runner, no cluster mutate."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from chaosgen.api.app import create_app
from chaosgen.lab.live_bind import (
    BindingAssessment,
    CommandResult,
    HelmResolution,
    classify_release_inventory,
    collect_active_run_evidence,
)
from chaosgen.lab.mesh_session import MeshSessionRecord, MeshSessionStore
from chaosgen.orchestrator import ChaosOrchestrator

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

SESSION_ID = "5103e10c-87e0-46ea-88f8-5b657fa9e70c"
FP_KEY = "https://10.50.1.210:6443|13947dc5-b07f-469f-a7f7-a000a4215b0b"
MANIFEST = """
apiVersion: v1
kind: Service
metadata:
  name: chaos-dashboard
  namespace: chaos-mesh
  labels:
    app.kubernetes.io/managed-by: Helm
    app.kubernetes.io/instance: chaos-mesh
---
apiVersion: admissionregistration.k8s.io/v1
kind: MutatingWebhookConfiguration
metadata:
  name: chaos-mesh-mutation
  labels:
    chaosgen.io/owned-by: aio
    app.kubernetes.io/instance: chaos-mesh
---
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRole
metadata:
  name: chaos-mesh-chaos-dashboard-cluster-level
  labels:
    chaosgen.io/owned-by: aio
    app.kubernetes.io/instance: chaos-mesh
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: chaos-controller-manager
  namespace: chaos-mesh
  labels:
    chaosgen.io/owned-by: aio
    app.kubernetes.io/instance: chaos-mesh
"""


def _ns_items() -> list[dict]:
    return [
        {
            "kind": "Service",
            "metadata": {
                "name": "chaos-dashboard",
                "namespace": "chaos-mesh",
                "labels": {
                    "app.kubernetes.io/managed-by": "Helm",
                    "app.kubernetes.io/instance": "chaos-mesh",
                },
            },
        },
        {
            "kind": "Deployment",
            "metadata": {
                "name": "chaos-controller-manager",
                "namespace": "chaos-mesh",
                "labels": {"chaosgen.io/owned-by": "aio"},
            },
            "status": {"replicas": 3, "readyReplicas": 3},
        },
    ]


def _cluster_items() -> list[dict]:
    return [
        {
            "kind": "MutatingWebhookConfiguration",
            "metadata": {
                "name": "chaos-mesh-mutation",
                "labels": {"chaosgen.io/owned-by": "aio"},
            },
        },
        {
            "kind": "ClusterRole",
            "metadata": {
                "name": "chaos-mesh-chaos-dashboard-cluster-level",
                "labels": {"chaosgen.io/owned-by": "aio"},
            },
        },
    ]


def test_unlabeled_manifest_service_is_release_owned_not_foreign():
    inv = classify_release_inventory(
        release_name="chaos-mesh",
        namespace="chaos-mesh",
        lab_session_id=SESSION_ID,
        manifest_text=MANIFEST,
        live_objects=_ns_items() + _cluster_items(),
        chaos_crs=[],
        crds=[
            {
                "kind": "CustomResourceDefinition",
                "metadata": {"name": "stresschaos.chaos-mesh.org"},
            }
        ],
    )
    assert inv["foreign_workloads"] is False
    assert inv["release_owned_unlabeled"] == [
        {"kind": "Service", "name": "chaos-dashboard", "namespace": "chaos-mesh"}
    ]
    kinds = {(row["kind"], row["name"]) for row in inv["planned_removal"]}
    assert ("Service", "chaos-dashboard") in kinds
    assert ("MutatingWebhookConfiguration", "chaos-mesh-mutation") in kinds
    assert ("ClusterRole", "chaos-mesh-chaos-dashboard-cluster-level") in kinds
    assert all(row["kind"] != "CustomResourceDefinition" for row in inv["planned_removal"])
    assert any(row["reason"] == "crd_helm_retain" for row in inv["retained"])


def test_namespace_defaults_and_leader_configmap_do_not_block():
    extras = [
        {
            "kind": "ConfigMap",
            "metadata": {"name": "kube-root-ca.crt", "namespace": "chaos-mesh"},
        },
        {
            "kind": "ServiceAccount",
            "metadata": {"name": "default", "namespace": "chaos-mesh"},
        },
        {
            "kind": "ConfigMap",
            "metadata": {
                "name": "chaos-mesh",
                "namespace": "chaos-mesh",
                "annotations": {
                    "control-plane.alpha.kubernetes.io/leader": (
                        '{"holderIdentity":"chaos-controller-manager-abc"}'
                    )
                },
            },
        },
    ]
    inv = classify_release_inventory(
        release_name="chaos-mesh",
        namespace="chaos-mesh",
        lab_session_id=SESSION_ID,
        manifest_text=MANIFEST,
        live_objects=extras,
        chaos_crs=[],
    )
    assert inv["foreign_workloads"] is False
    reasons = {row["reason"] for row in inv["retained"]}
    assert "namespace_default_not_in_release" in reasons
    assert "controller_leader_election_not_in_manifest" in reasons


def test_historical_orphan_without_live_cr_is_not_active():
    from chaosgen.lab.live_bind import unresolved_orphan_rows

    rows = unresolved_orphan_rows(
        [{"kind": "NetworkChaos", "name": "n1", "namespace": "default", "run_id": "run-1"}],
        [],
        cluster_probe_ok=True,
    )
    assert rows == []
    blocked = unresolved_orphan_rows(
        [{"kind": "NetworkChaos", "name": "n1", "namespace": "default"}],
        [],
        cluster_probe_ok=False,
    )
    assert len(blocked) == 1


def test_managed_by_helm_outside_manifest_is_foreign():
    stranger = {
        "kind": "Deployment",
        "metadata": {
            "name": "not-ours",
            "namespace": "chaos-mesh",
            "labels": {"app.kubernetes.io/managed-by": "Helm"},
        },
    }
    inv = classify_release_inventory(
        release_name="chaos-mesh",
        namespace="chaos-mesh",
        lab_session_id=SESSION_ID,
        manifest_text=MANIFEST,
        live_objects=[stranger],
        chaos_crs=[],
    )
    assert inv["foreign_workloads"] is True
    assert inv["foreign_workload_refs"][0]["name"] == "not-ours"
    assert inv["foreign_workload_refs"][0]["reason"] == "not_in_release_manifest"


def test_restart_without_memory_claim_still_sees_experiment_cr():
    evidence = collect_active_run_evidence(
        orchestrator_state="idle",
        memory_claim=False,
        module_workers=[],
        orphan_rows=[],
        chaos_crs=[
            {
                "kind": "StressChaos",
                "metadata": {
                    "name": "aio-pr5",
                    "namespace": "default",
                    "labels": {"chaosgen.io/owned-by": "aio", "chaosgen.io/run-id": "run-xyz"},
                },
            }
        ],
        cli_workers=[],
        lab_session_id=SESSION_ID,
    )
    assert evidence["active"] is True
    assert evidence["memory_claim_is_sufficient"] is False
    cr = next(p for p in evidence["paths"] if p["path"] == "cluster_experiment_crs")
    assert cr["experiment_run_ids"] == ["run-xyz"]
    assert cr["lab_session_id"] == SESSION_ID
    assert "run-xyz" != SESSION_ID


class _Profile:
    profile_id = "boutiq01aaaa"
    kubeconfig = ""
    context = "default"


class _Connect:
    def __init__(self, kubeconfig: str) -> None:
        self.kubernetes_profiles = [_Profile()]
        self.kubernetes_profiles[0].kubeconfig = kubeconfig
        self.active_kubernetes_profile_id = "boutiq01aaaa"


class _Settings:
    def __init__(self, kubeconfig: str) -> None:
        self.connect = _Connect(kubeconfig)


def _ready_ledger(path: Path) -> None:
    MeshSessionStore(path).save(
        MeshSessionRecord(
            session_id=SESSION_ID,
            fingerprint_key=FP_KEY,
            fingerprint={
                "api_server": "https://10.50.1.210:6443",
                "kube_system_uid": "13947dc5-b07f-469f-a7f7-a000a4215b0b",
            },
            state="ready",
            chart="H:/Project/AIO-Chaos-Tool/tests/fixtures/helm/official/chaos-mesh-2.6.3.tgz",
            chart_version="2.6.3",
            release_name="chaos-mesh",
            namespace="chaos-mesh",
            owned_by="aio",
        )
    )


def _client(tmp_path: Path, monkeypatch, runner, *, chaos_crs=None, cli=None, orphans=None):
    tmp_path.mkdir(parents=True, exist_ok=True)
    kubeconfig = tmp_path / "kubeconfig"
    kubeconfig.write_text("apiVersion: v1\nkind: Config\n", encoding="utf-8")
    ledger = tmp_path / "mesh_lab_session.json"
    _ready_ledger(ledger)
    monkeypatch.setattr("chaosgen.lab.mesh_session.default_ledger_path", lambda: ledger)

    def _bind(orch):
        from chaosgen.lab.live_bind import bind_from_orchestrator

        return bind_from_orchestrator(
            orch,
            command_runner=runner,
            ledger_path=ledger,
            helm_resolution=HelmResolution(path=str(tmp_path / "helm-mock"), searched=["test"]),
            cli_worker_probe=cli or (lambda: []),
            orphan_rows=[] if orphans is None else orphans,
            list_chaos_crs=(lambda: list(chaos_crs or [])),
        )

    monkeypatch.setattr("chaosgen.api.routes.lab_mesh.bind_from_orchestrator", _bind)
    orch = ChaosOrchestrator()
    orch._cg_settings = _Settings(str(kubeconfig))
    app = create_app(orchestrator=orch, mutating_lock=threading.Lock())
    return TestClient(app), ledger


def _runner(calls: list[list[str]], *, chaos_items=None, extra_live=None):
    def runner(argv, timeout):
        args = [str(a) for a in argv]
        calls.append(args)
        text = " ".join(args)
        if "jsonpath={.clusters[0].cluster.server}" in text:
            return CommandResult(0, "https://10.50.1.210:6443")
        if "kube-system" in text:
            return CommandResult(0, "13947dc5-b07f-469f-a7f7-a000a4215b0b")
        # MODIFIED: Prepare now verifies the CRI before Helm is invoked.
        if "nodes" in args and "json" in args:
            return CommandResult(0, json.dumps({"items": [{"status": {"nodeInfo": {
                "containerRuntimeVersion": "containerd://2.3.2-k3s2",
                "kubeletVersion": "v1.36.3+k3s1",
            }}}]}))
        if "manifest" in args:
            return CommandResult(0, MANIFEST)
        if "stresschaos" in text:
            return CommandResult(0, json.dumps({"items": chaos_items or []}))
        if "crd" in args:
            return CommandResult(
                0,
                json.dumps(
                    {
                        "items": [
                            {
                                "kind": "CustomResourceDefinition",
                                "metadata": {"name": "stresschaos.chaos-mesh.org"},
                            }
                        ]
                    }
                ),
            )
        if "mutatingwebhookconfiguration" in text:
            return CommandResult(0, json.dumps({"items": _cluster_items()}))
        if "deploy,ds,sts" in text:
            items = _ns_items() + list(extra_live or [])
            return CommandResult(0, json.dumps({"items": items}))
        if "uninstall" in args:
            return CommandResult(0, "release uninstalled")
        raise AssertionError(text)

    return runner


def test_bound_teardown_uses_mock_helm_and_keeps_crds(tmp_path: Path, monkeypatch):
    calls: list[list[str]] = []
    client, ledger = _client(tmp_path, monkeypatch, _runner(calls))
    with client:
        status = client.get("/v1/lab/mesh")
        assert status.status_code == 200
        body = status.json()
        assert body["binding"]["available"] is True
        assert body["binding"]["profile_id"] == "boutiq01aaaa"
        assert body["can_teardown"] is True
        resp = client.post("/v1/lab/mesh/teardown", headers={"X-Operator-Name": "lab-op"})
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["torn_down"] is True
    assert payload["foreign_deleted"] is False
    assert payload["crds_retained"] is True
    planned = payload["session"]["inventory"]["planned_removal"]
    names = {(row["kind"], row["name"]) for row in planned}
    assert ("Service", "chaos-dashboard") in names
    assert ("MutatingWebhookConfiguration", "chaos-mesh-mutation") in names
    assert ("ClusterRole", "chaos-mesh-chaos-dashboard-cluster-level") in names
    uninstalls = [c for c in calls if "uninstall" in c]
    assert len(uninstalls) == 1
    assert uninstalls[0][0].endswith("helm-mock")
    assert "--namespace" in uninstalls[0] and "chaos-mesh" in uninstalls[0]
    assert "--kubeconfig" in uninstalls[0]
    assert "--kube-context" in uninstalls[0] and "default" in uninstalls[0]
    assert MeshSessionStore(ledger).load() is None


def test_bound_teardown_refuses_experiment_cr_without_deleting_it(tmp_path: Path, monkeypatch):
    calls: list[list[str]] = []
    cr = {
        "kind": "StressChaos",
        "metadata": {
            "name": "aio-pr5",
            "namespace": "default",
            "labels": {"chaosgen.io/owned-by": "aio", "chaosgen.io/run-id": "run-xyz"},
        },
    }
    client, ledger = _client(tmp_path, monkeypatch, _runner(calls), chaos_crs=[cr])
    with client:
        resp = client.post("/v1/lab/mesh/teardown", headers={"X-Operator-Name": "lab-op"})
    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert "cluster_experiment_crs" in detail
    assert "run-xyz" in detail
    assert SESSION_ID in detail
    assert "not an experiment run_id" in detail
    assert not any("uninstall" in c for c in calls)
    kept = MeshSessionStore(ledger).load()
    assert kept is not None and kept.state == "ready"


def test_bound_teardown_refuses_object_outside_manifest(tmp_path: Path, monkeypatch):
    calls: list[list[str]] = []
    stranger = {
        "kind": "Deployment",
        "metadata": {
            "name": "not-ours",
            "namespace": "chaos-mesh",
            "labels": {"app.kubernetes.io/managed-by": "Helm"},
        },
    }
    client, ledger = _client(
        tmp_path,
        monkeypatch,
        _runner(calls, extra_live=[stranger]),
    )
    with client:
        resp = client.post("/v1/lab/mesh/teardown", headers={"X-Operator-Name": "lab-op"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["torn_down"] is False
    assert body["foreign_deleted"] is False
    assert body["session"]["state"] == "needs_recovery"
    assert "foreign" in (body["session"]["error"] or "")
    assert not any("uninstall" in c for c in calls)
    kept = MeshSessionStore(ledger).load()
    assert kept is not None and kept.state == "needs_recovery"


def test_cr_probe_failure_blocks_even_without_a_memory_claim(tmp_path: Path, monkeypatch):
    calls: list[list[str]] = []

    def _raise():
        raise RuntimeError("kubectl down")

    client, ledger = _client(tmp_path, monkeypatch, _runner(calls), chaos_crs=_raise)
    with client:
        resp = client.post("/v1/lab/mesh/teardown", headers={"X-Operator-Name": "lab-op"})
    assert resp.status_code == 409
    assert "probe_errors" in resp.json()["detail"]
    assert not any("uninstall" in c for c in calls)
    assert MeshSessionStore(ledger).load().state == "ready"


def test_cli_worker_and_orphan_block_without_memory_claim(tmp_path: Path, monkeypatch):
    calls: list[list[str]] = []
    client, ledger = _client(
        tmp_path,
        monkeypatch,
        _runner(calls),
        cli=lambda: [{"pid": 9, "marker": "pr5_live"}],
    )
    with client:
        resp = client.post("/v1/lab/mesh/teardown", headers={"X-Operator-Name": "lab-op"})
    assert resp.status_code == 409
    assert "lab_cli_workers" in resp.json()["detail"]
    assert MeshSessionStore(ledger).load().state == "ready"

    calls2: list[list[str]] = []
    client2, _ledger2 = _client(
        tmp_path / "b",
        monkeypatch,
        _runner(calls2),
        orphans=[{"kind": "NetworkChaos", "name": "n1", "namespace": "default", "run_id": "run-1"}],
    )
    with client2:
        resp2 = client2.post("/v1/lab/mesh/teardown", headers={"X-Operator-Name": "lab-op"})
    assert resp2.status_code == 200, resp2.text
    assert resp2.json()["torn_down"] is True
    assert any("uninstall" in c for c in calls2)


def test_decode_helm_release_secret_accepts_kubectl_double_base64():
    import base64
    import gzip
    import json

    from chaosgen.lab.live_bind import decode_helm_release_secret

    body = {"name": "chaos-mesh", "namespace": "chaos-mesh", "manifest": "kind: Service\n"}
    gz = gzip.compress(json.dumps(body).encode("utf-8"))
    helm_layer = base64.b64encode(gz).decode("ascii")
    kubectl_layer = base64.b64encode(helm_layer.encode("ascii")).decode("ascii")
    assert decode_helm_release_secret(kubectl_layer)["name"] == "chaos-mesh"
    direct = base64.b64encode(gz).decode("ascii")
    assert decode_helm_release_secret(direct)["namespace"] == "chaos-mesh"


def test_binding_assessment_reports_missing_helm():
    assessment = BindingAssessment(
        available=False,
        reasons=["helm executable not found"],
        profile_id="boutiq01aaaa",
    )
    assert assessment.to_dict()["available"] is False


def test_prepare_repo_not_found_installs_local_chart_and_probes(tmp_path: Path, monkeypatch):
    calls: list[list[str]] = []

    def runner(argv, _timeout):
        args = [str(item) for item in argv]
        calls.append(args)
        text = " ".join(args)
        if "jsonpath={.clusters[0].cluster.server}" in text:
            return CommandResult(0, "https://10.50.1.210:6443")
        if "kube-system" in text:
            return CommandResult(0, "13947dc5-b07f-469f-a7f7-a000a4215b0b")
        # MODIFIED: The live Prepare test supplies a verified k3s node runtime.
        if "nodes" in args and "json" in args:
            return CommandResult(0, json.dumps({"items": [{"status": {"nodeInfo": {
                "containerRuntimeVersion": "containerd://2.3.2-k3s2",
                "kubeletVersion": "v1.36.3+k3s1",
            }}}]}))
        # MODIFIED: The post-install inventory verifies the rendered DaemonSet.
        if "daemonset" in args and "chaos-daemon" in args:
            return CommandResult(0, json.dumps({
                "spec": {"template": {"spec": {
                    "containers": [{"name": "chaos-daemon", "command": [
                        "chaos-daemon", "--runtime", "containerd",
                        "--runtime-socket-path", "/host-run/containerd.sock",
                    ], "volumeMounts": [{"name": "socket-path", "mountPath": "/host-run"}]}],
                    "volumes": [{"name": "socket-path", "hostPath": {"path": "/run/k3s/containerd"}}],
                }}},
                "status": {"desiredNumberScheduled": 3, "numberReady": 3},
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
            return CommandResult(
                0,
                json.dumps(
                    {
                        "items": [
                            {
                                "kind": "CustomResourceDefinition",
                                "metadata": {"name": "stresschaos.chaos-mesh.org"},
                            }
                        ]
                    }
                ),
            )
        if "deploy,ds,sts,svc,cm" in text:
            return CommandResult(0, json.dumps({"items": _ns_items()}))
        if "-o" in args and args[args.index("-o") + 1] == "json":
            return CommandResult(0, json.dumps({"items": []}))
        raise AssertionError(text)

    client, ledger = _client(tmp_path, monkeypatch, runner)
    rec = MeshSessionStore(ledger).load()
    assert rec is not None
    rec.state = "failed"
    rec.error = "Error: repo chaos-mesh not found"
    rec.chart = "chaos-mesh/chaos-mesh"
    MeshSessionStore(ledger).save(rec)
    with client:
        resp = client.post("/v1/lab/mesh/prepare", headers={"X-Operator-Name": "lab-op"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["prepared"] is True
    assert body["auto_approved"] is False
    assert body["auto_injected"] is False
    assert body["session"]["state"] == "ready"
    assert body["session"]["session_id"] == SESSION_ID
    upgrade = next(cmd for cmd in calls if "upgrade" in cmd)
    assert any(part.endswith("chaos-mesh-2.6.3.tgz") for part in upgrade)
    assert "--version" not in upgrade
    assert "chaos-mesh/chaos-mesh" not in upgrade
