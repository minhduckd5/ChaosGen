"""Scenario catalog routes: list catalog entries and stage into approval queue."""

from __future__ import annotations

import logging
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Path, Query
from pydantic import BaseModel, Field

from chaosgen.advisor.scenario_catalog import ScenarioCatalog
from chaosgen.api.deps import GatewaySecretDep, MutatingLockDep, OperatorDep, OrchestratorDep
from chaosgen.schemas.faults import FaultType, TargetSpec, TargetType
from chaosgen.schemas.scenarios import AdvisorReport

router = APIRouter(prefix="/v1", tags=["catalog"])
logger = logging.getLogger(__name__)

# These values are rendered into Kubernetes YAML, so only plain DNS-style names are accepted.
K8S_NAME = r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$"
MAX_DURATION_SECONDS = 120  # the orchestrator waits at most this long, then verifies and cleans up


class FaultParams(BaseModel):
    model_config = {"extra": "forbid"}
    latency: Optional[str] = Field(None, pattern=r"^[1-9][0-9]{0,4}ms$")
    jitter: Optional[str] = Field(None, pattern=r"^(0|[1-9][0-9]{0,4})ms$")
    loss_percentage: Optional[float] = Field(None, gt=0, le=100)
    cpu_percent: Optional[int] = Field(None, ge=1, le=100)
    memory_percent: Optional[int] = Field(None, ge=1, le=100)


class QueueTargetOverride(BaseModel):
    target: Optional[str] = Field(None, pattern=K8S_NAME)
    namespace: Optional[str] = Field(None, pattern=K8S_NAME)
    profile: Optional[str] = None
    name: Optional[str] = Field(None, pattern=K8S_NAME, max_length=40)
    description: Optional[str] = Field(None, max_length=300)
    duration: Optional[str] = Field(None, pattern=r"^[1-9][0-9]{0,2}[sm]$")
    params: Optional[FaultParams] = None


def _editable_params(exp) -> dict[str, Any]:
    """Only the parameters the Chaos Mesh templates use, with the value they would render."""
    if len(exp.faults) != 1:
        return {}
    fault = exp.faults[0]
    if fault.fault_type == FaultType.NETWORK_LATENCY:
        return {"latency": getattr(fault, "latency", None) or "100ms",
                "jitter": getattr(fault, "jitter", None) or "0ms"}
    if fault.fault_type == FaultType.PACKET_LOSS:
        return {"loss_percentage": getattr(fault, "loss_percentage", None) or 10}
    if fault.fault_type == FaultType.RESOURCE_EXHAUSTION:
        cpu, memory = getattr(fault, "cpu_percent", None), getattr(fault, "memory_percent", None)
        if cpu is None and memory is None:
            return {} if getattr(fault, "memory_bytes", None) else {"cpu_percent": 80}
        return {key: value for key, value in (("cpu_percent", cpu), ("memory_percent", memory)) if value is not None}
    return {}


def _form_defaults(entry) -> dict[str, Any] | None:
    if entry.unavailable_reason:
        return None
    try:
        exp = entry.build()
    except Exception as exc:
        logger.warning("Catalog entry %r cannot be built: %s", entry.name, exc)
        return None
    return {"name": exp.name, "description": exp.description or "",
            "duration": exp.faults[0].duration if len(exp.faults) == 1 else None,
            "params": _editable_params(exp)}


def _apply_override(exp, override: QueueTargetOverride, active_profile: str | None) -> None:
    if override.profile and override.profile != active_profile:
        raise HTTPException(422, "The selected profile is not the execution profile. Switch it before staging.")
    previous = (exp.target.name, exp.target.namespace or "default")
    if override.target:
        # A workload name is a label selector. Keeping a template's POD type would pin it as a pod name.
        exp.target = TargetSpec(type=TargetType.SERVICE, name=override.target,
                                namespace=override.namespace or previous[1])
    elif override.namespace:
        exp.target.namespace = override.namespace
    if (exp.target.name, exp.target.namespace or "default") != previous:
        exp.steady_state_check = None  # the template's success check describes the old target
    if override.name:
        exp.name = override.name
    if override.description is not None:
        exp.description = override.description

    changes = override.params.model_dump(exclude_none=True) if override.params else {}
    unknown = set(changes) - set(_editable_params(exp))
    if unknown:
        raise HTTPException(422, f"Not configurable for this scenario: {', '.join(sorted(unknown))}")
    if override.duration:
        seconds = int(override.duration[:-1]) * (60 if override.duration.endswith("m") else 1)
        if seconds > MAX_DURATION_SECONDS:
            raise HTTPException(422, f"Duration must be at most {MAX_DURATION_SECONDS}s.")
        changes["duration"] = override.duration
    if changes:
        if len(exp.faults) != 1:
            raise HTTPException(422, "Parameters of a multi-fault scenario cannot be edited here.")
        fault = exp.faults[0]
        exp.faults = [type(fault).model_validate({**fault.model_dump(), **changes})]


@router.get(
    "/catalog",
    summary="List all catalog scenarios",
    description="Returns builtin and promoted scenarios indexed by architecture and fault type.",
)
def list_catalog() -> dict[str, Any]:
    catalog = ScenarioCatalog()
    entries = catalog.iter_all()
    results = []
    for e in entries:
        results.append(
            {
                "name": e.name,
                "description": e.description,
                "architecture": e.architecture.value if hasattr(e.architecture, "value") else str(e.architecture),
                "fault_type": e.fault_type.value if hasattr(e.fault_type, "value") else str(e.fault_type),
                "tags": list(e.tags or []),
                "source": getattr(e, "source", "builtin"),
                "unavailable_reason": e.unavailable_reason,
                "acceptance_criteria": getattr(e, "acceptance_criteria", None),
                "defaults": _form_defaults(e),
            }
        )
    return {
        "count": len(results),
        "scenarios": results,
    }


@router.post(
    "/catalog/{name}/queue",
    summary="Queue a catalog scenario for approval (mutating)",
    description=(
        "Stages a catalog scenario into the HITL pending queue. "
        "Returns 409 Conflict if unapproved scenarios exist unless force=true is passed."
    ),
)
def queue_catalog_scenario(
    name: str = Path(..., description="Catalog scenario name"),
    force: bool = Query(False, description="Force replacement of unapproved pending scenarios"),
    override: Optional[QueueTargetOverride] = None,
    orch: OrchestratorDep = None,
    lock: MutatingLockDep = None,
    operator: OperatorDep = None,
    _: GatewaySecretDep = None,
) -> dict[str, Any]:
    catalog = ScenarioCatalog()
    def _matches(e, target_name: str) -> bool:
        if e.name == target_name or e.name.lower() == target_name.lower():
            return True
        try:
            built_name = getattr(e.build(), "name", "")
            if built_name == target_name or built_name.lower() == target_name.lower():
                return True
        except Exception:
            pass
        return False

    matches = [e for e in catalog.iter_all() if _matches(e, name)]
    if not matches:
        raise HTTPException(status_code=404, detail=f"Catalog scenario '{name}' not found")

    entry = matches[0]
    if entry.unavailable_reason:
        raise HTTPException(422, entry.unavailable_reason)

    with lock:
        # 409 Guard against silent overwrite of unapproved queue
        if orch.pending_experiments and not force:
            dropped = [getattr(e, "name", str(e)) for e in orch.pending_experiments]
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Queue contains {len(dropped)} unapproved scenario(s): {', '.join(dropped)}. "
                    "Pass ?force=true to replace."
                ),
            )

        dropped_count = len(orch.pending_experiments) if orch.pending_experiments else 0
        orch.set_audit_context(actor=operator, path_used="api_hitl")

        exp = entry.build()
        if override:
            from chaosgen.config.infra_id import resolve_infra_id_from_settings

            _apply_override(exp, override, resolve_infra_id_from_settings(orch._cg_settings))

        report = AdvisorReport(
            anomalies_found=0,
            generated_experiments=[exp],
        )
        orch.run_ai_experiment(report)

        return {
            "queued": True,
            "name": exp.name,
            "target": getattr(getattr(exp, "target", None), "name", None),
            "namespace": getattr(getattr(exp, "target", None), "namespace", None),
            "replaced_unapproved_count": dropped_count,
        }
