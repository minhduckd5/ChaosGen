"""
Incident gatekeeper schemas (P1 — Gatekeeper Real Filter).

Gatekeeper eligibility and final incident verdict share one serialized field for
backward-compatible reports, but only the compiler may emit REAL / CHRONIC.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Dict, Optional

from pydantic import BaseModel, Field


class IncidentVerdict(str, Enum):
    NOISE = "noise"           # low freq + low severity -> discard
    TRANSIENT = "transient"   # monitor only, no auto chaos
    ELIGIBLE = "eligible"     # may enter describe/compile; not a final verdict
    REAL = "real"             # finalized only after a runnable scenario exists
    CHRONIC = "chronic"       # finalized after compile with recurrence evidence


class IncidentCandidate(BaseModel):
    """A gatekeeper-evaluated anomaly cluster with a routing verdict."""

    cluster_id: int
    frequency: float = Field(ge=0.0, description="Events per hour in lookback window")
    severity: float = Field(ge=0.0, le=1.0, description="Normalized severity 0-1")
    log_correlated: bool = Field(
        False,
        description="True only when metric error signal AND severe log signal co-occur",
    )
    service_target: Optional[str] = Field(
        None, description="Primary affected service for downstream targeting"
    )
    metadata: Dict[str, Any] = Field(
        default_factory=dict,
        description="Auxiliary context (log signal payload, window range, etc.)",
    )
    verdict: IncidentVerdict
    rationale: str = Field(description="Human-readable explanation for the verdict")

    @property
    def passes_downstream(self) -> bool:
        """Only compiler-eligible candidates proceed to declarative describe."""
        if (self.metadata or {}).get("chaos_blocked"):
            return False
        return self.verdict in (
            IncidentVerdict.ELIGIBLE,
            IncidentVerdict.REAL,
            IncidentVerdict.CHRONIC,
        )
