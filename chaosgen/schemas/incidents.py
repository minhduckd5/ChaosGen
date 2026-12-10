"""
Incident gatekeeper schemas (P1 — Gatekeeper Real Filter).

Gatekeeper eligibility and final incident verdict share one serialized field for
backward-compatible reports, but only the compiler may emit REAL / CHRONIC.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Dict, Optional

from pydantic import BaseModel, Field, model_validator


class IncidentVerdict(str, Enum):
    """The gatekeeper's verdict on an anomaly. REAL and CHRONIC are eligible for chaos generation; whether a runnable
    experiment came of it is recorded on the compile result, not here."""
    NOISE = "noise"           # low freq + low severity -> discard
    TRANSIENT = "transient"   # monitor only, no auto chaos
    REAL = "real"             # frequent and severe enough to experiment on
    CHRONIC = "chronic"       # real, and it recurs: the frequency is well above the high threshold


LEGACY_ELIGIBLE = "eligible"   # the former pre-compile state, in records saved before 2026-12-10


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

    @model_validator(mode="before")
    @classmethod
    def _legacy_eligible(cls, data: Any) -> Any:
        """A record saved with the retired ELIGIBLE state reads as the verdict the gatekeeper gives now."""
        if isinstance(data, dict) and str(data.get("verdict", "")).lower() == LEGACY_ELIGIBLE:
            chronic = (data.get("metadata") or {}).get("provisional_chronic")
            data = {**data, "verdict": IncidentVerdict.CHRONIC if chronic else IncidentVerdict.REAL}
        return data

    @property
    def passes_downstream(self) -> bool:
        """Only REAL and CHRONIC anomalies proceed to declarative describe."""
        if (self.metadata or {}).get("chaos_blocked"):
            return False
        return self.verdict in (IncidentVerdict.REAL, IncidentVerdict.CHRONIC)
