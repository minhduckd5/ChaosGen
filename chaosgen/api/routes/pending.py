"""Pending queue list + approve / reject-all (mutating)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Path, Query
from chaosgen.schemas.faults import scenario_content_id

from chaosgen.api.deps import GatewaySecretDep, MutatingLockDep, OperatorDep, OrchestratorDep
from chaosgen.storage.run_queue import QUEUED, queue_info, queue_stage

router = APIRouter(prefix="/v1", tags=["pending"])


def _fault_details(exp) -> list[str]:
    details = []
    for fault in getattr(exp, "faults", None) or []:
        dump = getattr(fault, "model_dump", None)
        if callable(dump):
            values = dump(mode="json", exclude_none=True, exclude={"fault_type", "interface"})
            details.append(", ".join(f"{key}={value}" for key, value in values.items()))
    return details


def _has_abort(exp) -> bool:
    check = getattr(exp, "steady_state_check", None)
    return isinstance(check, dict) and bool(check.get("abort_if"))


def _pending_summary(orch) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    report = getattr(orch, "pending_report", None)
    sci_scores = getattr(report, "sci_scores", None) or []
    hypotheses = getattr(report, "hypotheses", None) or []
    anomalies_found = getattr(report, "anomalies_found", 0)
    consumed_approvals = getattr(orch, "_consumed_approvals", set())

    for index, exp in enumerate(orch.get_pending_experiments()):
        faults = []
        for fault in getattr(exp, "faults", None) or []:
            ft = getattr(fault, "fault_type", None)
            faults.append(ft.value if hasattr(ft, "value") else str(ft))
        target = getattr(exp, "target", None)
        sci = sci_scores[index] if index < len(sci_scores) else None
        hyp = hypotheses[index] if index < len(hypotheses) else None

        name = getattr(exp, "name", "") or f"experiment-{index}"
        if name in consumed_approvals:
            continue  # already run. The index of the others must not shift.
        is_catalog = (anomalies_found == 0 and not name.startswith("ai-"))
        info = queue_info(exp)
        stage = queue_stage(exp)
        origin = info.get("origin") or ("catalog" if is_catalog else "ai_advisor")
        from chaosgen.evaluation.target_contract import has_target_verification

        has_criteria = has_target_verification(getattr(exp, "steady_state_check", None), exp.target.name)
        readiness = getattr(exp, "readiness_state", None)
        reasons = list(getattr(exp, "readiness_reasons", None) or [])
        if not has_criteria:
            if readiness == "ready":
                readiness = "requires_setup"
            # listed even when another gate already failed, so the operator fixes both at once
            reasons.append("Target-specific steady-state criteria missing; "
                           "set a success check in the Catalog, then stage again or approve")

        # --- START MODIFICATION ---
        # MS-Q0: per-item pin from stage — never overwrite with live Active.
        infra_id = getattr(exp, "pinned_infra_id", None)
        # --- END MODIFICATION ---

        rows.append(
            {
                "index": index,
                "scenario_id": scenario_content_id(exp),
                "name": name,
                "target": getattr(target, "name", None) if target else None,
                "namespace": getattr(target, "namespace", None) if target else None,
                "fault_types": faults,
                "fault_details": _fault_details(exp),
                "automatic_abort": _has_abort(exp),
                "description": getattr(exp, "description", None),
                "origin": origin,
                "queue": stage,
                "confidence": info["confidence"] if "confidence" in info else getattr(hyp, "confidence", None),
                "hypothesis": info.get("hypothesis") or (
                    getattr(hyp, "rationale", None) if hyp else getattr(exp, "description", None)),
                "sci_score": info["sci_score"] if "sci_score" in info else getattr(sci, "weighted_score", None),
                "consumed": name in consumed_approvals,
                "infra_id": infra_id,
                "readiness_state": readiness,
                "readiness_reasons": reasons,
                "batch": info.get("batch"),
                "arm_allowed": readiness == "ready" and has_criteria and stage == QUEUED and not info.get("batch"),
            }
        )
    return rows


@router.get("/pending")
def list_pending(orch: OrchestratorDep) -> dict[str, Any]:
    rows = _pending_summary(orch)
    # --- START MODIFICATION ---
    # MS-Q1: expose Settings Active inject infra_id for mismatch banner (≠ Dashboard filter).
    active_infra_id = None
    try:
        from chaosgen.config.infra_id import resolve_infra_id_from_settings

        active_infra_id = resolve_infra_id_from_settings(getattr(orch, "_cg_settings", None))
    except Exception:
        active_infra_id = None
    # --- END MODIFICATION ---
    return {
        "state": orch.state,
        "count": len(rows),
        "approval_count": sum(row["queue"] != QUEUED for row in rows),
        "queued_count": sum(row["queue"] == QUEUED for row in rows),
        "pending": rows,
        "active_infra_id": active_infra_id,
    }


_SCENARIO_ID = {"min_length": 64, "max_length": 64, "pattern": "^[a-f0-9]+$"}


# Deliberately not named /approve: that route used to inject, and a new UI on an old server must fail closed.
@router.post("/pending/{index}/approve-script", summary="Approve a script into the pending queue (never injects)")
def approve_script(
    orch: OrchestratorDep,
    lock: MutatingLockDep,
    operator: OperatorDep,
    _: GatewaySecretDep,
    index: int = Path(..., ge=0),
    expected_scenario_id: str = Query(..., **_SCENARIO_ID),
) -> dict[str, Any]:
    with lock:
        orch.set_audit_context(actor=operator, path_used="api_hitl")
        result = orch.approve_script(index, expected_scenario_id=expected_scenario_id)
    if not result.get("approved") and "mismatch" in (result.get("reason") or ""):
        raise HTTPException(status_code=409, detail=result["reason"])
    return result


@router.post(
    "/pending/{index}/arm",
    summary="Arm an approved script (HIGH risk: injects)",
    description=(
        "Requires X-Operator-Name and the script's fingerprint. Refuses anything not approved. "
        "Serialized by process mutating lock. Returns honesty dict (ran/outcome/reason). "
        "Dual-inject with GUI is an operational limit.\n\n"
        "Outcome semantics:\n"
        "- outcome='PASS' or 'FAIL' is an answer: every check held, or at least one did not.\n"
        "- outcome='INCONCLUSIVE', 'ERROR', 'BLOCKED' or 'ABORTED' means no answer (not measured, "
        "a runner error, refused before injection, or halted); 'reason' says why when it is known. "
        "GET /v1/audit/recent shows the 'notes' on the inject_finished event."
    ),
)
def arm_pending(
    orch: OrchestratorDep,
    lock: MutatingLockDep,
    operator: OperatorDep,
    _: GatewaySecretDep,
    index: int = Path(..., ge=0),
    expected_scenario_id: str = Query(..., **_SCENARIO_ID),
) -> dict[str, Any]:
    # --- START MODIFICATION ---
    # G2: claim under lock, run outside so HALT can accept cancel concurrently.
    with lock:
        orch.set_audit_context(actor=operator, path_used="api_hitl")
        if not orch.claim_api_run():
            raise HTTPException(
                status_code=409,
                detail="Cannot arm: another execution is already in progress",
            )
    try:
        result = orch.arm_and_run(index, expected_scenario_id=expected_scenario_id)
        reason = (result.get("reason") or "") if isinstance(result, dict) else ""
        if (
            isinstance(result, dict)
            and result.get("ran") is False
            and ("mismatch" in reason.lower() or reason.startswith("Run target "))
        ):
            raise HTTPException(status_code=409, detail=reason)
        return result
    finally:
        with lock:
            orch.release_api_run()
    # --- END MODIFICATION ---


@router.post(
    "/pending/reject-all",
    summary="Reject all pending experiments",
)
def reject_all_pending(
    orch: OrchestratorDep,
    lock: MutatingLockDep,
    operator: OperatorDep,
    _: GatewaySecretDep,
    stage: Literal["approval", "queued"] | None = Query(None, description="Clear only this list"),
) -> dict[str, Any]:
    with lock:
        orch.set_audit_context(actor=operator, path_used="api_hitl")
        if stage:
            orch.reject_stage(stage)
        else:
            orch.reject_all()
        return {"ok": True, "state": orch.state}


@router.post(
    "/pending/{index}/reject",
    summary="Reject single pending experiment",
)
@router.delete(
    "/pending/{index}",
    summary="Reject single pending experiment (DELETE synonym)",
)
def reject_single_pending(
    orch: OrchestratorDep,
    lock: MutatingLockDep,
    operator: OperatorDep,
    _: GatewaySecretDep,
    index: int = Path(..., ge=0),
    expected_scenario_id: str | None = Query(None, **_SCENARIO_ID),
) -> dict[str, Any]:
    with lock:
        items = orch.get_pending_experiments()
        if expected_scenario_id and (index >= len(items) or scenario_content_id(items[index]) != expected_scenario_id):
            raise HTTPException(status_code=409, detail="The queue changed. Review it before removing.")
        orch.set_audit_context(actor=operator, path_used="api_hitl")
        ok = orch.reject_pending_at(index)
        if not ok:
            return {
                "ok": False,
                "reason": f"invalid experiment index {index} or empty queue",
                "state": orch.state,
            }
        return {
            "ok": True,
            "state": orch.state,
            "remaining": len(orch.get_pending_experiments()),
        }
