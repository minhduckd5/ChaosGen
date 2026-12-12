"""Bare Metal fault queue (docs/adr-bare-metal-fault-executor.md, step 3b): Send to queue, Arm, Halt.

Send to queue is the operator's approval of one re-planned fault, bound to its hash. Arm re-plans against the
saved profile and runs only if nothing changed. One host fault runs at a time; Halt reverts it within a second.
"""
from __future__ import annotations

import threading
import time
from typing import Annotated, Any, Literal, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from chaosgen.api.deps import GatewaySecretDep, MutatingLockDep, OperatorDep
from chaosgen.api.routes.telemetry import HostFaultRequest
from chaosgen.schemas.batch import MAX_PARALLEL, MAX_STAGES  # hard ceilings; Check applies the Settings limits


class HostScenarioStage(BaseModel):
    steps: list[HostFaultRequest] = Field(min_length=1, max_length=MAX_PARALLEL)


class HostScenarioRequest(BaseModel):
    """Stages run one after another; the faults inside a stage run together, on different hosts."""
    name: str = Field(min_length=1, max_length=60)
    gap_seconds: int = Field(30, ge=0, le=300)
    stages: list[HostScenarioStage] = Field(min_length=1, max_length=MAX_STAGES)


class HostScenarioQueue(BaseModel):
    scenario: HostScenarioRequest
    content_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    # the Catalog entry the Run builder was filled from; it lists this run in its history. Never changes what runs.
    source_template: Optional[str] = Field(None, min_length=1, max_length=60)
    # the generated proposal the operator edited in the Run builder; the run keeps answering that proposal's incident
    source_proposal: Optional[str] = Field(None, pattern=r"^[0-9a-f]{16}$")

router = APIRouter(prefix="/v1", tags=["host-faults"])
_ACTIVE: dict[str, threading.Event] = {}   # run_id -> halt flag of the one running fault
_ACTIVE_LOCK = threading.Lock()


def _host_profile(system: str):
    from chaosgen.config.settings import load_settings

    saved = next((p for p in load_settings().connect.host_profiles if p.profile_id == system), None)
    if saved is None:
        raise HTTPException(404, "No Bare Metal profile has that id.")
    return saved


def _audit(event_type: str, operator: str, run_id: str, profile_id: str, notes: str) -> None:
    from chaosgen.storage.audit import AuditStore, TargetClusterContext

    AuditStore().emit(event_type=event_type, path_used="api_hitl", actor=operator, run_id=run_id, notes=notes,
                      target_cluster_context=TargetClusterContext(infra_id=f"connect-host:{profile_id}",
                                                                  environment_hint="bare_metal"))


@router.post("/telemetry/systems/{system}/fault-queue", summary="Send one Bare Metal fault plan to the queue (approves it; never runs it)")
def queue_host_fault(system: str, body: HostFaultRequest, lock: MutatingLockDep = None,
                     operator: OperatorDep = None, _: GatewaySecretDep = None) -> dict[str, Any]:
    from chaosgen.evaluation.host_fault_plan import plan_host_fault
    from chaosgen.storage import host_fault_queue as q

    result = plan_host_fault(_host_profile(system), body.unit, body.fault, body.dose, body.seconds)
    if not result["valid"]:
        raise HTTPException(422, {"message": "The plan does not pass its checks.", "checks": result["checks"]})
    plan = result["plan"]
    row = {"plan": plan, "profile_id": system, "request": body.model_dump(), "approved_hash": q.plan_hash(plan),
           "queued_by": operator, "queued_at": int(time.time()), "state": "queued"}
    with q.LOCK:
        rows = q.load()
        rows.append(row)
        q.save(rows)
    _audit("script_approved", operator, plan["run_id"], system,
           f"queued {plan['fault']} on {plan['unit']} ({plan['ssh']['host']}), plan {row['approved_hash'][:12]}")
    return {**row, "trusted": True}


def _max_parallel() -> int:
    return _limits()["max_parallel"]


def _limits() -> dict[str, int]:
    """Settings, Batches: faults together in one stage and stages per scenario, shared with Kubernetes batches."""
    from chaosgen.config.settings import load_settings

    batch = getattr(load_settings(), "batch", None)
    return {"max_parallel": int(getattr(batch, "max_parallel_faults", 3) or 3),
            "max_stages": int(getattr(batch, "max_stages", 10) or 10)}


@router.post("/telemetry/systems/{system}/scenario-check",
             summary="Check a multi-step Bare Metal scenario (dry run: connects to nothing, executes nothing)")
def check_host_scenario(system: str, body: HostScenarioRequest, _: GatewaySecretDep = None) -> dict[str, Any]:
    from chaosgen.evaluation.host_scenario import check_scenario

    return check_scenario(_host_profile(system), body.model_dump(), **_limits())


@router.post("/telemetry/systems/{system}/scenario-queue",
             summary="Send a checked Bare Metal scenario to the queue (approves it; never runs it)")
def queue_host_scenario(system: str, body: HostScenarioQueue, lock: MutatingLockDep = None,
                        operator: OperatorDep = None, _: GatewaySecretDep = None) -> dict[str, Any]:
    from chaosgen.storage import host_proposals

    proposal = None
    if body.source_proposal is not None:
        try:
            proposal = host_proposals.linked(body.source_proposal, kubernetes=False)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        if proposal["profile_id"] != system:
            raise HTTPException(409, f"Proposal {body.source_proposal} answers an incident on another system.")
    queued = _queue_checked(system, body.scenario.model_dump(), body.content_id, operator,
                            source_template=body.source_template, source_proposal=body.source_proposal)
    if proposal is not None and proposal["state"] == "proposed":
        # sent from the Run builder after an edit: that is its approval, so it leaves Pending approvals
        host_proposals.close(proposal["id"], "approved", approved_by=operator,
                             queued_run_id=queued["plan"]["run_id"], edited=True)
    return queued


def _queue_checked(system: str, request: dict[str, Any], content_id: str, operator: str,
                   origin: dict[str, Any] | None = None, source_template: str | None = None,
                   source_proposal: str | None = None) -> dict[str, Any]:
    """Check the scenario again on the saved profile and queue exactly that plan, bound to the content id seen.
    origin names a generated proposal it came from; without it the row came from the Run builder."""
    from chaosgen.evaluation.host_scenario import check_scenario
    from chaosgen.storage import host_fault_queue as q

    result = check_scenario(_host_profile(system), request, **_limits())
    if not result["valid"]:
        raise HTTPException(422, {"message": "The scenario does not pass its checks.", "checks": result["checks"]})
    if result["content_id"] != content_id:
        raise HTTPException(409, "The scenario changed since it was checked. Check it again.")
    plan = result["plan"]
    row = {"kind": "scenario", "plan": plan, "profile_id": system, "request": request,
           "approved_hash": result["content_id"], "queued_by": operator, "queued_at": int(time.time()), "state": "queued"}
    if origin is not None:
        row["origin"] = origin
    if source_template is not None:
        row["source_template"] = source_template
    if source_proposal is not None:
        row["source_proposal"] = source_proposal
    with q.LOCK:
        rows = q.load()
        rows.append(row)
        q.save(rows)
    steps = sum(len(stage["steps"]) for stage in plan["stages"])
    _audit("script_approved", operator, plan["run_id"], system,
           f"queued scenario {plan['name']}: {len(plan['stages'])} stage(s), {steps} fault(s), "
           f"plan {result['content_id'][:12]}")
    return {**row, "trusted": True}


@router.get("/host-faults", summary="Queued, running and finished Bare Metal faults")
def list_host_faults(_: GatewaySecretDep = None) -> dict[str, Any]:
    from chaosgen.storage import host_fault_queue as q

    return {"items": q.load(), "running": sorted(_ACTIVE)}


@router.delete("/host-faults/{run_id}", summary="Remove a queued Bare Metal fault")
def delete_host_fault(run_id: str, lock: MutatingLockDep = None, operator: OperatorDep = None,
                      _: GatewaySecretDep = None) -> dict[str, Any]:
    from chaosgen.storage import host_fault_queue as q

    with q.LOCK:
        rows = q.load()
        row = next((r for r in rows if r["plan"]["run_id"] == run_id), None)
        if row is None:
            raise HTTPException(404, "No such queued fault.")
        if row["state"] == "running":
            raise HTTPException(409, "It is running; Halt it first.")
        q.save([r for r in rows if r is not row])
    return {"deleted": run_id}


@router.post("/host-faults/{run_id}/arm", status_code=202, summary="Run one queued Bare Metal fault (the second gate)")
def arm_host_fault(run_id: str, lock: MutatingLockDep = None, operator: OperatorDep = None,
                   _: GatewaySecretDep = None) -> dict[str, Any]:
    from chaosgen.evaluation.host_fault_plan import plan_host_fault
    from chaosgen.storage import host_fault_queue as q

    row = next((r for r in q.load() if r["plan"]["run_id"] == run_id), None)
    if row is None:
        raise HTTPException(404, "No such queued fault.")
    if row["state"] != "queued":
        raise HTTPException(409, f"It is {row['state']}; queue the fault again to run it again.")
    if not row["trusted"]:
        raise HTTPException(409, "Its approval does not verify (the saved queue was changed). Send it to the queue again.")
    saved = _host_profile(row["profile_id"])
    if row.get("kind") == "scenario":
        from chaosgen.evaluation.host_scenario import check_scenario

        again = check_scenario(saved, row["request"], **_limits())
        changed = not again["valid"] or again["content_id"] != row["approved_hash"]
    else:
        again = plan_host_fault(saved, **row["request"])
        changed = not again["valid"] or q.plan_hash(again["plan"]) != row["approved_hash"]
    if changed:
        raise HTTPException(409, "The profile changed since this fault was queued. Send it to the queue again.")
    with _ACTIVE_LOCK:
        if _ACTIVE:
            raise HTTPException(409, "Another Bare Metal fault is running.")
        halt = _ACTIVE[run_id] = threading.Event()
    q.update(run_id, state="running", armed_by=operator, armed_at=int(time.time()))
    _audit("approved", operator, run_id, row["profile_id"], f"armed by {operator}")
    target = _run_scenario if row.get("kind") == "scenario" else _run
    threading.Thread(target=target, args=(row, saved, operator, halt), name=f"host-fault-{run_id}", daemon=True).start()
    return {"run_id": run_id, "state": "running"}


@router.post("/host-faults/{run_id}/halt", summary="Revert the running Bare Metal fault now")
def halt_host_fault(run_id: str, operator: OperatorDep = None, _: GatewaySecretDep = None) -> dict[str, Any]:
    halt = _ACTIVE.get(run_id)
    if halt is None:
        raise HTTPException(409, "That fault is not running.")
    halt.set()
    return {"run_id": run_id, "halt": "requested"}


def _execute_step(plan: dict[str, Any], profile_id: str, saved: Any, operator: str, approved_by: str,
                  halted, also_targeted: tuple[str, ...] = ()) -> tuple[dict[str, Any], Any]:
    """Run one planned fault through the executor and save its receipt. Returns (receipt, receipt path)."""
    from chaosgen.api.routes.telemetry import _held, _saved_system, _tunnel_config
    from chaosgen.config.paths import CONFIG_DIR
    from chaosgen.ingestion import host_evidence
    from chaosgen.lab import host_fault_executor as hx
    from chaosgen.storage.audit import AuditStore

    profile, _digest = _saved_system(profile_id)
    if plan.get("power"):
        from chaosgen.config.secrets import read_profile_proxmox_token
        from chaosgen.lab import vm_power

        transport = vm_power.transport_for(plan, read_profile_proxmox_token(profile_id), CONFIG_DIR / "host_fault_receipts")
    elif plan.get("executor") == "local":
        from chaosgen.lab.load_generator import transport_for

        transport = transport_for(plan, saved.key_path)
    else:
        transport = hx.SshTransport(plan["ssh"]["host"], plan["ssh"]["user"], plan["ssh"]["port"],
                                    plan["ssh"]["jump_hosts"], identity_file=saved.key_path)
    log_recovery = None
    if profile.access_logs and profile.log_source is not None:
        loki = host_evidence.connect_logs(profile)
        log_recovery = lambda start, stopped, end: host_evidence.clean_request_recovery(  # noqa: E731
            loki, profile, start, stopped, end)
    with _held(_tunnel_config(profile_id)):
        receipt = hx.execute(plan, transport=transport,
                             # a VM stop takes every unit on its host down: those are targets too, not collateral
                             probe=hx.PrometheusProbe(host_evidence.connect(profile), profile, plan["unit"],
                                                      tuple(sorted({*also_targeted, *plan.get("affects", ())} - {plan["unit"]}))),
                             audit=AuditStore(), actor=operator, profile_id=profile_id, approved_by=approved_by,
                             abort_error_percent=saved.telemetry.abort_error_percent, halted=halted,
                             log_recovery=log_recovery)
    return receipt, hx.save_receipt(receipt, CONFIG_DIR / "host_fault_receipts")


def _run(row: dict[str, Any], saved: Any, operator: str, halt: threading.Event) -> None:
    from chaosgen.storage import host_fault_queue as q

    plan, run_id = row["plan"], row["plan"]["run_id"]
    try:
        receipt, path = _execute_step(plan, row["profile_id"], saved, operator, row["queued_by"], halt.is_set)
        q.update(run_id, state="done", outcome=receipt["outcome"], abort_reason=receipt["abort_reason"],
                 receipt=str(path), finished_at=int(time.time()))
    except Exception as exc:  # noqa: BLE001 - recorded on the row; the host's armed expiry still ends any fault
        q.update(run_id, state="done", outcome="failure", error=f"{type(exc).__name__}: {exc}",
                 finished_at=int(time.time()))
    finally:
        with _ACTIVE_LOCK:
            _ACTIVE.pop(run_id, None)


# The first of these that any step reached is the scenario's outcome; otherwise it succeeded.
SCENARIO_OUTCOMES = ("failure", "aborted", "partial", "blocked")


def _run_scenario(row: dict[str, Any], saved: Any, operator: str, halt: threading.Event,
                  execute_step=None, sleep=time.sleep) -> None:
    """Stages in order, the steps of a stage on their own threads. The first step that does not succeed, or that ran
    but was not seen healthy again after its revert, stops its siblings and skips the remaining stages: the next fault
    never lands on a system whose recovery is unconfirmed. Halt stops everything. Every step keeps its own receipt."""
    from chaosgen.evaluation.host_scenario import scenario_units
    from chaosgen.storage import host_fault_queue as q

    execute_step = execute_step or _execute_step
    plan, run_id = row["plan"], row["plan"]["run_id"]
    units = tuple(scenario_units(plan))
    stop = threading.Event()
    results: list[dict[str, Any]] = []

    def halted():
        if halt.is_set():
            return "operator halt"
        return "scenario stopped: another step did not succeed or recover" if stop.is_set() else False

    def step(p: dict[str, Any], stage: int, done: dict[str, dict[str, Any]]) -> None:
        try:
            receipt, path = execute_step(p, row["profile_id"], saved, operator, row["queued_by"], halted,
                                         tuple(u for u in units if u != p["unit"]))
            recovery = receipt.get("recovery")
            done[p["run_id"]] = {"run_id": p["run_id"], "stage": stage, "unit": p["unit"], "fault": p["fault"],
                                 "outcome": receipt["outcome"], "abort_reason": receipt["abort_reason"], "receipt": str(path),
                                 **({"recovered": bool(recovery.get("recovered"))} if recovery else {})}
        except Exception as exc:  # noqa: BLE001 - recorded; the host's armed expiry still ends the fault
            done[p["run_id"]] = {"run_id": p["run_id"], "stage": stage, "unit": p["unit"], "fault": p["fault"],
                                 "outcome": "failure", "error": f"{type(exc).__name__}: {exc}"}
        if done[p["run_id"]]["outcome"] != "success" or done[p["run_id"]].get("recovered") is False:
            stop.set()

    try:
        for s, stage in enumerate(plan["stages"], 1):
            if halt.is_set() or stop.is_set():
                results += [{"run_id": p["run_id"], "stage": s, "unit": p["unit"], "fault": p["fault"],
                             "outcome": "skipped"} for p in stage["steps"]]
                continue
            done: dict[str, dict[str, Any]] = {}
            threads = [threading.Thread(target=step, args=(p, s, done), name=f"host-step-{p['run_id']}", daemon=True)
                       for p in stage["steps"]]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            results += [done[p["run_id"]] for p in stage["steps"]]
            q.update(run_id, steps=results)
            if s < len(plan["stages"]):
                wake = time.time() + plan["gap_seconds"]
                while time.time() < wake and not (halt.is_set() or stop.is_set()):
                    sleep(0.5)
        outcome = next((o for o in SCENARIO_OUTCOMES if any(r["outcome"] == o for r in results)), "success")
        if outcome == "success" and halt.is_set():
            outcome = "aborted"
        q.update(run_id, state="done", outcome=outcome, steps=results, finished_at=int(time.time()),
                 abort_reason="operator halt" if halt.is_set() else
                 next((r.get("abort_reason") for r in results if r.get("abort_reason")), None))
    except Exception as exc:  # noqa: BLE001
        q.update(run_id, state="done", outcome="failure", steps=results, error=f"{type(exc).__name__}: {exc}",
                 finished_at=int(time.time()))
    finally:
        with _ACTIVE_LOCK:
            _ACTIVE.pop(run_id, None)


def halt_all() -> list[str]:
    """EMERGENCY HALT for Bare Metal: flag every running fault or scenario. Each reverts within about a second."""
    with _ACTIVE_LOCK:
        running = list(_ACTIVE.items())
    for _run_id, flag in running:
        flag.set()
    return [run_id for run_id, _flag in running]


class GenerateRequest(BaseModel):
    """The Analyze window to generate from (the same window the operator just looked at)."""
    observation_start: int = Field(ge=0)
    observation_minutes: int = Field(ge=5, le=1440)
    baseline_end: Optional[int] = Field(None, ge=0)
    baseline_hours: int = Field(2, ge=1, le=24)
    mode: Literal["mix", "per_anomaly"] = "mix"
    use_model: bool = False
    # the operator asks for a new experiment although the Catalog holds a KNOWN one for this incident
    generate_anyway: bool = False


def _provider_factory():
    """The model set in Settings > AI. Built only when the operator asks for model generation."""
    from chaosgen.advisor.llm_advisor import build_provider
    from chaosgen.config.settings import load_settings

    settings = load_settings()
    return build_provider(settings.llm_provider, settings.llm_model)


@router.post("/telemetry/systems/{system}/generate-scenarios",
             summary="Generate Bare Metal chaos scenarios from one Analyze window (proposals only; nothing is queued)")
async def generate_host_scenarios(system: str, body: GenerateRequest, request: Request, operator: OperatorDep = None,
                                  _: GatewaySecretDep = None) -> dict[str, Any]:
    from fastapi.concurrency import run_in_threadpool

    from chaosgen.api.routes import telemetry
    from chaosgen.evaluation.host_scenario_generator import anomalies, generate

    if _is_boutique(system):
        saved = _kubernetes_target(system, _orchestrator(request))
        result = await telemetry._analyze_boutique_live(body.observation_minutes, body.baseline_hours,
                                                        body.observation_start, False, body.baseline_end)
    else:
        kube = _kubernetes_profile(system)
        saved = _profile_target(kube, _orchestrator(request)) if kube is not None else _host_profile(system)
        result = await telemetry._analyze_system_live(system, body.observation_minutes, body.baseline_hours,
                                                       body.observation_start, False, body.baseline_end)
    found = _catalog_lookup(system, result["report"], "manual", body.use_model, body.generate_anyway)
    if found["state"] == "known" and not body.generate_anyway:
        return {"status": "known", "catalog": found, "anomalies": anomalies(result["report"]), "groups": [],
                "mode": body.mode, "scenarios": [], "rejected": [], "live_window": result.get("live_window"), "filed": []}
    hints = _hints(found, system) if body.use_model else None
    generated = await run_in_threadpool(generate, result["report"], saved, mode=body.mode, max_parallel=_max_parallel(),
                                        provider_factory=_provider_factory if body.use_model else None, hints=hints)
    if body.use_model:
        generated["model"] = _model_name()
    from chaosgen.storage import host_proposals

    filed = host_proposals.file(system, generated, _window(result.get("live_window") or {}), created_by=operator,
                                trigger="manual")
    return {**generated, "catalog": found, "live_window": result.get("live_window"), "filed": [p["id"] for p in filed]}


def _hints(found: dict[str, Any], system: str) -> dict[str, Any]:
    from chaosgen.evaluation import catalog_lookup

    return catalog_lookup.hints(found, system)


def _profiles_of(system: str) -> set[str]:
    """The profiles a KNOWN batch may have run on to match this system: itself, and for the Boutique lab its linked
    Kubernetes profiles."""
    if not _is_boutique(system):
        return {system}
    from chaosgen.api.routes.telemetry import _boutique_linked_profiles

    return {system} | {p.profile_id for p in _boutique_linked_profiles()}


def _catalog_lookup(system: str, report: dict[str, Any], trigger: str, model_requested: bool,
                    forced: bool = False) -> dict[str, Any]:
    """Look the incident up in the Catalog before generating, and record the answer (the Known/new evidence)."""
    from chaosgen.evaluation import catalog_lookup
    from chaosgen.evaluation.host_scenario_generator import anomalies
    from chaosgen.storage import catalog_lookups

    environment = "kubernetes" if _is_boutique(system) or _kubernetes_profile(system) is not None else "host"
    found = catalog_lookup.lookup(environment, anomalies(report), _profiles_of(system))
    if found["signals"]:
        catalog_lookups.append(system=system, environment=environment, trigger=trigger, lookup=found,
                               model_requested=model_requested, forced=forced)
    return found


def _is_boutique(system: str) -> bool:
    """The Boutique lab, by its own id or a Kubernetes profile linked to its pinned Prometheus source."""
    from chaosgen.api.routes.telemetry import _boutique_linked_profiles
    from chaosgen.ingestion.live_evidence import BOUTIQUE

    return system == BOUTIQUE.id or system in {p.profile_id for p in _boutique_linked_profiles()}


def _kubernetes_profile(system: str):
    """A saved Kubernetes Connect profile with its own analysis set up (the school monolith and modulith), or None.
    Profiles linked to the Boutique source go through the Boutique target instead."""
    from chaosgen.config.settings import load_settings

    if _is_boutique(system):
        return None
    return next((p for p in load_settings().connect.kubernetes_profiles
                 if p.profile_id == system and p.telemetry.enabled), None)


def _profile_target(saved, orch):
    """A Kubernetes profile as a generator target: its own namespace and units, steps pinned to it (Check runs a pinned
    step on its own profile, active or not), and only the faults its observer can measure."""
    from chaosgen.config.infra_id import profile_infra_id
    from chaosgen.evaluation import k8s_scenario_target

    units = list(dict.fromkeys(u.name for u in saved.telemetry.units if u.name))
    # a container unit runs as its workload's service; an app unit's name is its service
    workloads = {u.name: u.workload for u in saved.telemetry.units if u.name and u.resources == "container" and u.workload}
    return k8s_scenario_target.target(saved.profile_id, saved.default_namespace, units, _batch_check(orch),
                                      infra_id=profile_infra_id("kubernetes", saved.profile_id),
                                      faults=k8s_scenario_target.profile_faults(saved), workloads=workloads)


def _batch_check(orch):
    """The Run builder's own batch Check: bound to the system the steps are pinned to, which need not be active."""
    from chaosgen.api.routes import batch

    return lambda payload: batch.check(payload, orch)


def _orchestrator(request: Request):
    orch = getattr(request.app.state, "orchestrator", None)
    if orch is None:
        raise HTTPException(503, "orchestrator not initialized")
    return orch


def _kubernetes_target(system: str, orch):
    """The Boutique lab as a generator target: its roster as units, scenarios checked by the Run builder's batch Check
    (read-only). Steps are pinned to the linked Kubernetes profile, so Check refuses them unless that profile is the
    active one: the operator makes it active, never the generator."""
    from chaosgen.api.routes.telemetry import _boutique_linked_profiles
    from chaosgen.config.infra_id import profile_infra_id
    from chaosgen.evaluation import k8s_scenario_target
    from chaosgen.ingestion.live_evidence import BOUTIQUE

    linked = [p.profile_id for p in _boutique_linked_profiles()]
    pin = system if system in linked else (linked[0] if linked else None)
    return k8s_scenario_target.target(system, BOUTIQUE.namespace, list(BOUTIQUE.roster), _batch_check(orch),
                                      infra_id=profile_infra_id("kubernetes", pin) if pin else None)


def _model_name() -> str:
    from chaosgen.config.settings import load_settings

    settings = load_settings()
    return f"{settings.llm_provider} / {settings.llm_model or 'default'}"


def _window(live: dict[str, Any]) -> dict[str, Any]:
    return {k: live.get(k) for k in ("observation_start", "observation_end", "baseline_start", "baseline_end")}


_AUTO_TASKS: set = set()   # keeps background generations alive until they finish
_LAST_AUTO: dict[str, dict[str, Any]] = {}   # per system: how the latest automatic generation ended (in memory)


def auto_generate(system: str, result: dict[str, Any], operator: str, orch=None) -> dict[str, Any]:
    """After an Analyze of a host system: when the report has a real anomaly (an eligible deviation, a user-impact
    window or a suspected network path), generate scenarios in the background with the configured model inside the
    generator's rules (rule draft when the model fails) and file them in Pending approvals. Never queues anything."""
    import asyncio
    import logging

    from fastapi.concurrency import run_in_threadpool

    from chaosgen.config.settings import load_settings
    from chaosgen.evaluation.host_scenario_generator import anomalies, generate
    from chaosgen.storage import host_proposals

    saved = next((p for p in load_settings().connect.host_profiles if p.profile_id == system), None)
    if saved is None and orch is not None:
        kube = _kubernetes_profile(system)
        if _is_boutique(system):
            saved = _kubernetes_target(system, orch)
        elif kube is not None:
            saved = _profile_target(kube, orch)
    if saved is None:
        return {"status": "not_available", "reason": "The generator plans Bare Metal and Kubernetes profile faults only."}
    found = anomalies(result["report"])
    if not found:
        return {"status": "skipped", "reason": "No real anomaly in this window."}
    known = _catalog_lookup(system, result["report"], "auto", model_requested=True)
    if known["state"] == "known":
        _LAST_AUTO[system] = {"status": "known", "started_at": time.time(), "finished_at": time.time(),
                              "catalog": known, "filed": 0, "rejected": []}
        return {"status": "known", "catalog": known, "anomalies": len(found)}

    started_at = time.time()
    _LAST_AUTO[system] = {"status": "running", "started_at": started_at}

    def work() -> None:
        generated = generate(result["report"], saved, mode="mix", max_parallel=_max_parallel(),
                             provider_factory=_provider_factory, hints=_hints(known, system))
        generated["model"] = _model_name() if generated.get("source") == "model" else None
        filed = len(host_proposals.file(system, generated, _window(result.get("live_window") or {}),
                                        created_by=operator, trigger="auto"))
        # 0 filed is a result too: keep why, so the Analyze page can say it instead of "started" forever
        _LAST_AUTO[system] = {"status": generated.get("status"), "started_at": started_at, "finished_at": time.time(),
                              "source": generated.get("source"), "note": generated.get("note"), "filed": filed,
                              "rejected": [r["reason"] for r in generated.get("rejected", [])][:5]}

    async def run() -> None:
        try:
            await run_in_threadpool(work)
        except Exception as exc:  # noqa: BLE001 - a failed background generation must not touch the Analyze result
            from chaosgen.evaluation.host_scenario_generator import _cause

            logging.getLogger(__name__).exception("Automatic scenario generation failed for %s", system)
            _LAST_AUTO[system] = {"status": "failed", "started_at": started_at, "finished_at": time.time(),
                                  "note": _cause(exc), "filed": 0, "rejected": []}

    task = asyncio.get_running_loop().create_task(run())
    _AUTO_TASKS.add(task)
    task.add_done_callback(_AUTO_TASKS.discard)
    return {"status": "started", "anomalies": len(found), "started_at": started_at}


@router.get("/telemetry/systems/{system}/auto-generation",
            summary="How the latest automatic scenario generation for this system ended")
def last_auto_generation(system: str) -> dict[str, Any]:
    return _LAST_AUTO.get(system) or {"status": "none"}


# --- Pending approvals: generated proposals (never armable) -------------------------------------------------------

@router.get("/host-proposals", summary="Generated scenario proposals waiting in Pending approvals")
def list_host_proposals() -> dict[str, Any]:
    from chaosgen.storage import host_proposals

    from chaosgen.evaluation import catalog_lookup
    from chaosgen.evaluation.catalog_knowledge import incident_anomalies

    catalog = catalog_lookup.index()
    # Known or new is rebuilt on every read: an entry added, deleted or re-saved since generation changes the label
    return {"items": [{**r, "catalog": catalog_lookup.lookup(
        "kubernetes" if r.get("kind") == "kubernetes" else "host", incident_anomalies(r),
        _profiles_of(r["profile_id"]) if r.get("kind") == "kubernetes" else {r["profile_id"]},
        catalog)} for r in host_proposals.load() if r["state"] == "proposed"]}


def _open_proposal(proposal_id: str) -> dict[str, Any]:
    from chaosgen.storage import host_proposals

    row = host_proposals.get(proposal_id)
    if row is None or row["state"] != "proposed":
        raise HTTPException(404, "No open proposal with that id.")
    return row


@router.post("/host-proposals/{proposal_id}/approve",
             summary="Approve a proposal: check it again and send it to the Pending queue (never runs it)")
def approve_host_proposal(proposal_id: str, request: Request, lock: MutatingLockDep = None,
                          operator: OperatorDep = None, _: GatewaySecretDep = None) -> dict[str, Any]:
    from chaosgen.storage import host_proposals

    row = _open_proposal(proposal_id)
    scenario = row["scenario"]
    if row.get("kind") == "kubernetes":
        # the batch Send to queue: Check again on the server, the content id the operator saw, never injects
        from chaosgen.api.routes import batch

        queued = batch.queue(batch.BatchQueueRequest(batch=scenario["batch"], expected_content_id=scenario["content_id"]),
                             _orchestrator(request), lock, operator)
        host_proposals.close(proposal_id, "approved", approved_by=operator, queued_id=queued["queue_id"])
        return {"approved": True, "queue_id": queued["queue_id"]}
    # the content id the operator saw is the one generated; a changed profile makes it differ and refuses the approval
    origin = {"kind": "proposal", "proposal_id": proposal_id, "trigger": row.get("trigger"),
              "source": row.get("source"), "model": row.get("model")}
    queued = _queue_checked(row["profile_id"], scenario["request"], scenario["content_id"], operator, origin)
    host_proposals.close(proposal_id, "approved", approved_by=operator, queued_run_id=queued["plan"]["run_id"])
    return {"approved": True, "run_id": queued["plan"]["run_id"]}


class RejectRequest(BaseModel):
    """Why the operator rejected a proposal (optional): the next generation on this system is told, so the model does
    not propose it again."""
    model_config = {"extra": "forbid"}
    reason: Optional[str] = Field(None, max_length=300)


@router.post("/host-proposals/{proposal_id}/reject", summary="Reject a proposal (it leaves Pending approvals)")
def reject_host_proposal(proposal_id: str, body: Optional[RejectRequest] = None, lock: MutatingLockDep = None,
                         operator: OperatorDep = None, _: GatewaySecretDep = None) -> dict[str, Any]:
    from chaosgen.storage import host_proposals

    row = _open_proposal(proposal_id)
    reason = ((body.reason if body else None) or "").strip() or None
    host_proposals.close(proposal_id, "rejected", rejected_by=operator, reject_reason=reason)
    _audit("rejected", operator, proposal_id, row["profile_id"],
           f"rejected proposal {row['scenario']['name']}" + (f": {reason}" if reason else ""))
    return {"rejected": True}


@router.post("/host-proposals/{proposal_id}/batch",
             summary="Save a proposal to the Catalog as a batch (never queues it)")
def batch_from_host_proposal(proposal_id: str, lock: MutatingLockDep = None, operator: OperatorDep = None,
                             _: GatewaySecretDep = None) -> dict[str, Any]:
    from chaosgen.storage import host_proposals

    row = _open_proposal(proposal_id)
    if row.get("kind") == "kubernetes":
        raise HTTPException(409, "Edit it in the Run builder and save it to the Catalog from there.")
    record = _save_batch(row["profile_id"], row["scenario"]["request"], row["scenario"]["content_id"], operator,
                         row["scenario"].get("why"))
    host_proposals.close(proposal_id, "batched", batched_by=operator, batch=record["name"])
    return {"saved": True, "name": record["name"]}


@router.post("/host-proposals/{proposal_id}/template",
             summary="Save a proposal to the Catalog as a template: its units are left out (never queues it)")
def template_from_host_proposal(proposal_id: str, lock: MutatingLockDep = None, operator: OperatorDep = None,
                                _: GatewaySecretDep = None) -> dict[str, Any]:
    from chaosgen.storage import host_proposals

    row = _open_proposal(proposal_id)
    if row.get("kind") == "kubernetes":
        raise HTTPException(409, "Edit it in the Run builder and save it to the Catalog from there.")
    record = _save_host_template(row["profile_id"], row["scenario"]["request"], row["scenario"]["content_id"], operator,
                                 row["scenario"].get("why"))
    host_proposals.close(proposal_id, "templated", templated_by=operator, template=record["name"])
    return {"saved": True, "name": record["name"]}


# --- Catalog: Bare Metal batches, in the same store as Kubernetes batches ------------------------------------------

class HostBatchRequest(BaseModel):
    """How the batch is filed in the Catalog, as for Kubernetes batches. None of it changes what the batch injects."""
    scenario: HostScenarioRequest
    content_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    description: Optional[str] = Field(None, max_length=300)
    architecture: Optional[str] = Field(None, max_length=40)   # None: the profile's architecture
    tags: list[Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,30}$")]] = Field(default_factory=list, max_length=12)
    hypothesis: Optional[str] = Field(None, max_length=300)
    # the template the Run builder was filled from; confirming a run of the batch makes it KNOWN too
    source_template: Optional[str] = Field(None, min_length=1, max_length=60)


def _save_batch(system: str, request: dict[str, Any], content_id: str, operator: str, description: Optional[str],
                architecture: Optional[str] = None, tags: Optional[list[str]] = None,
                hypothesis: Optional[str] = None, source_template: Optional[str] = None) -> dict[str, Any]:
    from chaosgen.evaluation.host_scenario import check_scenario
    from chaosgen.storage import batch_templates

    profile = _host_profile(system)
    result = check_scenario(profile, request, **_limits())
    if not result["valid"]:
        raise HTTPException(422, {"message": "Only a batch that passes Check can be saved.", "checks": result["checks"]})
    if result["content_id"] != content_id:
        raise HTTPException(409, "The batch changed since it was checked. Check it again.")
    from chaosgen.schemas.discovery import ArchitectureType

    if architecture is not None and architecture not in {a.value for a in ArchitectureType}:
        raise HTTPException(422, f"Unknown architecture {architecture!r}.")
    filed = architecture or getattr(profile.architecture, "value", profile.architecture) or "unknown"
    from chaosgen.api.routes.catalog_runs import refuse_other_kind

    refuse_other_kind(request["name"], "batch")
    return batch_templates.save({**request, "description": (description or "").strip() or None}, saved_by=operator,
                                content_id=content_id, architecture=filed, tags=tags,
                                hypothesis=(hypothesis or "").strip() or None, environment="host", source_profile=system,
                                source_template=source_template)


def _save_host_template(system: str, request: dict[str, Any], content_id: str, operator: str,
                        description: Optional[str], architecture: Optional[str] = None, tags: Optional[list[str]] = None,
                        hypothesis: Optional[str] = None) -> dict[str, Any]:
    """A checked Bare Metal scenario as a template: the same stages, faults, doses and seconds, without its units."""
    from chaosgen.evaluation.host_scenario import check_scenario
    from chaosgen.schemas.discovery import ArchitectureType
    from chaosgen.storage import fault_templates

    profile = _host_profile(system)
    result = check_scenario(profile, request, **_limits())
    if not result["valid"]:
        raise HTTPException(422, {"message": "Only a scenario that passes Check can be saved.", "checks": result["checks"]})
    if result["content_id"] != content_id:
        raise HTTPException(409, "The scenario changed since it was checked. Check it again.")
    if architecture is not None and architecture not in {a.value for a in ArchitectureType}:
        raise HTTPException(422, f"Unknown architecture {architecture!r}.")
    from chaosgen.api.routes.catalog_runs import refuse_other_kind

    refuse_other_kind(request["name"], "template")
    try:
        return fault_templates.save(request["name"], fault_templates.from_host_scenario(request), environment="host",
                                    saved_by=operator, gap_seconds=request.get("gap_seconds", 30),
                                    description=(description or "").strip() or None,
                                    hypothesis=(hypothesis or "").strip() or None,
                                    architecture=architecture or getattr(profile.architecture, "value", profile.architecture)
                                    or "unknown", tags=tags or [])
    except fault_templates.TemplateError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/telemetry/systems/{system}/template",
             summary="Save a checked Bare Metal scenario to the Catalog as a template, without its units (never queues it)")
def save_host_template(system: str, body: HostBatchRequest, lock: MutatingLockDep = None,
                       operator: OperatorDep = None, _: GatewaySecretDep = None) -> dict[str, Any]:
    record = _save_host_template(system, body.scenario.model_dump(), body.content_id, operator, body.description,
                                 body.architecture, body.tags, body.hypothesis)
    return {"saved": True, "name": record["name"]}


@router.post("/telemetry/systems/{system}/batch-template",
             summary="Save a checked Bare Metal batch to the Catalog (never queues it)")
def save_host_batch(system: str, body: HostBatchRequest, lock: MutatingLockDep = None,
                    operator: OperatorDep = None, _: GatewaySecretDep = None) -> dict[str, Any]:
    record = _save_batch(system, body.scenario.model_dump(), body.content_id, operator, body.description,
                         body.architecture, body.tags, body.hypothesis, body.source_template)
    return {"saved": True, "name": record["name"]}
