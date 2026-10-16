"""Evidence selection with deterministic checking, separate from causal inference.

The provider selects existing facts, never writes unchecked historical prose.
Fault choices are prospective experiments and cannot establish an incident cause.
"""

from pydantic import BaseModel, ConfigDict, Field

from chaosgen.schemas.faults import FaultType


class EvidenceAdvice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: str
    observation_ids: list[str] = Field(max_length=12)
    insufficient_data: bool
    proposed_fault: FaultType | None = None


SYSTEM_PROMPT = """You review numeric model evidence for a single-owner demo.
Only select observation_ids present in the supplied measured evidence. Never
invent a service, metric, number, interval, error, latency or incident cause.
Model scores are not log errors, severity is not calibrated impact, and feature
deviation is not model attribution. A sampled span is not continuous duration.
Return insufficient_data=true and proposed_fault=null when evidence does not
justify choosing an experiment. Lack of cause evidence must not become a cause
claim. Any proposed_fault is only a prospective test, not an observed incident.
Return the exact supplied service as target. Do not return narrative prose.
"""


def check_advice(summary, advice):
    """Check every permitted factual claim and render it from trusted input.

This schema avoids open-ended prose rather than pretending a keyword detector
can verify arbitrary natural language. It does not prove source truth.
"""
    unknown = sorted(set(advice.observation_ids) - summary.evidence.keys())
    violations = [f"unknown evidence ID: {key}" for key in unknown]
    if advice.target != summary.service_name:
        violations.append("target differs from input service")
    if len(advice.observation_ids) != len(set(advice.observation_ids)):
        violations.append("duplicate evidence IDs")
    if advice.insufficient_data and advice.proposed_fault is not None:
        violations.append("insufficient data must abstain from fault selection")
    if not advice.insufficient_data and not advice.observation_ids:
        violations.append("non-abstaining advice requires observations")
    return {
        "source_cluster_id": summary.source_cluster_id,
        "service": summary.service_name,
        "passed": not violations,
        "unsupported_claims": violations,
        "checked_observations": len(advice.observation_ids),
        "observations": {key: summary.evidence[key] for key in advice.observation_ids
                         if key in summary.evidence} if not violations else {},
        "insufficient_data": advice.insufficient_data,
        "conclusion": "Không đủ dữ liệu để kết luận nguyên nhân hoặc tác động sự cố.",
        "proposed_fault": advice.proposed_fault.value if advice.proposed_fault and not violations else None,
        "proposal_is_prospective": True,
        "source_truth_verified": False,
        "check_scope": "closed-schema evidence references and target; no free-form historical prose",
    }
