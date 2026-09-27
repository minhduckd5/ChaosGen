"""Last expectation verdict report."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from chaosgen.advisor.report_store import load_verdict_report

router = APIRouter(prefix="/v1", tags=["verdict"])


@router.get("/verdict/last")
def verdict_last() -> dict[str, Any]:
    try:
        report = load_verdict_report()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    # MODIFIED: expose the legacy GUI's stakeholder summary from the same report.
    # An inconclusive run must not inherit the PARTIAL label's residual-risk claim.
    presentation = {
        "status_label": report.stakeholder_status_label(),
        "headline": report.stakeholder_headline(),
        "improvement_notes": report.improvement_notes(),
    }
    if report.verdict.value == "pass" and not report.checks:
        presentation = {
            "status_label": "UNVERIFIED",
            "headline": "No verification checks were recorded",
            "improvement_notes": [
                "Define measurable expectations and repeat the experiment before accepting the resilience claim."
            ],
        }
    if report.metadata.get("run_outcome") == "INCONCLUSIVE":
        presentation = {
            "status_label": "INCONCLUSIVE",
            "headline": "Run outcome could not be verified",
            "improvement_notes": [
                "Review cleanup and recovery evidence, then repeat verification before accepting the resilience claim."
            ],
        }
    return {**report.model_dump(mode="json"), "presentation": presentation}
