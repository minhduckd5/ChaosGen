"""Last expectation verdict report."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from chaosgen.advisor.report_store import _RUN_ID, load_verdict_report

router = APIRouter(prefix="/v1", tags=["verdict"])


@router.get("/verdict/last")
async def verdict_last() -> dict[str, Any]:
    try:
        report = load_verdict_report()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    run_id = str(report.metadata.get("run_id") or "")
    if _RUN_ID.fullmatch(run_id):  # rated like /verdict/run, so both views agree on one run
        await _rate_kubernetes_run(report, run_id)
    return _presented(report)


@router.get("/verdict/run/{run_id}", summary="The verdict of one run, for example one batch stage")
async def verdict_for_run(run_id: str) -> dict[str, Any]:
    from chaosgen.advisor.report_store import run_verdict_path
    from chaosgen.evaluation import host_fault_verdict

    if host_fault_verdict.RUN_ID.fullmatch(run_id):  # a Bare Metal fault: rebuilt from its receipt, never stored twice
        from chaosgen.config.paths import CONFIG_DIR

        folder = CONFIG_DIR / "host_fault_receipts"
        scenario = _scenario_row(run_id)
        if scenario is not None:  # a multi-step scenario: one verdict over its steps' receipts
            if scenario.get("state") != "done":
                raise HTTPException(status_code=409, detail=f"Scenario {run_id} is {scenario.get('state')}; its verdict comes when it ends")
            receipts = host_fault_verdict.scenario_receipts(scenario, folder)
            report = host_fault_verdict.scenario_verdict(scenario, receipts)
            span = host_fault_verdict.scenario_window(scenario, receipts)
            # a partly measured scenario keeps its run-window evidence: the steps that answered still had an effect
            if span is not None and _has_effect_evidence(report):
                effect = await _run_effect(span, folder)
                if effect is not None:
                    host_fault_verdict.with_effect(report, _with_faults(effect, list(receipts.values())))
            return _presented(report)
        try:
            receipt = host_fault_verdict.load_receipt(folder, run_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=f"No receipt saved for Bare Metal run {run_id}") from exc
        report = host_fault_verdict.verdict_from_receipt(receipt)
        if _has_effect_evidence(report):
            effect = await _run_effect(receipt, folder)
            if effect is not None:
                host_fault_verdict.with_effect(report, _with_faults(effect, [receipt]))
        return _presented(report)
    try:
        report = load_verdict_report(run_verdict_path(run_id))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=f"No verdict saved for run {run_id}") from exc
    await _rate_kubernetes_run(report, run_id)
    return _presented(report)


def _has_effect_evidence(report: Any) -> bool:
    """The run window is worth reading whenever a fault reached users: a tested run, a partly measured one, a failed
    one, or one whose client stopped under the fault (its "users were affected" claim then cites the window)."""
    meta = report.metadata
    return bool(meta.get("resilience") != "untested" or meta.get("measured_steps") or meta.get("run_outcome") == "FAIL"
                or meta.get("client_stopped"))


def single_run(report, run_id: str) -> dict[str, Any]:
    """One Chaos Mesh run as a one-step batch verdict, so it is rated by the batch rule and caches its window alike."""
    import hashlib

    meta = report.metadata
    return {"content_id": hashlib.sha256(run_id.encode()).hexdigest(), "outcome": meta.get("run_outcome"),
            "stages": [{"steps": [{"run_id": run_id, "name": report.experiment_name, "target": None,
                                   "outcome": meta.get("run_outcome") or "INCONCLUSIVE",
                                   "recovery": meta.get("recovery_status")}]}]}


def _batch_of(run_id: str) -> dict[str, Any] | None:
    """The saved batch run verdict that holds this Chaos Mesh run as a step, newest first; None for a run on its own."""
    from chaosgen.advisor.report_store import batch_run_verdicts

    found = [v for v in batch_run_verdicts()
             if any(s.get("run_id") == run_id for stage in v.get("stages") or [] for s in stage.get("steps") or [])]
    return max(found, key=lambda v: str(v.get("finished_at") or "")) if found else None


async def _rate_kubernetes_run(report, run_id: str) -> None:
    """A Chaos Mesh run on the Boutique lab gets the same resilience class as a Bare Metal run, from its own
    recovery check and Analyze over its window (run_window, not effect: effect is what the injection did)."""
    from chaosgen.api.routes.batch import _run_effect
    from chaosgen.evaluation import batch_verdict as bv

    meta = report.metadata
    if meta.get("run_id") != run_id or "resilience" in meta:
        return
    # A step of a batch is rated as its batch, from the batch's cached window. Rated alone it knew neither the
    # batch's faults nor its restarts: modulith OOM run d8298eb0207c read untested in its batch, resilient (shown "unaffected") here.
    one = _batch_of(run_id) or single_run(report, run_id)
    # the window is evidence even when the steps decide the class (a failed recovery): read it unless nothing ran
    effect = await _run_effect(one) if bv.resilience(one, None)["class"] != "untested" else None
    if effect is not None and effect.get("status") == "not_applicable":
        return  # another Kubernetes system: keep the page's "not rated" instead of a class it cannot back
    rating = bv.resilience(one, effect)
    if rating["class"] == "not_judged":
        meta["resilience_pending"] = rating["reason"]
    else:
        meta["resilience"], meta["resilience_reason"] = rating["class"], rating["reason"]
    if effect is not None and effect.get("window"):
        meta["run_window"] = effect


def _presented(report) -> dict[str, Any]:
    # MODIFIED: expose the legacy GUI's stakeholder summary from the same report.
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
    # a stopped client, or a step that was measured, is already an effect: "no visible effect" would contradict it
    if (report.metadata.get("run_outcome") == "INCONCLUSIVE" and effect.get("status") in ("none", "not_measured")
            and not report.metadata.get("client_stopped") and not report.metadata.get("measured_steps")):
        seen = effect["status"] == "none"
        presentation = {
            "status_label": "NO EFFECT OBSERVED" if seen else "EFFECT NOT MEASURED",
            "headline": ("The fault had no visible effect, so the claim was not tested" if seen
                         else "The fault's effect could not be measured, so the claim is unproven"),
            "improvement_notes": [f"{effect.get('detail')}. Establish the effect before accepting the resilience claim."],
        }
    return {**report.model_dump(mode="json"), "presentation": presentation}


def _with_faults(effect: dict[str, Any], receipts: list[dict[str, Any]]) -> dict[str, Any]:
    """The receipts' fault windows beside the run-window evidence, for the timeline; added on read, never cached."""
    from chaosgen.evaluation import host_fault_verdict

    faults = host_fault_verdict.fault_spans(receipts)
    return {**effect, "faults": faults} if faults else effect


def _scenario_row(run_id: str) -> dict[str, Any] | None:
    from chaosgen.storage import host_fault_queue

    return next((row for row in host_fault_queue.load()
                 if row.get("kind") == "scenario" and row["plan"]["run_id"] == run_id), None)


def _profile_of(run_id: str) -> str | None:
    from chaosgen.storage import host_fault_queue

    return next((row["profile_id"] for row in host_fault_queue.load() if row["plan"]["run_id"] == run_id), None)


async def _run_effect(receipt: dict[str, Any], directory) -> dict[str, Any] | None:
    """Analyze over the run's own window, once: cached beside the receipt. Pending until the window has settled."""
    import json
    import time

    from chaosgen.api.routes import telemetry
    from chaosgen.evaluation import host_fault_verdict as hv
    from chaosgen.evaluation import run_baseline

    window = hv.effect_window(receipt)
    if window is None:
        return None
    cached = hv.effect_path(directory, receipt["run_id"])
    async with telemetry.effect_lock(str(cached)):
        if cached.exists():
            return json.loads(cached.read_text(encoding="utf-8"))
        ready = window["observation_start"] + window["observation_minutes"] * 60 + telemetry.LIVE_SETTLE_SECONDS
        if time.time() < ready:
            return {"status": "pending", "detail": f"Analyze runs on this run's window from {time.strftime('%H:%M UTC', time.gmtime(ready))}.",
                    "window": window}
        profile_id = _profile_of(receipt["run_id"])
        if profile_id is None:
            return {"status": "not_measured", "detail": "The run's profile is no longer in the queue history.", "window": window}
        hours = telemetry.LIVE_BASELINE_HOURS

        async def analyze(minutes: int, start: int, baseline_end: int) -> dict[str, Any]:
            return (await telemetry._analyze_system_live(profile_id, minutes, hours, start, False, baseline_end))["report"]
        baseline = await run_baseline.choose(analyze, window["baseline_end"], hours)
        window = {**window, "baseline_end": baseline["end"]}
        try:
            report = await analyze(window["observation_minutes"], window["observation_start"], window["baseline_end"])
        except HTTPException as exc:  # busy, tunnel or retention: shown, retried on the next request, never fails the verdict
            return {"status": "not_measured", "detail": f"Analyze over the run window failed: {exc.detail}", "window": window}
        effect = {**hv.summarize_effect(report, window, receipt["plan"]["unit"]), "baseline": baseline}
        cached.write_text(json.dumps(effect, indent=2), encoding="utf-8")
        return effect
