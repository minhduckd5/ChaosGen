"""Batch check: validate a staged batch and show its plan. Never injects or queues."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body

from chaosgen.api.deps import GatewaySecretDep, OperatorDep, OrchestratorDep
from chaosgen.evaluation.batch_check import check_batch

router = APIRouter(prefix="/v1", tags=["batch"])


@router.post(
    "/batch/check",
    summary="Check a batch and show what it would inject (read-only)",
    description=(
        "Runs every step through the same gate as Arm, on a copy, plus the batch rules. Returns all "
        "problems at once, the planned order and timing, and a content_id that is set only when the "
        "batch is valid. Read-only cluster probes; nothing is injected, queued or saved."
    ),
)
def check(
    payload: Any = Body(...),
    orch: OrchestratorDep = None,
    operator: OperatorDep = None,
    _: GatewaySecretDep = None,
) -> dict[str, Any]:
    return check_batch(payload, gate=orch._direct_run_block_reason,
                       blast=orch.blast_radius_controller.validate_experiment)
