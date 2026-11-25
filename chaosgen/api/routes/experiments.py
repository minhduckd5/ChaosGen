"""Experiment execution and history routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from chaosgen.api.deps import GatewaySecretDep, MutatingLockDep, OperatorDep, OrchestratorDep
from chaosgen.schemas.scenarios import ChaosExperiment
from chaosgen.storage.run_resolver import resolve_run_history

router = APIRouter(prefix="/v1", tags=["experiments"])
_ACTIVE_STATES = frozenset({"steady_state_check", "injecting", "verifying", "rollback"})


@router.get(
    "/experiments/history",
    summary="List experiment run history with terminal outcomes",
    description=(
        "Returns aggregated run history resolved from audit records and history store, "
        "eliminating orphaned [STARTED] statuses."
    ),
)
def get_experiment_history(
    orch: OrchestratorDep = None,
) -> dict[str, Any]:
    audit_store = getattr(orch, "audit_store", None)
    history_store = getattr(orch, "history_store", None)
    runs = resolve_run_history(audit_store=audit_store, history_store=history_store)
    active = getattr(orch, "_run_id", None) if getattr(orch, "state", "idle") in _ACTIVE_STATES else None
    for run in runs:
        if active and run.get("run_id") == active and run.get("outcome") in (None, "NOT_JUDGED", "UNKNOWN"):
            # the audit shows the injection ended, but verification is still deciding the outcome
            run["status"], run["outcome"] = "RUNNING", None
    return {
        "count": len(runs),
        "runs": runs,
    }


@router.post(
    "/experiments/run",
    summary="Execute experiment via direct operator hatch (mutating)",
    description=(
        "Executes a single experiment without the queue. Applies the approval role, readiness, "
        "success-check and selector gates (422 if blocked), pre-validates blast radius policies, "
        "enforces idle state (409 if active), and emits an audit event marking operator_direct path."
    ),
)
def run_direct_experiment(
    experiment: ChaosExperiment,
    orch: OrchestratorDep = None,
    lock: MutatingLockDep = None,
    operator: OperatorDep = None,
    _: GatewaySecretDep = None,
) -> dict[str, Any]:
    # 409 guard: only allow run from idle
    if orch.state != "idle":
        raise HTTPException(
            status_code=409,
            detail=(f"Cannot run experiment: orchestrator is not idle (current state: '{orch.state}')"
                    + (". Arm or clear the pending queue and approvals first." if orch.state == "pending_approval" else "")),
        )

    # Pre-validate blast radius (422 if violation)
    controller = getattr(orch, "blast_radius_controller", None)
    if controller is not None:
        try:
            controller.validate_experiment(experiment)
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail=f"Blast radius validation failed: {exc}",
            )

    # --- START MODIFICATION ---
    # G2: claim under lock; execute outside so HALT/secrets are not blocked
    with lock:
        if orch.state != "idle":
            raise HTTPException(
                status_code=409,
                detail=f"Cannot run experiment: orchestrator is not idle (current state: '{orch.state}')",
            )
        orch.set_audit_context(actor=operator, path_used="operator_direct")
        if not orch.claim_api_run():
            raise HTTPException(
                status_code=409,
                detail="Cannot run experiment: another execution is already in progress",
            )
    try:
        result = orch.run_experiment(experiment)
        if result.get("outcome") == "BLOCKED":
            raise HTTPException(status_code=422, detail=f"Direct run blocked: {result.get('reason')}")
        return {
            "status": "started",
            "run_id": getattr(orch, "_run_id", None),
            "result": result,
        }
    finally:
        with lock:
            orch.release_api_run()
    # --- END MODIFICATION ---
