"""FSM + module status."""

from __future__ import annotations

import time
from typing import Any, Optional

from fastapi import APIRouter

from chaosgen.api.deps import OrchestratorDep

router = APIRouter(prefix="/v1", tags=["status"])

# States where Dashboard must show what is being attacked (Claude Stage 2c addendum)
_ACTIVE_RUN_STATES = frozenset(
    {"injecting", "verifying", "rollback", "steady_state_check"}
)


def _active_run_payload(orch) -> Optional[dict[str, Any]]:
    if orch.state not in _ACTIVE_RUN_STATES:
        return None
    exp = getattr(orch, "current_experiment", None)
    infra_id = None
    try:
        from chaosgen.config.infra_id import resolve_infra_id_from_settings

        # --- START MODIFICATION ---
        # MS-Q0/Q2: prefer pin on current experiment over live Active.
        pinned = getattr(exp, "pinned_infra_id", None) if exp is not None else None
        infra_id = pinned or resolve_infra_id_from_settings(
            getattr(orch, "_cg_settings", None)
        )
        # --- END MODIFICATION ---
    except Exception:
        infra_id = None
    if exp is None:
        return {
            "run_id": getattr(orch, "_run_id", None),
            "name": None,
            "target": None,
            "namespace": None,
            "fault_types": [],
            "elapsed_seconds": None,
            "infra_id": infra_id,
        }
    target = getattr(exp, "target", None)
    faults = []
    for fault in getattr(exp, "faults", None) or []:
        ft = getattr(fault, "fault_type", None)
        faults.append(ft.value if hasattr(ft, "value") else str(ft))
    started = getattr(orch, "_active_run_started_at", None)
    elapsed = None
    if isinstance(started, (int, float)):
        elapsed = max(0, int(time.time() - started))
    return {
        "run_id": getattr(orch, "_run_id", None),
        "name": getattr(exp, "name", None),
        "target": getattr(target, "name", None) if target else None,
        "namespace": getattr(target, "namespace", None) if target else None,
        "fault_types": faults,
        "elapsed_seconds": elapsed,
        "infra_id": infra_id,
    }


@router.get("/status")
def get_status(orch: OrchestratorDep) -> dict:
    # MODIFIED: Stage 2c — expose active_run metadata for Dashboard HALT decisions
    pending = orch.get_pending_experiments()
    return {
        "state": orch.state,
        "modules": orch.get_all_status(),
        "pending_count": sum(
            getattr(exp, "name", None) not in getattr(orch, "_consumed_approvals", ()) for exp in pending
        ),
        "active_experiment": getattr(orch.current_experiment, "name", None)
        if orch.current_experiment
        else None,
        "current_phase": orch.state,
        "active_run": _active_run_payload(orch),
        # true for a whole batch, gaps included, when the state alone reads pending_approval or idle
        "run_in_progress": bool(getattr(orch, "_run_in_progress", False)),
        # the queue_id of the batch copy being run, or None; its waiting stages stay in the queue
        "running_batch": getattr(orch, "_running_batch", None),
        # MODIFIED: expose independent evidence states to avoid a misleading PASS.
        "last_outcome": getattr(orch, "last_outcome", None),
        "last_hypothesis_outcome": getattr(orch, "last_hypothesis_outcome", None),
        "last_rollback_status": getattr(orch, "last_rollback_status", None),
        "last_recovery_status": getattr(orch, "last_recovery_status", None),
    }
