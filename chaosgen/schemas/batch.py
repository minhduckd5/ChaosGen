"""A batch: ordered stages, each one fault (chain) or two faults on different services (parallel)."""

from __future__ import annotations

import hashlib
import json
from typing import List, Optional

from pydantic import BaseModel, Field

from chaosgen.schemas.faults import ChaosExperiment, scenario_content_id

K8S_NAME = r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$"
# Hard ceilings, the most any setting allows; Check enforces the configured limits (settings.batch).
MAX_STAGES = 50
MAX_PARALLEL = 20


class FaultParams(BaseModel):
    """The fault parameters a Chaos Mesh template renders, with the formats it accepts."""
    model_config = {"extra": "forbid"}
    latency: Optional[str] = Field(None, pattern=r"^[1-9][0-9]{0,4}ms$")
    jitter: Optional[str] = Field(None, pattern=r"^(0|[1-9][0-9]{0,4})ms$")
    loss_percentage: Optional[float] = Field(None, gt=0, le=100)
    corrupt_percentage: Optional[float] = Field(None, gt=0, le=100)
    duplicate_percentage: Optional[float] = Field(None, gt=0, le=100)
    rate: Optional[str] = Field(None, pattern=r"^[1-9][0-9]{0,5}(kbps|mbps|gbps)$")
    cpu_percent: Optional[int] = Field(None, ge=1, le=100)
    memory_bytes: Optional[str] = Field(None, pattern=r"^[1-9][0-9]{0,5}(Ki|Mi|Gi)$")


class BatchStage(BaseModel):
    model_config = {"extra": "forbid"}
    steps: List[ChaosExperiment] = Field(..., min_length=1, max_length=MAX_PARALLEL,
                                         description="One step runs as a chain stage; more run in parallel")


class ChaosBatch(BaseModel):
    model_config = {"extra": "forbid"}
    name: str = Field(..., pattern=K8S_NAME, max_length=40)
    description: Optional[str] = Field(None, max_length=300)
    gap_seconds: int = Field(30, ge=0, le=300, description="Wait between stages so the system can recover")
    stages: List[BatchStage] = Field(..., min_length=1, max_length=MAX_STAGES)


def batch_content_id(batch: ChaosBatch) -> str:
    """Binds a check result to the exact stages, order and fault parameters."""
    content = {"name": batch.name, "description": batch.description, "gap_seconds": batch.gap_seconds,
               "stages": [[scenario_content_id(step) for step in stage.steps] for stage in batch.stages]}
    return hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
