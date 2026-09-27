"""Lab Mesh PR3 — session prepare/teardown (mock Helm + ledger + atomic claim)."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from chaosgen.lab.helm_adapter import HelmAdapter, HelmPin
from chaosgen.lab.mesh_session import (
    ClusterFingerprint,
    MeshLabSession,
    MeshSessionConflict,
    MeshSessionRecord,
    MeshSessionStore,
    _utcnow,
    reconcile_ready_allowed,
)
import uuid


def _fp(uid: str = "ks-uid-1", server: str = "https://127.0.0.1:6443") -> ClusterFingerprint:
    return ClusterFingerprint(api_server=server, kube_system_uid=uid)


def _ok_inventory(**over):
    base = {
        "release_present": True,
        "aio_owned": True,
        "controller_healthy": True,
        "foreign_crs": False,
        "aio_experiment_crs": False,
        "foreign_workloads": False,
    }
    base.update(over)
    return base


def _session(
    tmp_path: Path,
    *,
    install_ok: bool = True,
    uninstall_ok: bool = True,
    inventory: dict | None = None,
    active_run: bool = False,
    fingerprint: ClusterFingerprint | None = None,
    crds_present: bool = False,
) -> MeshLabSession:
    store = MeshSessionStore(tmp_path / "mesh_lab_session.json")
    fp = fingerprint or _fp()
    live = {"release": False}

    def install(rec):
        if not install_ok:
            return {"success": False, "error": "helm failed"}
        live["release"] = True
        return {"success": True, "inventory": _ok_inventory()}

    def uninstall(rec):
        if not uninstall_ok:
            return {"success": False, "error": "uninstall failed"}
        live["release"] = False
        return {"success": True}

    def scan(rec):
        if inventory is not None:
            return dict(inventory)
        if live["release"]:
            return _ok_inventory()
        return _ok_inventory(release_present=False, aio_owned=False, controller_healthy=False)

    return MeshLabSession(
        store=store,
        resolve_fingerprint=lambda: fp,
        helm_install=install,
        helm_uninstall=uninstall,
        inventory_scan=scan,
        active_run_check=lambda: active_run,
        mesh_crds_present=lambda: crds_present,
    )


def test_helm_adapter_pins_chart_version():
    from chaosgen.lab.factory import mock_fingerprint
    from chaosgen.lab.helm_adapter import HelmClusterBinding

    fp = mock_fingerprint()
    adapter = HelmAdapter(
        pin=HelmPin(chart="chaos-mesh/chaos-mesh", chart_version="2.6.3"),
        runner=lambda argv: {"success": True, "inventory": _ok_inventory()},
        cluster=HelmClusterBinding(
            kubeconfig="C:/mock/kubeconfig",
            context="mock-context",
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
    argv = adapter.install_argv(rec)
    assert "--version" in argv
    assert "2.6.3" in argv
    assert "chaos-mesh/chaos-mesh" in argv
    out = adapter.install(rec)
    assert out["success"] is True
    assert out["inventory"]["aio_owned"] is True
    assert out["inventory"]["controller_healthy"] is True
    assert "--kubeconfig" in out["argv"]


def test_prepare_writes_intent_before_ready(tmp_path: Path):
    events: list[str] = []
    store = MeshSessionStore(tmp_path / "mesh_lab_session.json")

    def install(rec):
        loaded = store.load()
        assert loaded is not None
        assert loaded.state == "preparing"
        assert loaded.intent_written_at
        events.append("install")
        return {"success": True, "inventory": _ok_inventory()}

    sess = MeshLabSession(
        store=store,
        resolve_fingerprint=_fp,
        helm_install=install,
        helm_uninstall=lambda r: {"success": True},
        inventory_scan=lambda r: _ok_inventory(),
    )
    rec = sess.prepare()
    assert rec.state == "ready"
    assert events == ["install"]


def test_reconcile_release_alone_not_ready(tmp_path: Path):
    """Release present without ownership/health/fingerprint → needs_recovery."""
    store = MeshSessionStore(tmp_path / "mesh_lab_session.json")
    fp = _fp()
    store.save(
        MeshSessionRecord(
            session_id=str(uuid.uuid4()),
            fingerprint_key=fp.key(),
            fingerprint={
                "api_server": fp.api_server,
                "kube_system_uid": fp.kube_system_uid,
            },
            state="preparing",
            intent_written_at=_utcnow(),
        )
    )
    sess = MeshLabSession(
        store=store,
        resolve_fingerprint=_fp,
        helm_install=lambda r: {"success": True},
        helm_uninstall=lambda r: {"success": True},
        inventory_scan=lambda r: {
            "release_present": True,
            "aio_owned": False,
            "controller_healthy": True,
        },
    )
    rec = sess.reconcile()
    assert rec.state == "needs_recovery"
    assert "ownership" in (rec.error or "")


def test_reconcile_ready_requires_full_contract(tmp_path: Path):
    store = MeshSessionStore(tmp_path / "mesh_lab_session.json")
    fp = _fp()
    store.save(
        MeshSessionRecord(
            session_id=str(uuid.uuid4()),
            fingerprint_key=fp.key(),
            fingerprint={
                "api_server": fp.api_server,
                "kube_system_uid": fp.kube_system_uid,
            },
            state="preparing",
            intent_written_at=_utcnow(),
        )
    )
    sess = MeshLabSession(
        store=store,
        resolve_fingerprint=_fp,
        helm_install=lambda r: {"success": True},
        helm_uninstall=lambda r: {"success": True},
        inventory_scan=lambda r: _ok_inventory(),
    )
    rec = sess.reconcile()
    assert rec.state == "ready"


def test_reconcile_installed_release_after_missing_probe_and_restart(tmp_path: Path):
    store = MeshSessionStore(tmp_path / "mesh_lab_session.json")
    fp = _fp()
    session_id = str(uuid.uuid4())
    store.save(
        MeshSessionRecord(
            session_id=session_id,
            fingerprint_key=fp.key(),
            fingerprint={
                "api_server": fp.api_server,
                "kube_system_uid": fp.kube_system_uid,
            },
            state="needs_recovery",
            intent_written_at=_utcnow(),
            error="install reported success but not ready: release not present",
        )
    )
    installs: list[str] = []
    sess = MeshLabSession(
        store=store,
        resolve_fingerprint=_fp,
        helm_install=lambda r: installs.append(r.session_id) or {"success": True},
        helm_uninstall=lambda r: {"success": True},
        inventory_scan=lambda r: _ok_inventory(recovery_identity_verified=True),
    )
    rec = sess.reconcile()
    assert rec.state == "ready"
    assert rec.session_id == session_id
    assert rec.error is None
    assert installs == []
    assert sess.reconcile().state == "ready"


def test_reconcile_installed_release_refuses_unverified_identity(tmp_path: Path):
    store = MeshSessionStore(tmp_path / "mesh_lab_session.json")
    fp = _fp()
    store.save(
        MeshSessionRecord(
            session_id=str(uuid.uuid4()),
            fingerprint_key=fp.key(),
            fingerprint={
                "api_server": fp.api_server,
                "kube_system_uid": fp.kube_system_uid,
            },
            state="needs_recovery",
            intent_written_at=_utcnow(),
            error="install reported success but not ready: release not present",
        )
    )
    sess = MeshLabSession(
        store=store,
        resolve_fingerprint=_fp,
        helm_install=lambda r: pytest.fail("reconcile must not install"),
        helm_uninstall=lambda r: pytest.fail("reconcile must not uninstall"),
        inventory_scan=lambda r: _ok_inventory(
            recovery_identity_verified=False,
            recovery_identity_error=(
                "lab session label mismatch: Deployment/chaos-controller-manager"
            ),
        ),
    )
    rec = sess.reconcile()
    assert rec.state == "needs_recovery"
    assert "lab session label mismatch" in (rec.error or "")


def test_reconcile_ready_allowed_helper():
    fp = _fp()
    rec = MeshSessionRecord(
        session_id="s",
        fingerprint_key=fp.key(),
        fingerprint={},
        state="preparing",
    )
    ok, _ = reconcile_ready_allowed(
        inventory=_ok_inventory(), record=rec, fingerprint=fp
    )
    assert ok is True
    ok2, reason = reconcile_ready_allowed(
        inventory=_ok_inventory(controller_healthy=False),
        record=rec,
        fingerprint=fp,
    )
    assert ok2 is False
    assert "health" in reason


def test_teardown_wins_claim_rejected(tmp_path: Path):
    """Barrier + Event: tearing_down published under mutex → claim rejected."""
    sess = _session(tmp_path)
    sess.prepare()
    barrier = threading.Barrier(2)
    in_teardown = threading.Event()
    allow_finish = threading.Event()
    results: dict[str, object] = {}

    def teardown_side():
        barrier.wait()
        with sess._mute:
            rec = sess.store.load()
            assert rec is not None
            rec.state = "tearing_down"
            sess.store.save(rec)
        in_teardown.set()
        allow_finish.wait(timeout=5)

    def claim_side():
        barrier.wait()
        assert in_teardown.wait(timeout=5)
        results["claim"] = sess.try_claim_run()
        allow_finish.set()

    t1 = threading.Thread(target=teardown_side)
    t2 = threading.Thread(target=claim_side)
    t1.start()
    t2.start()
    t1.join(timeout=5)
    t2.join(timeout=5)
    assert results.get("claim") is False


def test_claim_wins_teardown_refused(tmp_path: Path):
    """Claim held under mutex → end_lab refuses uninstall."""
    sess = _session(tmp_path)
    sess.prepare()
    assert sess.try_claim_run() is True
    with pytest.raises(MeshSessionConflict, match="run claim"):
        sess.end_lab()
    # Still ready — uninstall not invoked
    assert sess.store.load().state == "ready"
    sess.release_run_claim()
    out = sess.end_lab()
    assert out.state == "absent"


def test_end_lab_retains_crds(tmp_path: Path):
    sess = _session(tmp_path)
    sess.prepare()
    out = sess.end_lab()
    assert out.state == "absent"
    assert out.crds_retained is True
    assert out.inventory.get("foreign_deleted") is False


def test_end_lab_fingerprint_mismatch_leaves_ready_ledger(tmp_path: Path):
    """Stub/drifted resolver must not rewrite ready or call uninstall."""
    fp = _fp()
    sess = _session(tmp_path, fingerprint=fp)
    sess.prepare()
    assert sess.store.load().state == "ready"
    uninstalls = {"n": 0}
    original = sess.helm_uninstall

    def _count(rec):
        uninstalls["n"] += 1
        return original(rec)

    sess.helm_uninstall = _count
    fp.api_server = "https://10.50.1.210:6443"
    fp.kube_system_uid = "drifted-uid"
    with pytest.raises(MeshSessionConflict, match="identity_unverified"):
        sess.end_lab()
    rec = sess.store.load()
    assert rec.state == "ready"
    assert rec.error is None
    assert uninstalls["n"] == 0


def test_end_lab_refuses_foreign_inventory(tmp_path: Path):
    sess = _session(tmp_path, inventory=_ok_inventory(foreign_crs=True))
    # prepare uses install inventory; override scan for teardown
    sess.prepare()
    sess.inventory_scan = lambda r: _ok_inventory(foreign_crs=True)
    out = sess.end_lab()
    assert out.state == "needs_recovery"
    assert "foreign" in (out.error or "")


def test_external_crds_without_ledger(tmp_path: Path):
    sess = _session(tmp_path, crds_present=True)
    rec = sess.reconcile()
    assert rec.state == "external"
    with pytest.raises(MeshSessionConflict):
        sess.end_lab()


def test_prepare_conflict_during_teardown(tmp_path: Path):
    sess = _session(tmp_path)
    sess.prepare()
    rec = sess.store.load()
    rec.state = "tearing_down"
    sess.store.save(rec)
    with pytest.raises(MeshSessionConflict):
        sess.prepare()
