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
    return _presented(report)


@router.get("/verdict/run/{run_id}", summary="The verdict of one run, for example one batch stage")
def verdict_for_run(run_id: str) -> dict[str, Any]:
    from chaosgen.advisor.report_store import run_verdict_path
    from chaosgen.evaluation import host_fault_verdict

    if host_fault_verdict.RUN_ID.fullmatch(run_id):  # a Bare Metal fault: rebuilt from its receipt, never stored twice
        from chaosgen.config.paths import CONFIG_DIR

        try:
            receipt = host_fault_verdict.load_receipt(CONFIG_DIR / "host_fault_receipts", run_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=f"No receipt saved for Bare Metal run {run_id}") from exc
        return _presented(host_fault_verdict.verdict_from_receipt(receipt))
    try:
        report = load_verdict_report(run_verdict_path(run_id))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=f"No verdict saved for run {run_id}") from exc
    return _presented(report)


def _presented(report) -> dict[str, Any]:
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
        reasons = report.metadata.get("inconclusive_reasons") or []
        presentation = {
            "status_label": "INCONCLUSIVE",
            "headline": "Run outcome could not be verified",
            # verdicts saved before reasons were recorded keep the old, general advice
            "improvement_notes": [f"{r[0].upper()}{r[1:]}." for r in reasons]
            + ["Address these and repeat the run before accepting the resilience claim."] if reasons else [
                "Review cleanup and recovery evidence, then repeat verification before accepting the resilience claim."
            ],
        }
    effect = report.metadata.get("effect") or {}
    if report.metadata.get("run_outcome") == "INCONCLUSIVE" and effect.get("status") in ("none", "not_measured"):
        seen = effect["status"] == "none"
        presentation = {
            "status_label": "NO EFFECT OBSERVED" if seen else "EFFECT NOT MEASURED",
            "headline": ("The fault had no visible effect, so the claim was not tested" if seen
                         else "The fault's effect could not be measured, so the claim is unproven"),
            "improvement_notes": [f"{effect.get('detail')}. Establish the effect before accepting the resilience claim."],
        }
    return {**report.model_dump(mode="json"), "presentation": presentation}
