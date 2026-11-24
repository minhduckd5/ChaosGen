"""Lab Mesh session — Prepare / End-lab ledger (PR3). Mock-friendly; no live Helm required."""

from __future__ import annotations

import json
import logging
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal, Optional

from chaosgen.lab.chart_source import (
    ChartConfigError,
    assess_prepare_cluster,
    verify_prepare_chart,
)

logger = logging.getLogger(__name__)

SessionState = Literal[
    "absent",
    "preparing",
    "ready",
    "failed",
    "external",
    "tearing_down",
    "needs_recovery",
    "identity_unverified",
]

_LEDGER_NAME = "mesh_lab_session.json"
_DEFAULT_CHART = "chaos-mesh/chaos-mesh"
_DEFAULT_CHART_VERSION = "2.6.3"
_DEFAULT_RELEASE = "chaos-mesh"
_DEFAULT_NAMESPACE = "chaos-mesh"
_OWNED_BY = "aio"


@dataclass
class ClusterFingerprint:
    """Connection endpoint + cluster-attested UIDs (never URL alone for teardown)."""

    api_server: str
    kube_system_uid: str
    nodes_uid: Optional[str] = None

    def key(self) -> str:
        parts = [self.api_server.strip(), self.kube_system_uid.strip()]
        if self.nodes_uid:
            parts.append(self.nodes_uid.strip())
        return "|".join(parts)

    def verified(self) -> bool:
        return bool(self.api_server.strip() and self.kube_system_uid.strip())


@dataclass
class MeshSessionRecord:
    session_id: str
    fingerprint_key: str
    fingerprint: dict[str, Any]
    state: SessionState
    chart: str = _DEFAULT_CHART
    chart_version: str = _DEFAULT_CHART_VERSION
    release_name: str = _DEFAULT_RELEASE
    namespace: str = _DEFAULT_NAMESPACE
    intent_written_at: Optional[str] = None
    result_written_at: Optional[str] = None
    crds_retained: bool = True
    inventory: dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None
    owned_by: str = _OWNED_BY

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MeshSessionRecord":
        return cls(
            session_id=str(data["session_id"]),
            fingerprint_key=str(data["fingerprint_key"]),
            fingerprint=dict(data.get("fingerprint") or {}),
            state=data["state"],  # type: ignore[arg-type]
            chart=str(data.get("chart") or _DEFAULT_CHART),
            chart_version=str(data.get("chart_version") or _DEFAULT_CHART_VERSION),
            release_name=str(data.get("release_name") or _DEFAULT_RELEASE),
            namespace=str(data.get("namespace") or _DEFAULT_NAMESPACE),
            intent_written_at=data.get("intent_written_at"),
            result_written_at=data.get("result_written_at"),
            crds_retained=bool(data.get("crds_retained", True)),
            inventory=dict(data.get("inventory") or {}),
            error=data.get("error"),
            owned_by=str(data.get("owned_by") or _OWNED_BY),
        )


class MeshSessionConflict(RuntimeError):
    """Prepare/approve rejected while preparing or tearing_down / active run."""


class MeshSessionStore:
    """Durable ledger under CONFIG_DIR (injectable path for tests)."""

    def __init__(self, ledger_path: Path) -> None:
        self.ledger_path = Path(ledger_path)
        self._lock = threading.RLock()

    def load(self) -> Optional[MeshSessionRecord]:
        with self._lock:
            if not self.ledger_path.is_file():
                return None
            raw = json.loads(self.ledger_path.read_text(encoding="utf-8"))
            return MeshSessionRecord.from_dict(raw)

    def save(self, record: MeshSessionRecord) -> None:
        with self._lock:
            self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.ledger_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(record.to_dict(), indent=2), encoding="utf-8")
            tmp.replace(self.ledger_path)

    def clear(self) -> None:
        with self._lock:
            if self.ledger_path.is_file():
                self.ledger_path.unlink()


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def default_ledger_path() -> Path:
    from chaosgen.config.paths import CONFIG_DIR, ensure_config_dir

    ensure_config_dir()
    return CONFIG_DIR / _LEDGER_NAME


def reconcile_ready_allowed(
    *,
    inventory: dict[str, Any],
    record: MeshSessionRecord,
    fingerprint: Optional[ClusterFingerprint],
) -> tuple[bool, str]:
    """
    Release presence alone is insufficient.
    Ready requires fingerprint match + AIO ownership + dependency health.
    """
    if not inventory.get("release_present"):
        return False, "release not present"
    if fingerprint is None or not fingerprint.verified():
        return False, "fingerprint unverified on reconcile"
    if fingerprint.key() != record.fingerprint_key:
        return False, "fingerprint mismatch on reconcile"
    if not inventory.get("aio_owned"):
        return False, "ownership not verified on reconcile"
    if not inventory.get("controller_healthy"):
        return False, "dependency health not verified on reconcile"
    # MODIFIED: Do not mark Prepare ready when the daemon uses the wrong CRI.
    if inventory.get("daemon_runtime_compatible") is False:
        return False, str(inventory.get("daemon_runtime_error") or "chaos-daemon runtime incompatible")
    return True, ""


class MeshLabSession:
    """
    Lab-session Prepare / End-lab orchestrator.

    ``_mute`` is the single atomic mutex for run-claim and tearing_down transitions.
    Helm / identity / inventory are injectable callables for mock tests.
    """

    def __init__(
        self,
        *,
        store: MeshSessionStore,
        resolve_fingerprint: Callable[[], ClusterFingerprint],
        helm_install: Callable[[MeshSessionRecord], dict[str, Any]],
        helm_uninstall: Callable[[MeshSessionRecord], dict[str, Any]],
        inventory_scan: Callable[[MeshSessionRecord], dict[str, Any]],
        active_run_check: Optional[Callable[[], bool]] = None,
        mesh_crds_present: Optional[Callable[[], bool]] = None,
        session_pin: Any = None,
        chart_preflight: Optional[Callable[[], Path]] = None,
        release_preflight: Optional[Callable[[], dict[str, Any]]] = None,
    ) -> None:
        self.store = store
        self.resolve_fingerprint = resolve_fingerprint
        self.helm_install = helm_install
        self.helm_uninstall = helm_uninstall
        self.inventory_scan = inventory_scan
        self.active_run_check = active_run_check or (lambda: False)
        self.mesh_crds_present = mesh_crds_present
        self.session_pin = session_pin
        self.chart_preflight = chart_preflight or verify_prepare_chart
        self.release_preflight = release_preflight or (
            lambda: {"release_present": False, "partial_workloads": False}
        )
        # --- START MODIFICATION ---
        # Single atomic mutex: run claim + tearing_down share this lock.
        self._mute = threading.RLock()
        self._run_claimed = False
        # --- END MODIFICATION ---

    def current(self) -> Optional[MeshSessionRecord]:
        return self.store.load()

    def status_dict(self) -> dict[str, Any]:
        rec = self.store.load()
        active_run = bool(self._run_claimed or self.active_run_check())
        if rec is None:
            return {
                "state": "absent",
                "session_id": None,
                "can_prepare": not active_run,
                "can_teardown": False,
                "claims_blocked": False,
                "run_claimed": self._run_claimed,
                "active_run": active_run,
                "chart": _DEFAULT_CHART,
                "chart_version": _DEFAULT_CHART_VERSION,
            }
        can_teardown = (
            rec.state in ("ready", "failed", "needs_recovery") and not active_run
        )
        return {
            "state": rec.state,
            "session_id": rec.session_id or None,
            "fingerprint_key": rec.fingerprint_key or None,
            "error": rec.error,
            "crds_retained": rec.crds_retained,
            "inventory": rec.inventory,
            "chart": rec.chart,
            "chart_version": rec.chart_version,
            "can_prepare": (
                rec.state
                in ("absent", "failed", "needs_recovery", "identity_unverified", "ready")
                and not active_run
                and rec.state not in ("preparing", "tearing_down")
            ),
            "can_teardown": can_teardown,
            "claims_blocked": rec.state in ("preparing", "tearing_down"),
            "run_claimed": self._run_claimed,
            "active_run": active_run,
        }

    def claims_blocked(self) -> bool:
        rec = self.store.load()
        return rec is not None and rec.state in ("preparing", "tearing_down")

    def assert_claims_allowed(self) -> None:
        with self._mute:
            rec = self.store.load()
            if rec is not None and rec.state in ("preparing", "tearing_down"):
                raise MeshSessionConflict(
                    f"lab session state={rec.state!r}; reject experiment claims"
                )
            if self._run_claimed:
                raise MeshSessionConflict("run already claimed; reject experiment claims")

    def try_claim_run(self) -> bool:
        """Atomically claim a run slot; fails if preparing/tearing_down or already claimed."""
        with self._mute:
            rec = self.store.load()
            if rec is not None and rec.state in ("preparing", "tearing_down"):
                return False
            if self._run_claimed:
                return False
            if self.active_run_check():
                return False
            self._run_claimed = True
            return True

    def release_run_claim(self) -> None:
        with self._mute:
            self._run_claimed = False

    def reconcile(self) -> MeshSessionRecord:
        """Restart recovery — ready only when fingerprint+ownership+health verified."""
        with self._mute:
            rec = self.store.load()
            if rec is None:
                if self.mesh_crds_present and self.mesh_crds_present():
                    fp = self._safe_fingerprint()
                    external = MeshSessionRecord(
                        session_id=str(uuid.uuid4()),
                        fingerprint_key=fp.key() if fp and fp.verified() else "unknown",
                        fingerprint=asdict(fp) if fp else {},
                        state="external",
                        inventory={"note": "CRDs present without AIO ledger"},
                    )
                    self.store.save(external)
                    return external
                return MeshSessionRecord(
                    session_id="",
                    fingerprint_key="",
                    fingerprint={},
                    state="absent",
                )

            recovering_installed_release = (
                rec.state == "needs_recovery"
                and bool(rec.intent_written_at)
                and bool(rec.error)
                and (
                    rec.error.startswith("install reported success but not ready:")
                    or rec.error.startswith("reconcile blocked:")
                    or rec.error.startswith("reconcile inventory failed:")
                )
            )
            if rec.state == "preparing" or recovering_installed_release:
                try:
                    inv = self.inventory_scan(rec)
                except Exception as exc:
                    rec.state = "needs_recovery"
                    rec.error = f"reconcile inventory failed: {exc}"
                    self.store.save(rec)
                    return rec
                rec.inventory = inv
                fp = self._safe_fingerprint()
                ok, reason = reconcile_ready_allowed(
                    inventory=inv, record=rec, fingerprint=fp
                )
                if ok and recovering_installed_release and not inv.get(
                    "recovery_identity_verified"
                ):
                    ok, reason = False, str(
                        inv.get("recovery_identity_error")
                        or "release/session identity not verified on recovery"
                    )
                if ok:
                    rec.state = "ready"
                    rec.result_written_at = _utcnow()
                    rec.error = None
                else:
                    rec.state = "needs_recovery"
                    rec.error = f"reconcile blocked: {reason}"
                self.store.save(rec)
                return rec

            if rec.state == "tearing_down":
                rec.state = "needs_recovery"
                rec.error = "teardown interrupted; needs_recovery"
                self.store.save(rec)
                return rec

            return rec

    def prepare(self) -> MeshSessionRecord:
        """Operator Prepare CTA — intent before Helm mutate."""
        with self._mute:
            existing = self.store.load()
            if existing and existing.state in ("preparing", "tearing_down"):
                raise MeshSessionConflict(
                    f"cannot prepare while state={existing.state!r}"
                )
            if self._run_claimed or self.active_run_check():
                raise MeshSessionConflict("active run claim; refuse prepare")
            if existing and existing.state == "ready":
                return existing

            fp = self.resolve_fingerprint()
            if not fp.verified():
                rec = MeshSessionRecord(
                    session_id=str(uuid.uuid4()),
                    fingerprint_key="",
                    fingerprint=asdict(fp),
                    state="identity_unverified",
                    error="fingerprint incomplete; refuse prepare",
                )
                self.store.save(rec)
                return rec

            if (
                existing
                and existing.state == "external"
                and existing.fingerprint_key == fp.key()
            ):
                return existing

            # Chart bytes are checked before the preparing ledger write and before Helm.
            try:
                chart_path = Path(self.chart_preflight()).resolve()
            except ChartConfigError:
                raise
            if not chart_path.is_file():
                raise ChartConfigError(
                    f"chart configuration error: vendored chart missing: {chart_path}"
                )

            scan = dict(self.release_preflight() or {})
            block = assess_prepare_cluster(scan)
            if block:
                rec = existing or MeshSessionRecord(
                    session_id=str(uuid.uuid4()),
                    fingerprint_key=fp.key(),
                    fingerprint=asdict(fp),
                    release_name=getattr(self.session_pin, "release_name", None)
                    or _DEFAULT_RELEASE,
                    namespace=getattr(self.session_pin, "namespace", None)
                    or _DEFAULT_NAMESPACE,
                )
                rec.state = "needs_recovery"
                rec.error = block
                rec.result_written_at = _utcnow()
                if not rec.fingerprint_key:
                    rec.fingerprint_key = fp.key()
                    rec.fingerprint = asdict(fp)
                self.store.save(rec)
                return rec

            if existing and existing.session_id and existing.fingerprint_key == fp.key():
                session_id = existing.session_id
            else:
                session_id = str(uuid.uuid4())

            rec = MeshSessionRecord(
                session_id=session_id,
                fingerprint_key=fp.key(),
                fingerprint=asdict(fp),
                state="preparing",
                intent_written_at=_utcnow(),
                chart=str(chart_path),
                chart_version=getattr(self.session_pin, "chart_version", None)
                or _DEFAULT_CHART_VERSION,
                release_name=getattr(self.session_pin, "release_name", None)
                or _DEFAULT_RELEASE,
                namespace=getattr(self.session_pin, "namespace", None)
                or _DEFAULT_NAMESPACE,
            )
            self.store.save(rec)

            try:
                result = self.helm_install(rec)
            except Exception as exc:
                rec.state = "failed"
                rec.error = str(exc)
                rec.result_written_at = _utcnow()
                self.store.save(rec)
                return rec

            if result.get("success"):
                inv = dict(result.get("inventory") or {})
                # Prepare success still requires ownership+health markers from adapter.
                ok, reason = reconcile_ready_allowed(
                    inventory=inv, record=rec, fingerprint=fp
                )
                if ok:
                    rec.state = "ready"
                    rec.inventory = inv
                    rec.error = None
                else:
                    rec.state = "needs_recovery"
                    rec.inventory = inv
                    rec.error = f"install reported success but not ready: {reason}"
            else:
                rec.state = "failed"
                rec.error = str(result.get("error") or "helm_install failed")
            rec.result_written_at = _utcnow()
            self.store.save(rec)
            return rec

    def end_lab(self) -> MeshSessionRecord:
        """Operator End-lab — inventory policy; CRDs retained by default."""
        with self._mute:
            rec = self.store.load()
            if rec is None or rec.state in ("absent",):
                raise MeshSessionConflict("no lab session to tear down")
            if rec.state == "external":
                raise MeshSessionConflict(
                    "external Mesh session; teardown refused (no AIO ownership)"
                )
            if rec.state == "tearing_down":
                raise MeshSessionConflict("teardown already in progress")

            # Same atomic lock as try_claim_run: refuse if run claimed / active.
            if self._run_claimed or self.active_run_check():
                raise MeshSessionConflict(
                    "active experiment run claim; refuse teardown"
                )

            # MODIFIED: fingerprint mismatch refuses teardown without rewriting the ledger.
            # A stub resolver (mock fingerprint) must not flip a ready session to
            # identity_unverified. Cluster drift still blocks uninstall.
            fp = self._safe_fingerprint()
            if fp is None or not fp.verified() or fp.key() != rec.fingerprint_key:
                raise MeshSessionConflict(
                    "identity_unverified; refuse auto-teardown"
                )

            # Atomic transition to tearing_down under shared mutex.
            rec.state = "tearing_down"
            self.store.save(rec)

            try:
                inv = self.inventory_scan(rec)
            except Exception as exc:
                rec.state = "needs_recovery"
                rec.error = f"inventory incomplete: {exc}"
                self.store.save(rec)
                return rec

            rec.inventory = inv
            # MODIFIED: incomplete scan and residual experiment CRs stop teardown.
            # Lab session_id is not an experiment run_id; CRs are not deleted to continue.
            if inv.get("unavailable") or inv.get("scan_complete") is False:
                rec.state = "needs_recovery"
                rec.error = str(inv.get("error") or "inventory unavailable; refuse teardown")
                rec.crds_retained = True
                self.store.save(rec)
                return rec
            if inv.get("foreign_crs") or inv.get("aio_experiment_crs"):
                rec.state = "needs_recovery"
                rec.error = (
                    "refuse teardown: foreign or residual experiment CRs present; "
                    "lab session_id is not an experiment run_id; "
                    "CRs are not deleted to continue teardown"
                )
                rec.crds_retained = True
                self.store.save(rec)
                return rec
            # Objects outside the verified Helm release manifest are not removed.
            if inv.get("foreign_workloads"):
                rec.state = "needs_recovery"
                rec.error = "refuse teardown: foreign workloads outside AIO ownership"
                rec.crds_retained = True
                self.store.save(rec)
                return rec

            try:
                result = self.helm_uninstall(rec)
            except Exception as exc:
                rec.state = "needs_recovery"
                rec.error = str(exc)
                self.store.save(rec)
                return rec

            rec.crds_retained = True
            if result.get("success"):
                rec.state = "absent"
                rec.error = None
                rec.result_written_at = _utcnow()
                rec.inventory = {
                    **inv,
                    "crds_retained": True,
                    "workloads_removed": True,
                    "foreign_deleted": False,
                }
                self.store.save(rec)
                self.store.clear()
                return rec

            rec.state = "needs_recovery"
            rec.error = str(result.get("error") or "helm_uninstall failed")
            self.store.save(rec)
            return rec

    def _safe_fingerprint(self) -> Optional[ClusterFingerprint]:
        try:
            return self.resolve_fingerprint()
        except Exception as exc:
            logger.info("fingerprint resolve failed: %s", exc)
            return None
