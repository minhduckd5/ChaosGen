"""PR3 API integration — lab mesh prepare/teardown (mock Helm, no live cluster)."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from chaosgen.api.app import create_app
from chaosgen.lab.factory import build_mesh_lab_session
from chaosgen.lab.mesh_session import ClusterFingerprint, MeshSessionRecord, _utcnow
from chaosgen.orchestrator import ChaosOrchestrator
from chaosgen.schemas.faults import (
    ChaosExperiment,
    FaultType,
    NetworkFaultSpec,
    TargetSpec,
    TargetType,
)
from chaosgen.schemas.scenarios import AdvisorReport

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402


def _fp() -> ClusterFingerprint:
    return ClusterFingerprint(
        api_server="https://127.0.0.1:6443", kube_system_uid="api-ks-uid"
    )


@pytest.fixture
def orch_and_client(tmp_path: Path):
    orch = ChaosOrchestrator()
    calls: list[list[str]] = []

    def runner(argv):
        calls.append(list(argv))
        return {
            "success": True,
            "inventory": {
                "release_present": True,
                "aio_owned": True,
                "controller_healthy": True,
            },
        }

    sess = build_mesh_lab_session(
        ledger_path=tmp_path / "mesh_lab_session.json",
        helm_runner=runner,
        resolve_fingerprint=_fp,
        active_run_check=lambda: False,
        post_install_probe=lambda _r: {
            "release_present": True,
            "aio_owned": True,
            "controller_healthy": True,
        },
    )
    orch._mesh_lab_session = sess
    app = create_app(orchestrator=orch, mutating_lock=threading.Lock())
    app.state.mesh_lab_session = sess
    with TestClient(app) as client:
        yield orch, client, sess, calls


def test_api_prepare_does_not_auto_approve_or_inject(orch_and_client):
    orch, client, sess, calls = orch_and_client
    # Stage a pending experiment that would be injectable if approve ran.
    exp = ChaosExperiment(
        name="pending-should-stay",
        target=TargetSpec(type=TargetType.SERVICE, name="cartservice", namespace="default"),
        faults=[
            NetworkFaultSpec(
                fault_type=FaultType.NETWORK_LATENCY, duration="30s", latency="100ms"
            )
        ],
        readiness_state="requires_setup",
    )
    import chaosgen.ucal.capability as cap

    original = cap.annotate_experiments_readiness

    def _annotate(exps, **kwargs):
        for e in exps:
            e.readiness_state = "requires_setup"
            e.readiness_reasons = ["needs mesh"]

    cap.annotate_experiments_readiness = _annotate  # type: ignore[assignment]
    try:
        orch.run_ai_experiment(
            AdvisorReport(anomalies_found=1, generated_experiments=[exp])
        )
    finally:
        cap.annotate_experiments_readiness = original  # type: ignore[assignment]

    assert len(orch.pending_experiments) == 1
    before_state = orch.state

    resp = client.post(
        "/v1/lab/mesh/prepare",
        headers={"X-Operator-Name": "lab-op"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["prepared"] is True
    assert body["auto_approved"] is False
    assert body["auto_injected"] is False
    assert body["session"]["state"] == "ready"
    # HITL queue untouched — no approve/inject side effects
    assert len(orch.pending_experiments) == 1
    assert orch.state == before_state
    assert orch.current_experiment is None
    assert calls
    chart_arg = calls[0][4]
    assert chart_arg.endswith("chaos-mesh-2.6.3.tgz")
    assert "--version" not in calls[0]
    assert "chaos-mesh/chaos-mesh" not in calls[0]


def test_api_teardown_does_not_delete_foreign(orch_and_client):
    orch, client, sess, calls = orch_and_client
    assert client.post(
        "/v1/lab/mesh/prepare", headers={"X-Operator-Name": "lab-op"}
    ).status_code == 200

    sess.inventory_scan = lambda r: {
        "release_present": True,
        "aio_owned": True,
        "controller_healthy": True,
        "foreign_crs": True,
        "aio_experiment_crs": False,
        "foreign_workloads": False,
    }
    uninstall_before = len(calls)
    resp = client.post(
        "/v1/lab/mesh/teardown",
        headers={"X-Operator-Name": "lab-op"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["torn_down"] is False
    assert body["foreign_deleted"] is False
    assert body["crds_retained"] is True
    assert body["session"]["state"] == "needs_recovery"
    # No successful uninstall argv appended after prepare's install
    assert len(calls) == uninstall_before


def test_api_status_and_teardown_success(orch_and_client):
    orch, client, sess, calls = orch_and_client
    st = client.get("/v1/lab/mesh")
    assert st.status_code == 200
    assert st.json()["auto_inject"] is False

    assert client.post(
        "/v1/lab/mesh/prepare", headers={"X-Operator-Name": "lab-op"}
    ).json()["prepared"] is True

    td = client.post(
        "/v1/lab/mesh/teardown", headers={"X-Operator-Name": "lab-op"}
    )
    assert td.status_code == 200
    body = td.json()
    assert body["torn_down"] is True
    assert body["foreign_deleted"] is False
    assert body["crds_retained"] is True


def test_api_approve_blocked_while_tearing_down(orch_and_client):
    orch, client, sess, _calls = orch_and_client
    client.post("/v1/lab/mesh/prepare", headers={"X-Operator-Name": "lab-op"})
    rec = sess.store.load()
    rec.state = "tearing_down"
    sess.store.save(rec)

    import chaosgen.ucal.capability as cap

    original = cap.annotate_experiments_readiness

    def _annotate(exps, **kwargs):
        for e in exps:
            e.readiness_state = "ready"
            e.readiness_reasons = []

    cap.annotate_experiments_readiness = _annotate  # type: ignore[assignment]
    try:
        orch.run_ai_experiment(
            AdvisorReport(
                anomalies_found=1,
                generated_experiments=[
                    ChaosExperiment(
                        name="x",
                        target=TargetSpec(
                            type=TargetType.SERVICE, name="cart", namespace="default"
                        ),
                        faults=[
                            NetworkFaultSpec(
                                fault_type=FaultType.NETWORK_LATENCY,
                                duration="10s",
                                latency="50ms",
                            )
                        ],
                    )
                ],
            )
        )
        result = orch.approve_and_run(0)
    finally:
        cap.annotate_experiments_readiness = original  # type: ignore[assignment]

    assert result["ran"] is False
    assert "claim" in (result.get("reason") or "").lower() or "tearing" in (
        result.get("reason") or ""
    ).lower() or "Arm blocked" in (result.get("reason") or "")


def test_api_status_active_run_blocks_teardown_gate(orch_and_client):
    orch, client, sess, _calls = orch_and_client
    assert client.post(
        "/v1/lab/mesh/prepare", headers={"X-Operator-Name": "lab-op"}
    ).json()["prepared"] is True
    sess.try_claim_run()
    st = client.get("/v1/lab/mesh").json()
    assert st["state"] == "ready"
    assert st["run_claimed"] is True
    assert st["active_run"] is True
    assert st["can_teardown"] is False


def test_api_teardown_conflict_when_run_claimed(orch_and_client):
    orch, client, sess, _calls = orch_and_client
    client.post("/v1/lab/mesh/prepare", headers={"X-Operator-Name": "lab-op"})
    sess.try_claim_run()
    resp = client.post("/v1/lab/mesh/teardown", headers={"X-Operator-Name": "lab-op"})
    assert resp.status_code == 409
    assert "active" in resp.json()["detail"].lower() or "claim" in resp.json()["detail"].lower()


def test_api_prepare_needs_recovery_when_probe_incomplete(tmp_path: Path):
    orch = ChaosOrchestrator()
    sess = build_mesh_lab_session(
        ledger_path=tmp_path / "mesh.json",
        helm_runner=lambda argv: {"success": True, "inventory": {}},
        resolve_fingerprint=_fp,
        active_run_check=lambda: False,
        # no post_install_probe → not ready
    )
    orch._mesh_lab_session = sess
    app = create_app(orchestrator=orch, mutating_lock=threading.Lock())
    app.state.mesh_lab_session = sess
    with TestClient(app) as client:
        resp = client.post("/v1/lab/mesh/prepare", headers={"X-Operator-Name": "lab-op"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["prepared"] is False
    assert body["auto_approved"] is False
    assert body["auto_injected"] is False
    assert body["session"]["state"] == "needs_recovery"
    assert body["session"]["error"]


def test_lazy_teardown_does_not_clobber_ready_ledger(tmp_path: Path, monkeypatch):
    """Missing Helm is unavailable and must not rewrite a ready ledger or spawn helm."""
    from chaosgen.lab.live_bind import HelmResolution
    from chaosgen.lab.mesh_session import MeshSessionRecord, MeshSessionStore

    ledger = tmp_path / "mesh_lab_session.json"
    live_key = "https://10.50.1.210:6443|13947dc5-b07f-469f-a7f7-a000a4215b0b"
    MeshSessionStore(ledger).save(
        MeshSessionRecord(
            session_id="5103e10c-87e0-46ea-88f8-5b657fa9e70c",
            fingerprint_key=live_key,
            fingerprint={
                "api_server": "https://10.50.1.210:6443",
                "kube_system_uid": "13947dc5-b07f-469f-a7f7-a000a4215b0b",
            },
            state="ready",
            release_name="chaos-mesh",
            namespace="chaos-mesh",
            chart_version="2.6.3",
        )
    )
    monkeypatch.setattr(
        "chaosgen.lab.mesh_session.default_ledger_path", lambda: ledger
    )

    def _no_helm():
        return HelmResolution(path=None, searched=["PATH:helm"], reason="helm executable not found")

    def _boom(argv, timeout):
        raise AssertionError(f"live command invoked: {list(argv)}")

    monkeypatch.setattr("chaosgen.lab.live_bind.resolve_helm_executable", _no_helm)
    monkeypatch.setattr("chaosgen.lab.live_bind.subprocess_command", _boom)
    orch = ChaosOrchestrator()
    app = create_app(orchestrator=orch, mutating_lock=threading.Lock())
    with TestClient(app) as client:
        resp = client.post(
            "/v1/lab/mesh/teardown",
            headers={"X-Operator-Name": "lab-op"},
        )
    assert resp.status_code == 409
    assert resp.json()["detail"].startswith("unavailable:")
    assert "helm" in resp.json()["detail"]
    kept = MeshSessionStore(ledger).load()
    assert kept is not None
    assert kept.state == "ready"
    assert kept.fingerprint_key == live_key


def test_api_status_reload_reflects_ledger_not_client_cache(orch_and_client):
    """GET status is source of truth after prepare — simulates page reload."""
    _orch, client, sess, _calls = orch_and_client
    assert client.get("/v1/lab/mesh").json()["state"] == "absent"
    client.post("/v1/lab/mesh/prepare", headers={"X-Operator-Name": "lab-op"})
    # New GET (reload) must see ready from ledger
    st = client.get("/v1/lab/mesh").json()
    assert st["state"] == "ready"
    assert st["session_id"]
    assert st["auto_inject"] is False


def test_api_reconcile_recovers_only_verified_existing_release(orch_and_client):
    _orch, client, sess, calls = orch_and_client
    fp = _fp()
    sess.store.save(
        MeshSessionRecord(
            session_id="existing-session",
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
    sess.inventory_scan = lambda _r: {
        "release_present": True,
        "aio_owned": True,
        "controller_healthy": True,
        "recovery_identity_verified": True,
    }
    response = client.post(
        "/v1/lab/mesh/reconcile", headers={"X-Operator-Name": "lab-op"}
    )
    assert response.status_code == 200
    assert response.json()["session"]["state"] == "ready"
    assert response.json()["auto_injected"] is False
    assert client.get("/v1/lab/mesh").json()["session_id"] == "existing-session"
    assert calls == []
