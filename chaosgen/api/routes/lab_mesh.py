"""Lab Mesh session API — status / prepare / teardown (PR3)."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query, Request

from chaosgen.api.deps import GatewaySecretDep, MutatingLockDep, OperatorDep, OrchestratorDep
from chaosgen.advisor.setup_recompile import recompile_after_setup
from chaosgen.config.settings import load_settings
from chaosgen.lab.chart_source import ChartConfigError
from chaosgen.lab.live_bind import BindingAssessment, bind_from_orchestrator, profile_mesh_session
from chaosgen.lab.mesh_session import MeshSessionConflict

router = APIRouter(prefix="/v1/lab/mesh", tags=["lab-mesh"])


SystemQuery = Query(None, max_length=64, pattern=r"^[A-Za-z0-9_-]+$",
                    description="Kubernetes Connect profile id; omitted, the active profile (the Boutique lab).")


def _resolve_binding(request: Request, orch: Any, system: Optional[str] = None):
    """Injected sessions win. Otherwise bind from the Connect profile.

    With ``system`` the named profile is bound with its own ledger and cached per profile; the active
    profile's session (the one runs claim) is left untouched.

    An unavailable binding is not cached as a mock session and does not write
    the ledger.
    """
    if system:
        return profile_mesh_session(orch, system, bind=bind_from_orchestrator)

    sess = getattr(request.app.state, "mesh_lab_session", None)
    if sess is None:
        sess = getattr(orch, "_mesh_lab_session", None)
        if sess is not None:
            request.app.state.mesh_lab_session = sess
    if sess is not None:
        assessment = getattr(sess, "binding_assessment", None)
        if not isinstance(assessment, BindingAssessment):
            assessment = BindingAssessment(
                available=True,
                reasons=[],
                profile_id="injected",
            )
        return sess, assessment

    bound = bind_from_orchestrator(orch)
    request.app.state.lab_mesh_binding = bound.assessment
    if bound.session is not None:
        request.app.state.mesh_lab_session = bound.session
        orch._mesh_lab_session = bound.session
    return bound.session, bound.assessment


def _unavailable(assessment: BindingAssessment) -> HTTPException:
    detail = "unavailable: " + "; ".join(assessment.reasons or ["lab binding incomplete"])
    return HTTPException(status_code=409, detail=detail)


def _record_payload(rec) -> dict[str, Any]:
    if rec is None:
        return {"state": "absent"}
    return {
        "state": rec.state,
        "session_id": rec.session_id or None,
        "fingerprint_key": getattr(rec, "fingerprint_key", None) or None,
        "error": getattr(rec, "error", None),
        "crds_retained": getattr(rec, "crds_retained", True),
        "inventory": getattr(rec, "inventory", None) or {},
        "chart": getattr(rec, "chart", None),
        "chart_version": getattr(rec, "chart_version", None),
    }


def _recompile_ready_session(
    rec: Any, orch: Any, *, event_kind: str, system: Optional[str] = None
) -> dict[str, Any]:
    if system:
        # Setup recompile serves the advisor's Boutique report; another profile's Prepare does not feed it.
        return {"triggered": False, "reason": "not_active_profile", "ready": 0}
    settings = getattr(orch, "_cg_settings", None) or load_settings()
    outcome = recompile_after_setup(
        record=rec, settings=settings, event_kind=event_kind
    )
    report = outcome.pop("report", None)
    if report is not None and report.generated_experiments:
        orch.run_ai_experiment(report)
    return outcome


@router.get(
    "",
    summary="Lab Mesh session status",
)
def lab_mesh_status(
    request: Request,
    orch: OrchestratorDep = None,
    system: Optional[str] = SystemQuery,
) -> dict[str, Any]:
    sess, assessment = _resolve_binding(request, orch, system)
    if sess is None:
        return {
            "state": "unavailable",
            "session_id": None,
            "can_prepare": False,
            "can_teardown": False,
            "active_run": False,
            "run_claimed": False,
            "binding": assessment.to_dict(),
            "auto_approve": False,
            "auto_inject": False,
        }
    body = sess.status_dict()
    body["auto_approve"] = False
    body["auto_inject"] = False
    body["binding"] = assessment.to_dict()
    evidence = getattr(sess, "last_active_run_evidence", None) or {}
    if isinstance(evidence, dict) and evidence.get("last"):
        body["active_run_evidence"] = evidence["last"]
    if not assessment.available:
        body["can_prepare"] = False
        body["can_teardown"] = False
        body["state"] = "unavailable"
    return body


@router.post(
    "/reconcile",
    summary="Reconcile an installed Chaos Mesh lab session",
    description=(
        "Read-only cluster checks before a guarded ledger state transition; "
        "never installs or injects."
    ),
)
def lab_mesh_reconcile(
    request: Request,
    orch: OrchestratorDep = None,
    system: Optional[str] = SystemQuery,
    lock: MutatingLockDep = None,
    operator: OperatorDep = None,
    _: GatewaySecretDep = None,
) -> dict[str, Any]:
    with lock:
        sess, assessment = _resolve_binding(request, orch, system)
        if sess is None or not assessment.available:
            raise _unavailable(assessment)
        rec = sess.reconcile()
        recompile = _recompile_ready_session(rec, orch, event_kind="reconcile", system=system)
        return {
            "reconciled": rec.state == "ready",
            "auto_approved": False,
            "auto_injected": False,
            "session": _record_payload(rec),
            "operator": operator,
            "recompile": recompile,
        }


@router.post(
    "/prepare",
    summary="Prepare Chaos Mesh lab session (mutating)",
    description="Intent-before-install Prepare. Does not approve or inject experiments.",
)
def lab_mesh_prepare(
    request: Request,
    orch: OrchestratorDep = None,
    system: Optional[str] = SystemQuery,
    lock: MutatingLockDep = None,
    operator: OperatorDep = None,
    _: GatewaySecretDep = None,
) -> dict[str, Any]:
    with lock:
        sess, assessment = _resolve_binding(request, orch, system)
        if sess is None or not assessment.available:
            raise _unavailable(assessment)
        try:
            rec = sess.prepare()
        except MeshSessionConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ChartConfigError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        recompile = _recompile_ready_session(rec, orch, event_kind="prepare", system=system)
        # Explicit non-goals: prepare must not touch HITL queue / inject.
        return {
            "prepared": rec.state == "ready",
            "auto_approved": False,
            "auto_injected": False,
            "session": _record_payload(rec),
            "operator": operator,
            "recompile": recompile,
        }


@router.post(
    "/teardown",
    summary="End lab Mesh session (mutating)",
    description="Inventory-based teardown; retains CRDs; refuses foreign ownership.",
)
def lab_mesh_teardown(
    request: Request,
    orch: OrchestratorDep = None,
    system: Optional[str] = SystemQuery,
    lock: MutatingLockDep = None,
    operator: OperatorDep = None,
    _: GatewaySecretDep = None,
) -> dict[str, Any]:
    with lock:
        sess, assessment = _resolve_binding(request, orch, system)
        if sess is None or not assessment.available:
            raise _unavailable(assessment)
        try:
            rec = sess.end_lab()
        except MeshSessionConflict as exc:
            evidence = getattr(sess, "last_active_run_evidence", None) or {}
            last = evidence.get("last") if isinstance(evidence, dict) else None
            detail = str(exc)
            if isinstance(last, dict) and last.get("active"):
                fired = [
                    str(p.get("path"))
                    for p in (last.get("paths") or [])
                    if isinstance(p, dict) and p.get("active")
                ]
                run_ids: list[Any] = []
                lab_session_id = None
                for p in last.get("paths") or []:
                    if isinstance(p, dict) and p.get("path") == "cluster_experiment_crs":
                        run_ids = list(p.get("experiment_run_ids") or [])
                        lab_session_id = p.get("lab_session_id")
                detail = (
                    "active experiment run; refuse teardown; "
                    f"paths={fired}; "
                    f"experiment_run_ids={run_ids}; "
                    f"lab_session_id={lab_session_id}; "
                    "an in-memory claim is not required; "
                    "lab session_id is not an experiment run_id; "
                    "CRs are not deleted to continue teardown"
                )
            raise HTTPException(status_code=409, detail=detail) from exc
        inv = getattr(rec, "inventory", None) or {}
        return {
            "torn_down": rec.state == "absent",
            "foreign_deleted": bool(inv.get("foreign_deleted", False)),
            "crds_retained": bool(getattr(rec, "crds_retained", True)),
            "session": _record_payload(rec),
            "operator": operator,
        }
