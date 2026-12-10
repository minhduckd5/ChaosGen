"""Experiment execution and history routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from chaosgen.api.deps import GatewaySecretDep, MutatingLockDep, OperatorDep, OrchestratorDep
from chaosgen.schemas.scenarios import ChaosExperiment
from chaosgen.storage.run_resolver import resolve_run_history

router = APIRouter(prefix="/v1", tags=["experiments"])
_ACTIVE_STATES = frozenset({"steady_state_check", "injecting", "verifying", "rollback"})


@router.get(
    "/experiments/history",
    summary="List experiment run history with terminal outcomes",
    description=(
        "Returns aggregated run history resolved from audit records and history store, "
        "eliminating orphaned [STARTED] statuses."
    ),
)
def get_experiment_history(
    orch: OrchestratorDep = None,
) -> dict[str, Any]:
    audit_store = getattr(orch, "audit_store", None)
    history_store = getattr(orch, "history_store", None)
    runs = resolve_run_history(audit_store=audit_store, history_store=history_store)
    active = getattr(orch, "_run_id", None) if getattr(orch, "state", "idle") in _ACTIVE_STATES else None
    for run in runs:
        if active and run.get("run_id") == active and run.get("outcome") in (None, "NOT_JUDGED", "UNKNOWN"):
            # the audit shows the injection ended, but verification is still deciding the outcome
            run["status"], run["outcome"] = "RUNNING", None
    runs = _rate_kubernetes_runs(_judge_host_runs(runs))
    return {
        "count": len(runs),
        "runs": runs,
    }


_NOT_READ = " Open the run's verdict to read its run window."


def _felt(report: Any, cached: Any) -> dict[str, Any]:
    """A Bare Metal run's resilience class from its receipts and the run-window evidence already cached; never runs
    Analyze. Until the window is read only untested or a failed recovery are final: the window can still lower a class."""
    import json

    from chaosgen.evaluation import batch_verdict as bv
    from chaosgen.evaluation import host_fault_verdict as hv

    if cached.exists():
        hv.with_effect(report, json.loads(cached.read_text(encoding="utf-8")))
    elif report.metadata.get("resilience") not in ("untested", "collapsed"):
        return {"class": "not_judged", "reason": bv.RESILIENCE_TEXT["not_judged"] + _NOT_READ}
    return {"class": report.metadata.get("resilience") or "not_judged", "reason": report.metadata.get("resilience_reason")}


def _rate_kubernetes_runs(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The users axis for Kubernetes runs with a saved verdict, from the cached run-window evidence only; a run on a
    system the window cannot be read for stays unrated, as on its verdict page."""
    import json

    from chaosgen.advisor.report_store import load_verdict_report, run_verdict_path
    from chaosgen.api.routes import telemetry
    from chaosgen.api.routes.batch import _effect_cache
    from chaosgen.api.routes.verdict import single_run
    from chaosgen.evaluation import batch_verdict as bv

    audited = None
    for run in runs:
        run_id = str(run.get("run_id") or "")
        if "resilience" in run or run.get("status") == "RUNNING":
            continue
        try:
            report = load_verdict_report(run_verdict_path(run_id))
        except (FileNotFoundError, ValueError):
            continue
        meta = report.metadata
        if meta.get("run_id") != run_id:
            continue
        if "resilience" in meta:
            run["resilience"] = {"class": meta["resilience"], "reason": meta.get("resilience_reason")}
            continue
        one = single_run(report, run_id)
        rating = bv.resilience(one, None)
        if rating["class"] == "not_judged":
            audited = telemetry._audited_experiments() if audited is None else audited
            where = _effect_cache(one, audited)
            if not isinstance(where, tuple):
                if where.get("status") == "not_applicable":
                    continue
            elif where[2].exists():
                rating = bv.resilience(one, json.loads(where[2].read_text(encoding="utf-8")))
            else:
                rating = {**rating, "reason": rating["reason"] + _NOT_READ}
        run["resilience"] = {"class": rating["class"], "reason": rating["reason"]}
    return runs


def _judge_host_runs(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Bare Metal faults record no verdict event: take the outcome from the receipt's verdict, and drop queue rows
    that were removed before they were ever armed (they never ran)."""
    from chaosgen.config.paths import CONFIG_DIR
    from chaosgen.evaluation import host_fault_verdict as hv
    from chaosgen.storage import host_fault_queue

    from chaosgen.evaluation.host_scenario import step_ids

    folder = CONFIG_DIR / "host_fault_receipts"
    queued = {row["plan"]["run_id"]: row for row in host_fault_queue.load()}
    # a scenario's steps are judged under the scenario, so they are not counted again on their own
    in_scenarios = {sid for row in queued.values() if row.get("kind") == "scenario" for sid in step_ids(row["plan"])}
    kept = []
    for run in runs:
        run_id = str(run.get("run_id") or "")
        if not (str(run.get("infra_id") or "").startswith("connect-host:") and hv.RUN_ID.fullmatch(run_id)):
            kept.append(run)
            continue
        if run_id in in_scenarios:
            continue
        row = queued.get(run_id)
        if row is not None and row.get("kind") == "scenario":
            if row.get("state") == "done":
                receipts = hv.scenario_receipts(row, folder)
                run["status"], run["outcome"] = hv.scenario_history_outcome(row, receipts)
                run["resilience"] = _felt(hv.scenario_verdict(row, receipts), hv.effect_path(folder, run_id))
                _scenario_timing(run, row)
            kept.append(run)
            continue
        try:
            receipt = hv.load_receipt(folder, run_id)
        except (FileNotFoundError, ValueError):
            if run_id in queued:  # still queued or running: its receipt comes when it ends
                kept.append(run)
            continue  # otherwise it was removed from the queue without being armed
        run["status"], run["outcome"] = hv.history_outcome(receipt)
        if receipt.get("outcome") != "failure":
            run["resilience"] = _felt(hv.verdict_from_receipt(receipt), hv.effect_path(folder, run_id))
        kept.append(run)
    return kept


def _scenario_timing(run: dict[str, Any], row: dict[str, Any]) -> None:
    """A scenario's own audit has only its queue and arm events, so its run time comes from the queue row:
    armed to finished, like a single fault's inject_started to inject_finished."""
    from datetime import datetime, timezone

    armed, finished = row.get("armed_at"), row.get("finished_at")
    if not isinstance(armed, (int, float)) or not isinstance(finished, (int, float)) or finished < armed:
        return
    iso = lambda epoch: datetime.fromtimestamp(epoch, timezone.utc).isoformat()  # noqa: E731
    run["started_at"], run["finished_at"] = iso(armed), iso(finished)
    run["duration_seconds"] = float(finished - armed)


@router.post(
    "/experiments/run",
    summary="Execute experiment via direct operator hatch (mutating)",
    description=(
        "Executes a single experiment without the queue. Applies the approval role, readiness, "
        "success-check and selector gates (422 if blocked), pre-validates blast radius policies, "
        "enforces idle state (409 if active), and emits an audit event marking operator_direct path."
    ),
)
def run_direct_experiment(
    experiment: ChaosExperiment,
    orch: OrchestratorDep = None,
    lock: MutatingLockDep = None,
    operator: OperatorDep = None,
    _: GatewaySecretDep = None,
) -> dict[str, Any]:
    # 409 guard: only allow run from idle
    if orch.state != "idle":
        raise HTTPException(
            status_code=409,
            detail=(f"Cannot run experiment: orchestrator is not idle (current state: '{orch.state}')"
                    + (". Arm or clear the pending queue and approvals first." if orch.state == "pending_approval" else "")),
        )

    # Pre-validate blast radius (422 if violation)
    controller = getattr(orch, "blast_radius_controller", None)
    if controller is not None:
        try:
            controller.validate_experiment(experiment)
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail=f"Blast radius validation failed: {exc}",
            )

    # --- START MODIFICATION ---
    # G2: claim under lock; execute outside so HALT/secrets are not blocked
    with lock:
        if orch.state != "idle":
            raise HTTPException(
                status_code=409,
                detail=f"Cannot run experiment: orchestrator is not idle (current state: '{orch.state}')",
            )
        orch.set_audit_context(actor=operator, path_used="operator_direct")
        if not orch.claim_api_run():
            raise HTTPException(
                status_code=409,
                detail="Cannot run experiment: another execution is already in progress",
            )
    try:
        result = orch.run_experiment(experiment)
        if result.get("outcome") == "BLOCKED":
            raise HTTPException(status_code=422, detail=f"Direct run blocked: {result.get('reason')}")
        return {
            "status": "started",
            "run_id": getattr(orch, "_run_id", None),
            "result": result,
        }
    finally:
        with lock:
            orch.release_api_run()
    # --- END MODIFICATION ---
