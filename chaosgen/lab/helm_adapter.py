"""Pinned Chaos Mesh Helm adapter (PR3). Runner is injectable — no live cluster required."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, Callable, Optional, Sequence

from chaosgen.lab.mesh_session import (
    MeshSessionRecord,
    _DEFAULT_CHART,
    _DEFAULT_CHART_VERSION,
    _DEFAULT_NAMESPACE,
    _DEFAULT_RELEASE,
    _OWNED_BY,
)

logger = logging.getLogger(__name__)

HelmRunner = Callable[[Sequence[str]], dict[str, Any]]
PostInstallProbe = Callable[[MeshSessionRecord], dict[str, Any]]


@dataclass(frozen=True)
class HelmPin:
    chart: str = _DEFAULT_CHART
    chart_version: str = _DEFAULT_CHART_VERSION
    release_name: str = _DEFAULT_RELEASE
    namespace: str = _DEFAULT_NAMESPACE
    owned_by_label: str = f"chaosgen.io/owned-by={_OWNED_BY}"
    session_label_key: str = "chaosgen.io/lab-session"


@dataclass(frozen=True)
class HelmClusterBinding:
    """
    Explicit cluster target for Helm — never rely on ambient current-context.

    ``fingerprint_key`` must match the verified lab-session fingerprint.
    """

    kubeconfig: str
    context: str
    fingerprint_key: str


class HelmAdapter:
    """
    Build pinned helm upgrade/install and uninstall command lines.

    ``runner`` executes argv and returns ``{success: bool, error?: str, inventory?: dict}``.
    Command success is NOT readiness evidence — ownership/health come only from
    ``inventory`` returned by the runner and/or ``post_install_probe``.
    """

    def __init__(
        self,
        *,
        pin: Optional[HelmPin] = None,
        runner: Optional[HelmRunner] = None,
        cluster: Optional[HelmClusterBinding] = None,
        post_install_probe: Optional[PostInstallProbe] = None,
        require_cluster_binding: bool = True,
    ) -> None:
        self.pin = pin or HelmPin()
        self.runner = runner
        self.cluster = cluster
        self.post_install_probe = post_install_probe
        self.require_cluster_binding = require_cluster_binding

    def _cluster_argv_suffix(self) -> list[str]:
        if self.cluster is None:
            return []
        return [
            "--kubeconfig",
            self.cluster.kubeconfig,
            "--kube-context",
            self.cluster.context,
        ]

    def _binding_error(self, record: MeshSessionRecord) -> Optional[str]:
        if not self.require_cluster_binding:
            return None
        if self.cluster is None:
            return (
                "helm cluster binding required "
                "(kubeconfig/context/fingerprint); refusing ambient current-context"
            )
        if not self.cluster.kubeconfig.strip() or not self.cluster.context.strip():
            return "helm cluster binding incomplete (kubeconfig/context)"
        if not self.cluster.fingerprint_key.strip():
            return "helm cluster binding missing fingerprint_key"
        if record.fingerprint_key and record.fingerprint_key != self.cluster.fingerprint_key:
            return (
                "fingerprint mismatch: helm target fingerprint_key does not match "
                "session ledger (refusing cross-cluster mutate)"
            )
        return None

    def _pin_matches_record(self, record: MeshSessionRecord) -> Optional[str]:
        """Refuse teardown when adapter pin drifted from ledger identity."""
        checks = (
            ("release_name", self.pin.release_name, record.release_name),
            ("namespace", self.pin.namespace, record.namespace),
            ("chart", self.pin.chart, record.chart),
            ("chart_version", self.pin.chart_version, record.chart_version),
        )
        for label, pin_v, rec_v in checks:
            if str(rec_v or "") and str(pin_v) != str(rec_v):
                return (
                    f"helm pin {label}={pin_v!r} differs from session ledger "
                    f"{label}={rec_v!r}; refusing uninstall"
                )
        return None

    def install_argv(self, record: MeshSessionRecord) -> list[str]:
        # --- START MODIFICATION ---
        # Chaos Mesh 2.6.3 chart values key is customLabels (not commonLabels).
        # Provenance: tests/fixtures/helm/official/PROVENANCE.md
        pin = self.pin
        custom_labels = {
            pin.session_label_key: record.session_id,
            "chaosgen.io/owned-by": _OWNED_BY,
        }
        argv = [
            "helm",
            "upgrade",
            "--install",
            pin.release_name,
            pin.chart,
            "--version",
            pin.chart_version,
            "--namespace",
            pin.namespace,
            "--create-namespace",
            "--set-json",
            f"customLabels={json.dumps(custom_labels, separators=(',', ':'))}",
        ]
        argv.extend(self._cluster_argv_suffix())
        return argv
        # --- END MODIFICATION ---

    def uninstall_argv(self, record: MeshSessionRecord) -> list[str]:
        # --- START MODIFICATION ---
        # Always target ledger identity (not ambient/current pin alone).
        release = record.release_name or self.pin.release_name
        namespace = record.namespace or self.pin.namespace
        argv = [
            "helm",
            "uninstall",
            release,
            "--namespace",
            namespace,
            "--wait",
        ]
        argv.extend(self._cluster_argv_suffix())
        return argv
        # --- END MODIFICATION ---

    def install(self, record: MeshSessionRecord) -> dict[str, Any]:
        bind_err = self._binding_error(record)
        if bind_err:
            return {"success": False, "error": bind_err, "argv": self.install_argv(record)}

        argv = self.install_argv(record)
        if self.runner is None:
            return {
                "success": False,
                "error": "helm runner not configured (refusing live cluster mutate in unset adapter)",
                "argv": argv,
            }
        result = dict(self.runner(argv) or {})
        result.setdefault("argv", argv)

        # --- START MODIFICATION ---
        # Command success ≠ readiness. Never invent release/ownership/health.
        inv = dict(result.get("inventory") or {})
        if self.post_install_probe is not None:
            try:
                probed = dict(self.post_install_probe(record) or {})
            except Exception as exc:
                return {
                    "success": False,
                    "error": f"post-install probe failed: {exc}",
                    "argv": argv,
                    "inventory": inv,
                }
            inv.update(probed)
        # Metadata only (not readiness booleans).
        inv.setdefault("chart", self.pin.chart)
        inv.setdefault("chart_version", self.pin.chart_version)
        result["inventory"] = inv
        # --- END MODIFICATION ---
        return result

    def uninstall(self, record: MeshSessionRecord) -> dict[str, Any]:
        bind_err = self._binding_error(record)
        if bind_err:
            return {"success": False, "error": bind_err, "argv": self.uninstall_argv(record)}

        pin_err = self._pin_matches_record(record)
        if pin_err:
            return {"success": False, "error": pin_err, "argv": self.uninstall_argv(record)}

        argv = self.uninstall_argv(record)
        if self.runner is None:
            return {
                "success": False,
                "error": "helm runner not configured (refusing live cluster mutate in unset adapter)",
                "argv": argv,
            }
        result = dict(self.runner(argv) or {})
        result.setdefault("argv", argv)
        # CRDs are never deleted by this adapter (Helm CRD retain policy).
        result.setdefault("crds_retained", True)
        return result
