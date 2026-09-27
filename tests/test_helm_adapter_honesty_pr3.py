"""PR3 helm_adapter honesty — no fabricated readiness; cluster bind; ledger uninstall."""

from __future__ import annotations

from pathlib import Path

import pytest

from chaosgen.lab.factory import build_mesh_lab_session, mock_fingerprint
from chaosgen.lab.helm_adapter import HelmAdapter, HelmClusterBinding, HelmPin
from chaosgen.lab.label_render import (
    EXPECTED_CHART_SHA256,
    assert_inventory_resource_ownership,
    assert_ownership_labels_present,
    helm_available,
    official_chart_sha256,
    render_fixture_labels_offline,
    render_official_chart_via_helm_template,
    verify_official_chart_artifact,
)
from chaosgen.lab.mesh_session import MeshSessionRecord, MeshSessionStore


def _ok_inv(**over):
    base = {
        "release_present": True,
        "aio_owned": True,
        "controller_healthy": True,
    }
    base.update(over)
    return base


def _binding(fp_key: str | None = None) -> HelmClusterBinding:
    fp = mock_fingerprint()
    return HelmClusterBinding(
        kubeconfig="C:/mock/kubeconfig",
        context="mock-context",
        fingerprint_key=fp_key or fp.key(),
    )


def test_success_alone_does_not_fabricate_readiness_inventory():
    adapter = HelmAdapter(
        pin=HelmPin(),
        runner=lambda argv: {"success": True},  # no inventory
        cluster=_binding(),
    )
    rec = MeshSessionRecord(
        session_id="s1",
        fingerprint_key=mock_fingerprint().key(),
        fingerprint={},
        state="preparing",
        release_name="chaos-mesh",
        namespace="chaos-mesh",
        chart="chaos-mesh/chaos-mesh",
        chart_version="2.6.3",
    )
    out = adapter.install(rec)
    assert out["success"] is True
    inv = out.get("inventory") or {}
    assert inv.get("release_present") is not True
    assert inv.get("aio_owned") is not True
    assert inv.get("controller_healthy") is not True


def test_prepare_success_without_probe_is_not_ready(tmp_path: Path):
    sess = build_mesh_lab_session(
        ledger_path=tmp_path / "mesh.json",
        helm_runner=lambda argv: {"success": True},
        resolve_fingerprint=mock_fingerprint,
        # no post_install_probe
    )
    rec = sess.prepare()
    assert rec.state == "needs_recovery"
    assert "not ready" in (rec.error or "") or "reconcile" in (rec.error or "") or "ownership" in (
        rec.error or ""
    ) or "health" in (rec.error or "") or "release" in (rec.error or "")


def test_install_argv_binds_kubeconfig_context():
    fp = mock_fingerprint()
    captured: list[list[str]] = []

    def runner(argv):
        captured.append(list(argv))
        return {"success": True, "inventory": _ok_inv()}

    adapter = HelmAdapter(
        runner=runner,
        cluster=HelmClusterBinding(
            kubeconfig="D:/profiles/boutique.kubeconfig",
            context="boutique",
            fingerprint_key=fp.key(),
        ),
    )
    rec = MeshSessionRecord(
        session_id="s1",
        fingerprint_key=fp.key(),
        fingerprint={},
        state="preparing",
        release_name="chaos-mesh",
        namespace="chaos-mesh",
        chart="chaos-mesh/chaos-mesh",
        chart_version="2.6.3",
    )
    out = adapter.install(rec)
    assert out["success"] is True
    argv = captured[0]
    assert "--kubeconfig" in argv
    assert "D:/profiles/boutique.kubeconfig" in argv
    assert "--kube-context" in argv
    assert "boutique" in argv
    # MODIFIED: installation completion waits for controller workload health.
    assert argv[argv.index("--wait") + 1 : argv.index("--wait") + 3] == [
        "--timeout",
        "5m",
    ]


def test_install_refuses_fingerprint_mismatch():
    adapter = HelmAdapter(
        runner=lambda argv: {"success": True, "inventory": _ok_inv()},
        cluster=_binding("other-fp-key"),
    )
    rec = MeshSessionRecord(
        session_id="s1",
        fingerprint_key=mock_fingerprint().key(),
        fingerprint={},
        state="preparing",
    )
    out = adapter.install(rec)
    assert out["success"] is False
    assert "fingerprint" in (out.get("error") or "").lower()


def test_install_refuses_without_cluster_binding():
    adapter = HelmAdapter(
        runner=lambda argv: {"success": True},
        cluster=None,
        require_cluster_binding=True,
    )
    rec = MeshSessionRecord(
        session_id="s1",
        fingerprint_key="k",
        fingerprint={},
        state="preparing",
    )
    out = adapter.install(rec)
    assert out["success"] is False
    assert "binding" in (out.get("error") or "").lower()


def test_uninstall_uses_ledger_release_not_drifted_pin():
    fp = mock_fingerprint()
    captured: list[list[str]] = []

    def runner(argv):
        captured.append(list(argv))
        return {"success": True}

    adapter = HelmAdapter(
        pin=HelmPin(release_name="chaos-mesh", namespace="chaos-mesh"),
        runner=runner,
        cluster=_binding(fp.key()),
    )
    rec = MeshSessionRecord(
        session_id="s1",
        fingerprint_key=fp.key(),
        fingerprint={},
        state="ready",
        release_name="chaos-mesh",
        namespace="chaos-mesh",
        chart="chaos-mesh/chaos-mesh",
        chart_version="2.6.3",
    )
    adapter.uninstall(rec)
    assert captured[0][2] == "chaos-mesh"
    assert "chaos-mesh" in captured[0]


def test_uninstall_refuses_when_pin_drifts_after_prepare():
    fp = mock_fingerprint()
    adapter = HelmAdapter(
        pin=HelmPin(release_name="other-release", namespace="other-ns"),
        runner=lambda argv: {"success": True},
        cluster=_binding(fp.key()),
    )
    rec = MeshSessionRecord(
        session_id="s1",
        fingerprint_key=fp.key(),
        fingerprint={},
        state="ready",
        release_name="chaos-mesh",
        namespace="chaos-mesh",
        chart="chaos-mesh/chaos-mesh",
        chart_version="2.6.3",
    )
    out = adapter.uninstall(rec)
    assert out["success"] is False
    assert "differs from session ledger" in (out.get("error") or "")


def test_pin_change_after_prepare_blocks_teardown(tmp_path: Path):
    store_path = tmp_path / "mesh.json"
    fp = mock_fingerprint()
    binding = _binding(fp.key())

    sess = build_mesh_lab_session(
        ledger_path=store_path,
        helm_runner=lambda argv: {"success": True, "inventory": _ok_inv()},
        resolve_fingerprint=lambda: fp,
        cluster=binding,
        post_install_probe=lambda _r: _ok_inv(),
    )
    assert sess.prepare().state == "ready"

    # Drift adapter pin used by uninstall path
    from chaosgen.lab.helm_adapter import HelmAdapter

    drifted = HelmAdapter(
        pin=HelmPin(release_name="drifted-mesh", namespace="chaos-mesh"),
        runner=lambda argv: {"success": True},
        cluster=binding,
    )
    rec = MeshSessionStore(store_path).load()
    assert rec is not None
    out = drifted.uninstall(rec)
    assert out["success"] is False
    assert "differs" in (out.get("error") or "")


def test_install_argv_uses_custom_labels_not_common_labels():
    fp = mock_fingerprint()
    adapter = HelmAdapter(cluster=_binding(fp.key()), require_cluster_binding=False)
    rec = MeshSessionRecord(
        session_id="sess-labels",
        fingerprint_key=fp.key(),
        fingerprint={},
        state="preparing",
        release_name="chaos-mesh",
        namespace="chaos-mesh",
        chart="chaos-mesh/chaos-mesh",
        chart_version="2.6.3",
    )
    argv = adapter.install_argv(rec)
    joined = " ".join(argv)
    assert "--set-json" in argv
    assert "customLabels=" in joined
    assert "commonLabels" not in joined
    assert "chaosgen.io/owned-by" in joined
    assert "sess-labels" in joined


# MODIFIED: A k3s Prepare must override the chart's Docker runtime default.
def test_install_argv_pins_chaos_daemon_runtime():
    fp = mock_fingerprint()
    adapter = HelmAdapter(
        cluster=_binding(fp.key()),
        runtime_probe=lambda: ("containerd", "/run/k3s/containerd/containerd.sock"),
    )
    rec = MeshSessionRecord(
        session_id="sess-runtime",
        fingerprint_key=fp.key(),
        fingerprint={},
        state="preparing",
    )
    captured: list[list[str]] = []
    adapter.runner = lambda argv: captured.append(list(argv)) or {"success": True}
    adapter.install(rec)
    assert "chaosDaemon.runtime=containerd" in captured[0]
    assert "chaosDaemon.socketPath=/run/k3s/containerd/containerd.sock" in captured[0]


# MODIFIED: Unknown node runtimes must block Helm before mutation.
def test_runtime_probe_failure_blocks_helm():
    called: list[list[str]] = []
    adapter = HelmAdapter(
        cluster=_binding(),
        runner=lambda argv: called.append(list(argv)) or {"success": True},
        runtime_probe=lambda: (_ for _ in ()).throw(RuntimeError("mixed runtimes")),
    )
    rec = MeshSessionRecord(session_id="s1", fingerprint_key=mock_fingerprint().key(), fingerprint={}, state="preparing")
    result = adapter.install(rec)
    assert result["success"] is False
    assert "mixed runtimes" in result["error"]
    assert called == []


def test_official_chart_artifact_checksum():
    verify_official_chart_artifact()
    assert official_chart_sha256() == EXPECTED_CHART_SHA256


def test_synthetic_fixture_offline_is_not_chart_proof():
    """Self-built fixture may pass; it must not be treated as chart contract."""
    doc = render_fixture_labels_offline(session_id="sess-abc")
    assert_ownership_labels_present([doc], "sess-abc")
    assert doc["data"]["purpose"].endswith("not-chart-proof")


@pytest.mark.skipif(
    not helm_available(),
    reason="helm binary missing — chart contract UNVERIFIED (not evidence)",
)
def test_official_chart_2_6_3_ownership_on_inventory_resources():
    """helm template against vendored Chaos Mesh 2.6.3 — real chart contract."""
    docs = render_official_chart_via_helm_template(session_id="sess-helm-official")
    assert_inventory_resource_ownership(docs, "sess-helm-official")
    assert_ownership_labels_present(docs, "sess-helm-official")
