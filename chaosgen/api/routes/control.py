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
from chaosgen.storage.orphan_store import sweep_orphans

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
    with lock:
        # MODIFIED: Stage 2a — emergency HALT uses dedicated audit path
        orch.set_audit_context(actor=operator, path_used="api_halt")
        outcome = orch.halt_active_experiment()
        scope = (target_scope or "global").strip() or "global"
        return {
            **outcome,
            "path_used": "api_halt",
            "target_scope": scope,
        }


@router.post(
    "/orphan-sweep",
    summary="Sweep and clean orphaned chaos resources",
    description="Removes expired tracked orphan resource records and emits an audit event.",
)
def orphan_sweep(
    older_than_seconds: int = Query(3600, ge=0, description="Age threshold in seconds"),
    orch: OrchestratorDep = None,
    lock: MutatingLockDep = None,
    operator: OperatorDep = None,
    _: GatewaySecretDep = None,
) -> dict[str, Any]:
    with lock:
        orch.set_audit_context(actor=operator, path_used="api_hitl")
        removed = sweep_orphans(older_than_seconds=older_than_seconds)

        store = getattr(orch, "audit_store", None) or AuditStore()
        notes = f"Swept {len(removed)} orphan resource(s) older than {older_than_seconds}s"
        store.emit(
            actor=operator,
            event_type="orphan_sweep",
            path_used="api_hitl",
            notes=notes,
        )

        return {
            "swept": True,
            "removed_count": len(removed),
            "removed": removed,
        }
