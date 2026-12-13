"""Batch check (read-only) and Send to queue (approves the checked batch). Neither injects."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Annotated, Any, Optional

from fastapi import APIRouter, Body, HTTPException, Path, Query
from pydantic import BaseModel, Field

from chaosgen.api.deps import GatewaySecretDep, MutatingLockDep, OperatorDep, OrchestratorDep
from chaosgen.evaluation.batch_check import check_batch
from chaosgen.schemas.discovery import ArchitectureType
from chaosgen.storage import batch_templates

router = APIRouter(prefix="/v1", tags=["batch"])


@router.post(
    "/batch/check",
    summary="Check a batch and show what it would inject (read-only)",
    description=(
        "Runs every step through the same gate as Arm, on a copy, plus the batch rules. Returns all "
        "problems at once, the planned order and timing, and a content_id that is set only when the "
        "batch is valid. Read-only cluster probes; nothing is injected, queued or saved."
    ),
)
def check(
    payload: Any = Body(...),
    orch: OrchestratorDep = None,
    operator: OperatorDep = None,
    _: GatewaySecretDep = None,
) -> dict[str, Any]:
    with _on_target(orch, payload):
        return check_batch(payload, gate=orch._direct_run_block_reason,
                           blast=orch.blast_radius_controller.validate_experiment, limits=_limits(orch),
                           containers=_containers(orch), translate=orch.translator.translate,
                           call_rate=_call_rate(orch))


def _batch_pin(payload: Any) -> Optional[str]:
    """The system every step of the batch is pinned to (the builder's execution profile), or None."""
    if not isinstance(payload, dict):
        return None
    pins = {step.get("pinned_infra_id") for stage in payload.get("stages") or [] if isinstance(stage, dict)
            for step in stage.get("steps") or [] if isinstance(step, dict)}
    if len(pins) > 1:
        raise HTTPException(422, "Every step of a batch must be pinned to the same system.")
    return next(iter(pins), None)


@contextmanager
def _on_target(orch, payload: Any):
    """Check and queue on the system the batch is pinned to; it can differ from the active profile.

    The pin is part of the checked content, so Arm runs the steps exactly there. Busy while another run or Check
    is bound to a target.
    """
    from chaosgen.config.run_target import RunTargetError

    try:
        with orch.run_target(_batch_pin(payload), wait_s=0):
            yield
    except RunTargetError as exc:
        raise HTTPException(409, str(exc)) from exc


def _call_rate(orch):
    """Read-only: how often callers reach a target, so Check can warn when a latency fault is too short to see."""
    from chaosgen.evaluation.observed_effect import caller_call_rate
    from chaosgen.ingestion.profile_session import execution_prometheus

    try:
        url, session = execution_prometheus(getattr(orch, "_cg_settings", None))
    except Exception:
        return None
    return (lambda name: caller_call_rate(url, name, session=session)) if url else None


def _limits(orch):
    return getattr(getattr(orch, "_cg_settings", None), "batch", None)


def _containers(orch):
    from chaosgen.api.routes.connect import active_profile_containers

    settings = getattr(orch, "_cg_settings", None)
    return active_profile_containers(settings) if settings is not None else None


def _checked_again(body: "BatchQueueRequest", orch, gated: list | None = None) -> dict[str, Any]:
    """The server never trusts a client's Check: run it again and require the id the operator saw."""
    report = check_batch(body.batch, gate=orch._direct_run_block_reason,
                         blast=orch.blast_radius_controller.validate_experiment, gated=gated, limits=_limits(orch),
                         containers=_containers(orch), translate=orch.translator.translate)
    if not report["valid"]:
        raise HTTPException(422, {"message": "The batch no longer passes Check.", "report": report})
    if report["content_id"] != body.expected_content_id:
        raise HTTPException(409, "The batch changed since it was checked. Check it again first.")
    return report


class BatchQueueRequest(BaseModel):
    model_config = {"extra": "forbid"}
    batch: dict[str, Any]
    expected_content_id: str = Field(..., min_length=64, max_length=64, pattern="^[a-f0-9]+$")
    # the Catalog entry the Run builder was filled from; it lists this run in its history. Never changes what runs.
    source_template: Optional[str] = Field(None, min_length=1, max_length=60)
    # the generated proposal the operator edited in the Run builder; the run keeps answering that proposal's incident
    source_proposal: Optional[str] = Field(None, pattern=r"^[0-9a-f]{16}$")


def _pins(batch: dict[str, Any]) -> set[Optional[str]]:
    return {step.get("pinned_infra_id") or batch.get("pinned_infra_id")
            for stage in batch.get("stages") or [] for step in stage.get("steps") or []}


def linked_proposal(proposal_id: Optional[str], batch: dict[str, Any]) -> Optional[dict[str, Any]]:
    """The Kubernetes proposal an edited batch came from, on the same system, or None when none was named."""
    if proposal_id is None:
        return None
    from chaosgen.storage import host_proposals

    try:
        row = host_proposals.linked(proposal_id, kubernetes=True)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if _pins(batch) != _pins((row.get("scenario") or {}).get("batch") or {}):
        raise HTTPException(409, f"Proposal {proposal_id} answers an incident on another system than this batch runs on.")
    return row


class BatchTemplateRequest(BatchQueueRequest):
    """How the template is filed in the Catalog. None of it changes what the batch injects."""
    architecture: ArchitectureType = ArchitectureType.UNKNOWN
    tags: list[Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,30}$")]] = Field(default_factory=list, max_length=12)
    hypothesis: Optional[str] = Field(None, max_length=300)


@router.post(
    "/batch/queue",
    summary="Send a checked batch to the pending queue as approved (mutating, never injects)",
    description=(
        "Checks the batch again on the server and queues it only if it is valid and its content_id "
        "equals the one the operator saw at Check (409 otherwise). Sending counts as the operator's "
        "script approval; Arm stays a separate step. Every send is its own copy with its own queue_id, so "
        "the same batch can wait in the queue while another copy of it runs."
    ),
)
def queue(
    body: BatchQueueRequest,
    orch: OrchestratorDep = None,
    lock: MutatingLockDep = None,
    operator: OperatorDep = None,
    _: GatewaySecretDep = None,
) -> dict[str, Any]:
    proposal = linked_proposal(getattr(body, "source_proposal", None), body.batch)
    with lock, _on_target(orch, body.batch):
        orch.set_audit_context(actor=operator, path_used="api_hitl")
        gated: list = []
        report = _checked_again(body, orch, gated)
        positions = [(stage["stage"], number, stage["mode"])
                     for stage in report["plan"] for number, _step in enumerate(stage["steps"], 1)]
        queued = orch.queue_batch(
            name=body.batch["name"], content_id=report["content_id"],
            steps=[{"experiment": exp, "stage": stage, "step": step, "mode": mode}
                   for exp, (stage, step, mode) in zip(gated, positions)],
            gap_seconds=int(body.batch.get("gap_seconds", 30)), source_template=body.source_template,
            source_proposal=proposal["id"] if proposal else None,
        )
        if proposal is not None and proposal["state"] == "proposed":
            from chaosgen.storage import host_proposals

            # sent from the Run builder after an edit: that is its approval, so it leaves Pending approvals
            host_proposals.close(proposal["id"], "approved", approved_by=operator, queued_id=queued["queue_id"],
                                 edited=True)
        from chaosgen.advisor.report_store import save_batch_run_request

        try:  # what was approved, so a finished run can be added to the Catalog as exactly that experiment
            save_batch_run_request(queued["queue_id"], body.batch)
        except OSError:
            pass  # the run is queued either way; Add to Catalog then says the approved batch is missing
    return {"queued": True, "injected": False, "content_id": report["content_id"],
            "queue_id": queued["queue_id"], "names": queued["names"]}


@router.post(
    "/batch/arm",
    summary="Arm a queued batch (HIGH risk: injects, stage by stage)",
    description=(
        "Runs one queued copy of a batch, chosen by queue_id (or by content_id when only one copy is "
        "queued): stages in order, each through the Arm gate, with the "
        "batch gap between them. Stops at the first stage that does not PASS or at HALT, and removes "
        "the steps that did not run. Refuses an incomplete or changed batch. The batch verdict is saved "
        "and audited; read it again with GET /v1/batch/verdict."
    ),
)
def arm(
    orch: OrchestratorDep,
    lock: MutatingLockDep,
    operator: OperatorDep,
    _: GatewaySecretDep,
    content_id: str | None = Query(None, min_length=64, max_length=64, pattern="^[a-f0-9]+$"),
    queue_id: str | None = Query(None, min_length=1, max_length=64, pattern="^[a-f0-9]+$"),
) -> dict[str, Any]:
    if not (content_id or queue_id):
        raise HTTPException(422, "Give the queue_id of the queued batch to arm.")
    with lock:
        orch.set_audit_context(actor=operator, path_used="api_hitl")
        if not orch.claim_api_run():
            raise HTTPException(409, "Cannot arm: another execution is already in progress")
    try:
        return orch.arm_batch(content_id=content_id, queue_id=queue_id)
    finally:
        with lock:
            orch.release_api_run()


@router.delete(
    "/batch/queue/{queue_id}",
    summary="Remove one queued copy of a batch (mutating, never injects)",
    description="Takes every waiting step of that copy out of the queue and audits it as rejected. "
                "Refused (409) while that copy is running: HALT it instead.",
)
def remove(
    queue_id: str = Path(..., min_length=1, max_length=64, pattern="^[a-f0-9]+$"),
    orch: OrchestratorDep = None,
    lock: MutatingLockDep = None,
    operator: OperatorDep = None,
    _: GatewaySecretDep = None,
) -> dict[str, Any]:
    with lock:
        orch.set_audit_context(actor=operator, path_used="api_hitl")
        result = orch.remove_batch(queue_id)
    if not result["removed"]:
        raise HTTPException(409 if "running" in result["reason"] else 404, result["reason"])
    return result


@router.get("/batch/verdict", summary="The verdict of the last batch armed: per stage, per service, overall and resilience")
async def last_verdict() -> dict[str, Any]:
    return await _verdict(None)


@router.get("/batch/verdict/{content_id}", summary="The verdict of one batch, by its checked content_id")
async def verdict_by_content(content_id: str = Path(..., min_length=64, max_length=64, pattern="^[a-f0-9]+$")) -> dict[str, Any]:
    return await _verdict(content_id)


@router.get("/batch/runs/{queue_id}/verdict", summary="The verdict of one run of a batch, by its queue_id")
async def verdict_by_run(queue_id: str = Path(..., min_length=12, max_length=12, pattern="^[a-f0-9]+$")) -> dict[str, Any]:
    from chaosgen.advisor.report_store import load_batch_run

    try:
        return await _rated(load_batch_run(queue_id, "verdict"))
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/batch/runs/{queue_id}/request",
            summary="The batch one finished run approved, to edit it in the Run builder (read-only)",
            description="With the profile it ran on, the Catalog entry it was filled from and the generated "
                        "proposal it answers, so a run sent again from the Run builder keeps them.")
def request_by_run(queue_id: str = Path(..., min_length=12, max_length=12, pattern="^[a-f0-9]+$")) -> dict[str, Any]:
    from chaosgen.advisor.report_store import load_batch_run
    from chaosgen.storage import host_proposals

    try:
        verdict = load_batch_run(queue_id, "verdict")
        batch = load_batch_run(queue_id, "batch")
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    proposal = next((r for r in host_proposals.load() if r.get("queued_id") == queue_id), None) \
        or (host_proposals.get(verdict["source_proposal"]) if verdict.get("source_proposal") else None)
    return {"queue_id": queue_id, "batch": batch, "infra_id": verdict.get("infra_id"),
            "source_template": verdict.get("source_template"), "source_proposal": proposal["id"] if proposal else None}


async def _verdict(content_id: str | None) -> dict[str, Any]:
    from chaosgen.advisor.report_store import load_batch_verdict

    try:
        verdict = load_batch_verdict(content_id)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return await _rated(verdict)


async def _rated(verdict: dict[str, Any]) -> dict[str, Any]:
    from chaosgen.evaluation import batch_verdict as bv

    # the window is evidence even when the steps decide the class (a failed recovery), as on Bare Metal; the class is
    # still the steps' answer. Nothing to read when nothing ran (untested).
    effect = await _run_effect(verdict) if bv.resilience(verdict, None)["class"] != "untested" else None
    verdict["resilience"] = {**bv.resilience(verdict, effect), "effect": effect}
    return verdict


async def _run_effect(verdict: dict[str, Any]) -> dict[str, Any] | None:
    """The run-window evidence plus each fault's audited start and stop (read fresh, never cached: the audit log is
    the record), so the Verdict page can lay faults and user impact on one time axis."""
    from chaosgen.api.routes import telemetry
    from chaosgen.evaluation import batch_verdict as bv

    effect = await _run_window_evidence(verdict)
    faults = bv.fault_spans(verdict, telemetry._audited_experiments())
    return {**effect, "faults": faults} if effect is not None and faults else effect


def _effect_cache(verdict: dict[str, Any], audited: list[dict] | None = None) -> dict[str, Any] | tuple[dict[str, int], str | None, Any]:
    """The batch's run window, the profile Analyze reads it from and the cache file beside the verdict; or why
    the window cannot be measured. Reads the audit log and Settings only."""
    import hashlib
    import json

    from chaosgen.advisor.report_store import batch_verdict_path
    from chaosgen.api.routes import telemetry
    from chaosgen.config.infra_id import parse_infra_id
    from chaosgen.evaluation import batch_verdict as bv

    span = bv.run_span(verdict, telemetry._audited_experiments() if audited is None else audited)
    if span is None:
        return {"status": "not_measured", "detail": "The audit log has no fault window for this batch's runs."}
    window = bv.effect_window(span)
    linked = {p.profile_id for p in telemetry._boutique_linked_profiles()}
    systems = {parse_infra_id(i)[1] for i in span["infra_ids"]}
    # The Boutique lab reads its pinned collector; one other Kubernetes profile reads its own Prometheus (tunnel, login).
    profile_id = None
    if not systems <= linked:
        if len(systems) != 1 or None in systems:
            return {"status": "not_applicable", "window": window,
                    "detail": "Run-window Analyze needs the batch's runs on one system; they span several."}
        profile_id = next(iter(systems))
    runs = sorted(s["run_id"] for stage in verdict["stages"] for s in stage["steps"] if s.get("run_id"))
    def path(*tags: str):
        parts = [verdict["content_id"], runs, *tags] + ([profile_id] if profile_id else [])
        key = hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:16]
        return batch_verdict_path(verdict["content_id"]).with_name(f"effect-{key}.json")
    # New windows keep the traffic and target restarts (2026-12-11). A run read before keeps the evidence it was rated
    # on: Analyze is not run again, and without target_restarts its class cannot change.
    current, earlier = path("clean-baseline", "traffic-restarts"), path("clean-baseline")
    return window, profile_id, earlier if earlier.exists() and not current.exists() else current


def cached_resilience(verdict: dict[str, Any]) -> dict[str, Any]:
    """The resilience class from the verdict and the run-window evidence already cached; never runs Analyze, so a
    run whose window was not read yet stays not_judged until its verdict is opened."""
    import json

    from chaosgen.evaluation import batch_verdict as bv

    effect = None
    if bv.resilience(verdict, None)["class"] == "not_judged":
        where = _effect_cache(verdict)
        if isinstance(where, tuple) and where[2].exists():
            effect = json.loads(where[2].read_text(encoding="utf-8"))
    return bv.resilience(verdict, effect)


async def _run_window_evidence(verdict: dict[str, Any]) -> dict[str, Any] | None:
    """Analyze of the batch's system (Boutique lab or one Kubernetes profile) over the batch's own window, once:
    cached beside the verdict. Pending until the
    window has settled. Never changes the stored verdict or its outcome."""
    import json
    import time

    from chaosgen.api.routes import telemetry
    from chaosgen.evaluation import batch_verdict as bv
    from chaosgen.evaluation import run_baseline
    from chaosgen.evaluation.host_fault_verdict import summarize_effect

    where = _effect_cache(verdict)
    if not isinstance(where, tuple):
        return where
    window, profile_id, cached = where
    async with telemetry.effect_lock(str(cached)):
        if cached.exists():
            return json.loads(cached.read_text(encoding="utf-8"))
        ready = window["observation_start"] + window["observation_minutes"] * 60 + telemetry.LIVE_SETTLE_SECONDS
        if time.time() < ready:
            return {"status": "pending", "window": window,
                    "detail": f"Analyze runs on this batch's window from {time.strftime('%H:%M UTC', time.gmtime(ready))}."}
        hours = telemetry.LIVE_BASELINE_HOURS

        async def analyze(minutes: int, start: int, baseline_end: int) -> dict[str, Any]:
            if profile_id is not None:
                return (await telemetry._analyze_system_live(profile_id, minutes, hours, start, False, baseline_end))["report"]
            return (await telemetry._analyze_boutique_live(minutes, hours, start, False, baseline_end))["report"]
        baseline = await run_baseline.choose(analyze, window["baseline_end"], hours)
        window = {**window, "baseline_end": baseline["end"]}
        try:
            report = await analyze(window["observation_minutes"], window["observation_start"], window["baseline_end"])
        except HTTPException as exc:  # busy, unreachable or retention: shown, retried on the next request
            return {"status": "not_measured", "detail": f"Analyze over the run window failed: {exc.detail}", "window": window}
        effect = {**summarize_effect(report, window, bv.targets(verdict)), "baseline": baseline,
                  "restart_planned": _restart_planned(verdict)}
        cached.parent.mkdir(parents=True, exist_ok=True)
        cached.write_text(json.dumps(effect, indent=2), encoding="utf-8")
        return effect


def _restart_planned(verdict: dict[str, Any]) -> bool | None:
    """Whether the batch's own faults restart their target (a pod kill), from the batch its run approved; None when
    that batch was not recorded, so a restart is never called a crash without knowing what was injected."""
    from chaosgen.advisor.report_store import load_batch_run
    from chaosgen.evaluation import batch_verdict as bv

    try:
        batch = load_batch_run(verdict["queue_id"], "batch")
    except (KeyError, FileNotFoundError):
        return None
    kinds = {f.get("fault_type") for stage in batch.get("stages") or [] for step in stage.get("steps") or []
             for f in step.get("faults") or []}
    return bool(kinds & bv.RESTARTING_FAULTS)


@router.get("/batch/templates", summary="Batch templates saved to the Catalog (read-only)")
def list_templates() -> dict[str, Any]:
    templates = batch_templates.load()
    return {"count": len(templates), "templates": templates}


@router.post(
    "/batch/templates",
    summary="Save a checked batch to the Catalog as a template (mutating, never injects or queues)",
    description=(
        "Requires a passing Check: the batch is checked again and must carry the content_id the "
        "operator saw. The template drops the profile pin and success checks, and is checked again "
        "whenever it is used. A template with the same name is replaced."
    ),
)
def save_template(
    body: BatchTemplateRequest,
    orch: OrchestratorDep = None,
    lock: MutatingLockDep = None,
    operator: OperatorDep = None,
    _: GatewaySecretDep = None,
) -> dict[str, Any]:
    from chaosgen.api.routes.catalog_runs import refuse_other_kind

    with lock:
        refuse_other_kind(str(body.batch.get("name") or ""), "batch")
        report = _checked_again(body, orch)
        record = batch_templates.save(body.batch, saved_by=operator, content_id=report["content_id"],
                                      architecture=body.architecture.value, tags=body.tags,
                                      hypothesis=(body.hypothesis or "").strip() or None,
                                      source_template=body.source_template)
    return {"saved": True, "name": record["name"]}


@router.delete("/batch/templates/{name}", summary="Delete a batch template (mutating)")
def delete_template(
    name: str = Path(..., max_length=60),
    lock: MutatingLockDep = None,
    operator: OperatorDep = None,
    _: GatewaySecretDep = None,
) -> dict[str, Any]:
    with lock:
        if not batch_templates.delete(name):
            raise HTTPException(404, f"No batch template named {name!r}")
    return {"deleted": True, "name": name}
