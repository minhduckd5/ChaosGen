"""Inventory of registered chaos modules (legacy Modules GUI parity)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from chaosgen.api.deps import OrchestratorDep

router = APIRouter(prefix="/v1", tags=["modules"])


@router.get(
    "/modules",
    summary="List registered chaos modules and actions",
    description="Inventory of injectors — use Experiments to run, Evaluation to review outcomes.",
)
def list_modules(orch: OrchestratorDep = None) -> dict[str, Any]:
    names = orch.list_modules()
    modules = []
    for name in names:
        actions = orch.get_module_actions(name)
        status = orch.get_module_status(name)
        modules.append(
            {
                "name": name,
                "actions": actions,
                "status": status if isinstance(status, dict) else {"raw": status},
            }
        )
    return {"count": len(modules), "modules": modules}
