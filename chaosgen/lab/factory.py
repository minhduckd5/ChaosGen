"""Factory wiring for lab Mesh session (injectable Helm runner for tests)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional

from chaosgen.lab.helm_adapter import (
    HelmAdapter,
    HelmClusterBinding,
    HelmPin,
    chart_ref_is_local,
)
from chaosgen.lab.mesh_session import (
    ClusterFingerprint,
    MeshLabSession,
    MeshSessionRecord,
    MeshSessionStore,
    default_ledger_path,
)


def mock_fingerprint(
    *,
    api_server: str = "https://127.0.0.1:6443",
    kube_system_uid: str = "ks-uid-lab",
) -> ClusterFingerprint:
    return ClusterFingerprint(api_server=api_server, kube_system_uid=kube_system_uid)


def build_mesh_lab_session(
    *,
    ledger_path: Optional[Path] = None,
    helm_runner: Optional[Callable] = None,
    resolve_fingerprint: Optional[Callable[[], ClusterFingerprint]] = None,
    inventory_scan: Optional[Callable[[MeshSessionRecord], dict[str, Any]]] = None,
    active_run_check: Optional[Callable[[], bool]] = None,
    mesh_crds_present: Optional[Callable[[], bool]] = None,
    pin: Optional[HelmPin] = None,
    cluster: Optional[HelmClusterBinding] = None,
    post_install_probe: Optional[Callable[[MeshSessionRecord], dict[str, Any]]] = None,
    runtime_probe: Optional[Callable[[], tuple[str, str]]] = None,
    require_cluster_binding: bool = True,
    chart_preflight: Optional[Callable[[], Path]] = None,
    release_preflight: Optional[Callable[[], dict[str, Any]]] = None,
) -> MeshLabSession:
    """
    Build a session.

    Default helm_runner is unset (refuses live mutate).
    Helm success alone never marks ownership/health — pass ``post_install_probe``
    or return inventory from the runner.
    """
    fp_fn = resolve_fingerprint or mock_fingerprint
    resolved_pin = pin or HelmPin()

    def _cluster() -> Optional[HelmClusterBinding]:
        if cluster is not None:
            return cluster
        if not require_cluster_binding:
            return None
        # Derive binding from fingerprint so install cannot target ambient context.
        fp = fp_fn()
        return HelmClusterBinding(
            kubeconfig="C:/mock/kubeconfig",
            context="mock-context",
            fingerprint_key=fp.key(),
        )

    adapter = HelmAdapter(
        pin=resolved_pin,
        runner=helm_runner,
        cluster=_cluster(),
        post_install_probe=post_install_probe,
        runtime_probe=runtime_probe,
        require_cluster_binding=require_cluster_binding,
    )
    store = MeshSessionStore(ledger_path or default_ledger_path())

    def _install(rec: MeshSessionRecord) -> dict[str, Any]:
        # Keep a verified local chart. A repo/chart pin must not replace it.
        if not chart_ref_is_local(rec.chart or ""):
            rec.chart = resolved_pin.chart
        rec.chart_version = rec.chart_version or resolved_pin.chart_version
        rec.release_name = rec.release_name or resolved_pin.release_name
        rec.namespace = rec.namespace or resolved_pin.namespace
        return adapter.install(rec)

    def _uninstall(rec: MeshSessionRecord) -> dict[str, Any]:
        return adapter.uninstall(rec)

    def _inventory(rec: MeshSessionRecord) -> dict[str, Any]:
        if inventory_scan is not None:
            return inventory_scan(rec)
        # Unverified by default — never invent readiness from a prior command.
        return {
            "release_present": False,
            "aio_owned": False,
            "controller_healthy": False,
            "foreign_crs": False,
            "aio_experiment_crs": False,
            "foreign_workloads": False,
        }

    return MeshLabSession(
        store=store,
        resolve_fingerprint=fp_fn,
        helm_install=_install,
        helm_uninstall=_uninstall,
        inventory_scan=_inventory,
        active_run_check=active_run_check,
        mesh_crds_present=mesh_crds_present,
        session_pin=resolved_pin,
        chart_preflight=chart_preflight,
        release_preflight=release_preflight,
    )
