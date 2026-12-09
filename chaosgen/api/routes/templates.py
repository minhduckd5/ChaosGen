"""Catalog templates: list, save from a checked Kubernetes batch, delete, restore the built-ins.

A template never runs and never queues: loading one fills the Run builder, where its targets are chosen and Check runs.
Bare Metal templates are saved through chaosgen/api/routes/host_faults.py, which knows the host profile.
"""
from __future__ import annotations

from typing import Annotated, Any, Optional

from fastapi import APIRouter, HTTPException, Path
from pydantic import BaseModel, Field

from chaosgen.api.deps import GatewaySecretDep, MutatingLockDep, OperatorDep
from chaosgen.schemas.discovery import ArchitectureType
from chaosgen.storage import fault_templates

router = APIRouter(prefix="/v1", tags=["templates"])

TAG = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,30}$")]


class TemplateFiling(BaseModel):
    """How a template is filed in the Catalog. None of it changes what it injects."""
    description: Optional[str] = Field(None, max_length=300)
    architecture: ArchitectureType = ArchitectureType.UNKNOWN
    tags: list[TAG] = Field(default_factory=list, max_length=12)
    hypothesis: Optional[str] = Field(None, max_length=300)


class KubernetesTemplateRequest(TemplateFiling):
    batch: dict[str, Any]


def _clean(text: Optional[str]) -> Optional[str]:
    return (text or "").strip() or None


@router.get("/templates", summary="Catalog templates: built-in, saved and promoted (read-only)")
def list_templates() -> dict[str, Any]:
    templates = fault_templates.load_all()
    return {"count": len(templates), "templates": templates}


@router.post("/templates", summary="Save a Kubernetes batch as a template: its targets are left out (never queues)")
def save_kubernetes_template(body: KubernetesTemplateRequest, lock: MutatingLockDep = None, operator: OperatorDep = None,
                             _: GatewaySecretDep = None) -> dict[str, Any]:
    name = str(body.batch.get("name") or "").strip()
    if not name or len(name) > 60:
        raise HTTPException(422, "The template needs a name of at most 60 characters.")
    gap = body.batch.get("gap_seconds", 30)
    if not isinstance(gap, int) or not 0 <= gap <= 300:
        raise HTTPException(422, "The gap between stages must be 0-300 s.")
    from chaosgen.api.routes.catalog_runs import refuse_other_kind

    with lock:
        refuse_other_kind(name, "template")
        try:
            stages = fault_templates.from_kubernetes_batch(body.batch)
            record = fault_templates.save(name, stages, environment="kubernetes", saved_by=operator, gap_seconds=gap,
                                          description=_clean(body.description or body.batch.get("description")),
                                          hypothesis=_clean(body.hypothesis), architecture=body.architecture.value,
                                          tags=body.tags)
        except fault_templates.TemplateError as exc:
            raise HTTPException(422, str(exc)) from exc
    return {"saved": True, "name": record["name"]}


@router.delete("/templates/{name}", summary="Delete a template (built-in ones can be restored)")
def delete_template(name: str = Path(..., max_length=120), lock: MutatingLockDep = None, operator: OperatorDep = None,
                    _: GatewaySecretDep = None) -> dict[str, Any]:
    with lock:
        if not fault_templates.delete(name):
            raise HTTPException(404, f"No template named {name!r}")
    return {"deleted": True, "name": name}


@router.post("/templates/restore-builtins", summary="Add back the built-in templates that were deleted")
def restore_builtin_templates(lock: MutatingLockDep = None, operator: OperatorDep = None,
                              _: GatewaySecretDep = None) -> dict[str, Any]:
    with lock:
        restored = fault_templates.restore_builtins()
    return {"restored": restored}
