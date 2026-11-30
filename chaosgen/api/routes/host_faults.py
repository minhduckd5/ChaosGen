"""Bare Metal fault queue (docs/adr-bare-metal-fault-executor.md, step 3b): Send to queue, Arm, Halt.

Send to queue is the operator's approval of one re-planned fault, bound to its hash. Arm re-plans against the
saved profile and runs only if nothing changed. One host fault runs at a time; Halt reverts it within a second.
"""
from __future__ import annotations

import threading
import time
from typing import Any

from fastapi import APIRouter, HTTPException

from chaosgen.api.deps import GatewaySecretDep, MutatingLockDep, OperatorDep
from chaosgen.api.routes.telemetry import HostFaultRequest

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
    again = plan_host_fault(saved, **row["request"])
    if not again["valid"] or q.plan_hash(again["plan"]) != row["approved_hash"]:
        raise HTTPException(409, "The profile changed since this fault was queued. Send it to the queue again.")
    with _ACTIVE_LOCK:
        if _ACTIVE:
            raise HTTPException(409, "Another Bare Metal fault is running.")
        halt = _ACTIVE[run_id] = threading.Event()
    q.update(run_id, state="running", armed_by=operator, armed_at=int(time.time()))
    _audit("approved", operator, run_id, row["profile_id"], f"armed by {operator}")
    threading.Thread(target=_run, args=(row, saved, operator, halt), name=f"host-fault-{run_id}", daemon=True).start()
    return {"run_id": run_id, "state": "running"}


@router.post("/host-faults/{run_id}/halt", summary="Revert the running Bare Metal fault now")
def halt_host_fault(run_id: str, operator: OperatorDep = None, _: GatewaySecretDep = None) -> dict[str, Any]:
    halt = _ACTIVE.get(run_id)
    if halt is None:
        raise HTTPException(409, "That fault is not running.")
    halt.set()
    return {"run_id": run_id, "halt": "requested"}


def _run(row: dict[str, Any], saved: Any, operator: str, halt: threading.Event) -> None:
    from chaosgen.api.routes.telemetry import _held, _saved_system, _tunnel_config
    from chaosgen.config.paths import CONFIG_DIR
    from chaosgen.ingestion import host_evidence
    from chaosgen.lab import host_fault_executor as hx
    from chaosgen.storage import host_fault_queue as q
    from chaosgen.storage.audit import AuditStore

    plan, run_id = row["plan"], row["plan"]["run_id"]
    try:
        profile, _digest = _saved_system(row["profile_id"])
        transport = hx.SshTransport(plan["ssh"]["host"], plan["ssh"]["user"], plan["ssh"]["port"],
                                    plan["ssh"]["jump_hosts"], identity_file=saved.key_path)
        log_recovery = None
        if profile.access_logs and profile.log_source is not None:
            loki = host_evidence.connect_logs(profile)
            log_recovery = lambda start, stopped, end: host_evidence.clean_request_recovery(  # noqa: E731
                loki, profile, start, stopped, end)
        with _held(_tunnel_config(row["profile_id"])):
            receipt = hx.execute(plan, transport=transport,
                                 probe=hx.PrometheusProbe(host_evidence.connect(profile), profile, plan["unit"]),
                                 audit=AuditStore(), actor=operator, profile_id=row["profile_id"],
                                 approved_by=row["queued_by"],
                                 abort_error_percent=saved.telemetry.abort_error_percent, halted=halt.is_set,
                                 log_recovery=log_recovery)
        path = hx.save_receipt(receipt, CONFIG_DIR / "host_fault_receipts")
        q.update(run_id, state="done", outcome=receipt["outcome"], abort_reason=receipt["abort_reason"],
                 receipt=str(path), finished_at=int(time.time()))
    except Exception as exc:  # noqa: BLE001 - recorded on the row; the host's armed expiry still ends any fault
        q.update(run_id, state="done", outcome="failure", error=f"{type(exc).__name__}: {exc}",
                 finished_at=int(time.time()))
    finally:
        with _ACTIVE_LOCK:
            _ACTIVE.pop(run_id, None)
