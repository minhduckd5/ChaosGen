"""HALT / abort active experiment and resource maintenance (mutating)."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Query

from chaosgen.api.deps import (
    GatewaySecretDep,
    MutatingLockDep,
    OperatorDep,
    OrchestratorDep,
)
from chaosgen.storage.audit import AuditStore

router = APIRouter(prefix="/v1", tags=["control"])


@router.post(
    "/halt",
    summary="Halt active experiment",
    description=(
        "Requires X-Operator-Name. Serialized by process mutating lock. "
        "Audit path_used is api_halt (distinct from api_hitl). "
        "target_scope is recorded for operator intent; FSM remains single-active-run (G2=A)."
    ),
)
def halt(
    orch: OrchestratorDep,
    lock: MutatingLockDep,
    operator: OperatorDep,
    _: GatewaySecretDep,
    target_scope: Optional[str] = Query(
        None,
        description="Operator-selected scope label (global | infra id). Serial FSM still halts the single active run.",
    ),
) -> dict[str, Any]:
    # --- START MODIFICATION ---
    # G2: accept cancel without waiting for long approve/run critical section.
    # request_cancellation is lock-free; mutating_lock only serializes FSM rollback.
    early = orch.request_cancellation(actor=operator)
    from chaosgen.api.routes.host_faults import halt_all

    host_halted = halt_all()  # lock-free like the cancel above: Bare Metal faults revert on their own threads
    with lock:
        # Keep path_used=api_halt; do not clobber long-run approve actor permanently —
        # halt_actor is recorded on the cancel/audit path inside halt_active_experiment.
        orch.set_audit_context(actor=operator, path_used="api_halt")
        outcome = orch.halt_active_experiment()
        scope = (target_scope or "global").strip() or "global"
        return {
            **early,
            **outcome,
            "path_used": "api_halt",
            "target_scope": scope,
            "host_halted": host_halted,
        }
    # --- END MODIFICATION ---


@router.post(
    "/orphan-sweep",
    summary="Sweep and clean orphaned chaos resources",
    description=(
        "Honest maintenance surface: ledger cleanup/adapters are not supported yet. "
        "Does not delete orphan records. Returns retained count."
    ),
)
def orphan_sweep(
    older_than_seconds: int = Query(3600, ge=0, description="Age threshold in seconds"),
    orch: OrchestratorDep = None,
    lock: MutatingLockDep = None,
    operator: OperatorDep = None,
    _: GatewaySecretDep = None,
) -> dict[str, Any]:
    # --- START MODIFICATION ---
    # G3: do not wipe ledger or pretend remote cleanup ran
    from chaosgen.storage.orphan_store import read_orphans

    with lock:
        orch.set_audit_context(actor=operator, path_used="api_hitl")
        entries = read_orphans()
        store = getattr(orch, "audit_store", None) or AuditStore()
        notes = (
            f"orphan-sweep unsupported; retained={len(entries)}; "
            f"older_than_seconds={older_than_seconds}"
        )
        store.emit(
            actor=operator,
            event_type="orphan_sweep",
            path_used="api_hitl",
            notes=notes,
        )
        return {
            "swept": False,
            "cleanup_supported": False,
            "message": (
                "Orphan resource cleanup is not supported yet; ledger retained. "
                "Use infrastructure-specific reconciliation."
            ),
            "older_than_seconds": older_than_seconds,
            "records_retained": len(entries),
            "removed_count": 0,
            "removed": [],
        }
    # --- END MODIFICATION ---
