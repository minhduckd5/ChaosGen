"""Check a batch the way `terraform validate` + `plan` would: report every problem, inject nothing.

Each step goes through the same gate a direct run or Arm uses (selector, profile pin, target role,
readiness probes, success check), on a copy, so a batch that passes here is not refused at Arm for
a reason the check skipped. The batch rules on top: one fault per step, bounded duration and
parameters, a real actuator, an abort condition, different services inside a parallel stage, and
a bounded total time.
"""

from __future__ import annotations

import math
import re
from typing import Any, Callable, Optional

from pydantic import ValidationError

from chaosgen.config.settings import BatchSettings
from chaosgen.schemas.batch import ChaosBatch, batch_content_id
from chaosgen.schemas.faults import ChaosExperiment, FaultType, unsupported_dose_reason

MAX_STEP_SECONDS = 120  # the orchestrator waits at most this long, then verifies and cleans up
MAX_BATCH_SECONDS = BatchSettings().max_batch_seconds  # the default; settings.batch may change it
_DURATION = re.compile(r"^([1-9][0-9]{0,2})([sm])$")
_KIND = {FaultType.PROCESS_KILL: "PodChaos", FaultType.SERVICE_FAILURE: "PodChaos", FaultType.POD_FAILURE: "PodChaos",
         FaultType.NETWORK_LATENCY: "NetworkChaos", FaultType.PACKET_LOSS: "NetworkChaos",
         FaultType.PACKET_CORRUPT: "NetworkChaos", FaultType.PACKET_DUPLICATE: "NetworkChaos",
         FaultType.BANDWIDTH_LIMIT: "NetworkChaos", FaultType.NETWORK_PARTITION: "NetworkChaos",
         FaultType.CONTAINER_KILL: "PodChaos", FaultType.RESOURCE_EXHAUSTION: "StressChaos"}
_MEMORY = re.compile(r"^([1-9][0-9]{0,4})(Mi|Gi)$")
# the parameter each fault cannot run without
_REQUIRED = {FaultType.NETWORK_LATENCY: ("latency", "latency is required (for example 100ms)"),
             FaultType.PACKET_LOSS: ("loss_percentage", "loss_percentage is required"),
             FaultType.PACKET_CORRUPT: ("corrupt_percentage", "corrupt_percentage is required"),
             FaultType.PACKET_DUPLICATE: ("duplicate_percentage", "duplicate_percentage is required"),
             FaultType.BANDWIDTH_LIMIT: ("rate", "rate is required (for example 1mbps)"),
             FaultType.NETWORK_PARTITION: ("partition_target", "partition_target is required: the service to cut off"),
             FaultType.CONTAINER_KILL: ("container_names", "container_names is required")}
_NO_ACTUATOR = {FaultType.NODE_FAILURE: "node failure has no node actuator; it would only kill pods"}

Gate = Callable[[ChaosExperiment], Optional[str]]
Blast = Callable[[ChaosExperiment], Any]
# (namespace, workload) -> its container names, or None when they cannot be read
Containers = Callable[[str, str], Optional[list[str]]]


def _seconds(duration: str) -> Optional[int]:
    match = _DURATION.fullmatch(str(duration or "").strip())
    return int(match.group(1)) * (60 if match.group(2) == "m" else 1) if match else None


def _params(fault: Any) -> dict[str, Any]:
    keys = ("latency", "jitter", "loss_percentage", "corrupt_percentage", "duplicate_percentage", "rate",
            "cpu_percent", "cpu_cores", "memory_bytes", "signal", "partition_target", "direction", "container_names",
            "repeat_every")
    return {key: getattr(fault, key) for key in keys if getattr(fault, key, None) is not None}


def _ms(value: Any) -> int:
    return int(str(value)[:-2]) if str(value or "").endswith("ms") and str(value)[:-2].isdigit() else 0


def _limit_problem(fault: Any, limits: BatchSettings) -> Optional[str]:
    """The operator's per-fault ceilings (Settings, Batches), on top of the fixed schema bounds."""
    latency = _ms(getattr(fault, "latency", None)) + _ms(getattr(fault, "jitter", None))
    if fault.fault_type == FaultType.NETWORK_LATENCY and latency > limits.max_latency_ms:
        return f"latency plus jitter {latency}ms is over the {limits.max_latency_ms}ms limit (Settings, Batches)"
    loss = getattr(fault, "loss_percentage", None)
    if loss is not None and loss > limits.max_loss_percent:
        return f"loss {loss:g}% is over the {limits.max_loss_percent}% limit (Settings, Batches)"
    cpu = getattr(fault, "cpu_percent", None)
    if cpu is not None and cpu > limits.max_cpu_percent:
        return f"CPU {cpu}% is over the {limits.max_cpu_percent}% limit (Settings, Batches)"
    return None


KILLS = (FaultType.PROCESS_KILL, FaultType.CONTAINER_KILL)
MIN_REPEAT_SECONDS = 5  # a replacement pod needs a few seconds to be scheduled before it can be killed again
MAX_KILLS = 12


def kill_plan(fault: Any, seconds: Optional[int]) -> Optional[str]:
    """How a kill behaves over its window, for the plan: Chaos Mesh kills once and never again on its own."""
    if fault.fault_type not in KILLS or seconds is None:
        return None
    what = "pod" if fault.fault_type == FaultType.PROCESS_KILL else "container"
    every = _seconds(getattr(fault, "repeat_every", None) or "")
    if not every:
        return f"one {what} kill at the start, then {seconds}s of watching"
    kills = 1 + (seconds - 1) // every
    return f"{kills} {what} kills, every {every}s over {seconds}s"


def _repeat_problem(fault: Any, seconds: Optional[int]) -> Optional[str]:
    every_text = getattr(fault, "repeat_every", None)
    if not every_text:
        return None
    if fault.fault_type not in KILLS:
        return ("repeat_every is for pod and container kill; pod failure already keeps the pod down for the "
                "whole duration")
    every = _seconds(every_text)
    if every is None or seconds is None:
        return f"repeat_every {every_text!r} must look like 10s"
    if every < MIN_REPEAT_SECONDS:
        return f"repeat every {every}s is too often; at least {MIN_REPEAT_SECONDS}s, so a replacement can start"
    if every >= seconds:
        return f"repeat every {every}s never repeats inside a {seconds}s window"
    if 1 + (seconds - 1) // every > MAX_KILLS:
        return f"{1 + (seconds - 1) // every} kills is over the limit of {MAX_KILLS}; repeat less often"
    return None


def _param_problem(fault: Any, limits: BatchSettings) -> Optional[str]:
    max_memory_mib = limits.max_memory_mib
    from chaosgen.schemas.batch import FaultParams

    dose = unsupported_dose_reason(fault)
    if dose:
        return dose
    # memory has its own format and limit check below, with a clearer message than the pattern's
    bounded = {key: getattr(fault, key) for key in FaultParams.model_fields
               if key != "memory_bytes" and getattr(fault, key, None) is not None}
    try:
        FaultParams.model_validate(bounded)
    except ValidationError as exc:
        return "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
    kind = fault.fault_type
    if kind in _REQUIRED and getattr(fault, _REQUIRED[kind][0], None) in (None, "", []):
        return _REQUIRED[kind][1]
    memory = getattr(fault, "memory_bytes", None)
    if memory:
        match = _MEMORY.fullmatch(str(memory).strip())
        if not match:
            return f"memory {memory!r} must look like 256Mi or 1Gi"
        mib = int(match.group(1)) * (1024 if match.group(2) == "Gi" else 1)
        if mib > max_memory_mib:
            return f"memory {memory} is over the {max_memory_mib}Mi limit (Settings, Batches)"
    limit = _limit_problem(fault, limits)
    if limit:
        return limit
    if kind == FaultType.RESOURCE_EXHAUSTION and not any(
            getattr(fault, key, None) is not None for key in ("cpu_percent", "cpu_cores", "memory_bytes")):
        return "a CPU or memory dose is required"
    return None


def _check_partition(step: ChaosExperiment, fault: Any, where: str, gate: Gate, blast: Blast, add) -> None:
    """The far side of a partition loses traffic too, so it must be a target that could be faulted itself."""
    other = fault.partition_target
    if other == step.target.name:
        add(where, "partition_target", False, "a service cannot be partitioned from itself")
        return
    peer = step.model_copy(deep=True)
    peer.target.name, peer.target.selector = other, None
    try:
        blast(peer)
        blocked = gate(peer)
    except ValueError as exc:
        blocked = str(exc)
    except Exception as exc:
        blocked = f"gate could not run: {type(exc).__name__}: {exc}"
    add(where, "partition_target", blocked is None,
        f"{other} is ready and not protected" if blocked is None else f"{other}: {blocked}")


def _check_containers(step: ChaosExperiment, fault: Any, where: str, containers: Optional[Containers], add) -> None:
    namespace = step.target.namespace or "default"
    known = containers(namespace, step.target.name) if containers else None
    if known is None:
        add(where, "containers", False, f"the containers of {namespace}/{step.target.name} could not be read")
        return
    missing = [name for name in fault.container_names if name not in known]
    add(where, "containers", not missing,
        f"{', '.join(missing)} not in {step.target.name} (it has {', '.join(known) or 'none'})" if missing
        else ", ".join(fault.container_names))


MIN_CALLS = 4  # live: 4 calls showed 100 ms clearly, 2 did not; the effect needs 2 raised 15 s readings
# what each fault does to the calls that cross it: (share of calls hit, what the effect needs to show).
# Latency and a bandwidth cap reach every call; loss, corruption and duplication only their percentage.
# MIN_CALLS was measured on latency only; for the others it is the same floor, not a calibrated one.
# A partition is left out: its verdict comes from Chaos Mesh confirming it on both sides, not from traffic.
_CALL_EFFECT = {FaultType.NETWORK_LATENCY: (None, "the delay"),
                FaultType.BANDWIDTH_LIMIT: (None, "the limit"),
                FaultType.PACKET_LOSS: ("loss_percentage", "the lost packets"),
                FaultType.PACKET_CORRUPT: ("corrupt_percentage", "the corrupted packets"),
                FaultType.PACKET_DUPLICATE: ("duplicate_percentage", "the duplicated packets")}


def _check_call_traffic(name: str, fault: Any, seconds: int, where: str,
                        call_rate: Callable[[str], Optional[float]], add) -> None:
    """A network fault is seen in the calls that cross it, so it needs enough of them inside the fault window."""
    kind = FaultType(fault.fault_type)
    share_key, effect = _CALL_EFFECT[kind]
    share = 1.0 if share_key is None else float(getattr(fault, share_key, None) or 0) / 100
    try:
        rate = call_rate(name)
    except Exception as exc:
        add(where, "call_traffic", True, f"call rate to {name} could not be read ({type(exc).__name__}); "
            f"{effect} may not be measurable", warn=True)
        return
    if rate is None:
        reason = (f"so the delay shows only in the observer's own scrape time of {name}, "
                  f"which needs the observer to scrape {name}'s pods"
                  if kind == FaultType.NETWORK_LATENCY else
                  f"so this check cannot tell whether its traffic is enough to show {effect}")
        add(where, "call_traffic", True, f"no caller records calls to {name}, {reason}", warn=True)
        return
    calls = rate * seconds
    hit = calls * share
    enough = hit >= MIN_CALLS
    about, digits = ("about", ".0f") if enough else ("only about", ".1f")
    window = f"in {seconds}s ({rate * 60:.1f}/min)"
    counted = (f"{about} {calls:{digits}} calls to {name} {window}" if share == 1.0 else
               f"about {calls:.0f} calls to {name} {window}, {about} {hit:{digits}} of them hit at {share * 100:g}%")
    if enough:
        add(where, "call_traffic", True, counted)
        return
    needed = MIN_CALLS / (rate * share) if rate > 0 and share > 0 else math.inf
    advice = (f"; use at least {min(MAX_STEP_SECONDS, 15 * math.ceil(needed / 15))}s" if needed <= MAX_STEP_SECONDS
              else f"; even {MAX_STEP_SECONDS}s is too short, pick a busier target"
              + ("" if share == 1.0 else " or a higher percentage"))
    add(where, "call_traffic", True, f"{counted}, too few to show {effect}{advice}", warn=True)


def _check_step(step: ChaosExperiment, where: str, gate: Gate, blast: Blast, add,
                gated: Optional[list], limits: BatchSettings,
                containers: Optional[Containers] = None,
                translate: Optional[Callable[[ChaosExperiment], Any]] = None,
                call_rate: Optional[Callable[[str], Optional[float]]] = None) -> tuple[Optional[int], dict]:
    planned = {"name": step.name, "target": f"{step.target.namespace or 'default'}/{step.target.name}"}
    if len(step.faults) != 1:
        add(where, "single_fault", False, f"a step has exactly one fault, this one has {len(step.faults)}")
        return None, planned
    fault = step.faults[0]
    kind = FaultType(fault.fault_type)
    planned.update(fault=kind.value, kind=_KIND.get(kind), params=_params(fault))

    seconds = _seconds(fault.duration)
    if seconds is None:
        add(where, "duration", False, f"duration {fault.duration!r} must look like 30s or 2m")
    elif seconds > MAX_STEP_SECONDS:
        add(where, "duration", False, f"{seconds}s is over the {MAX_STEP_SECONDS}s limit of one step")
    else:
        add(where, "duration", True, f"{seconds}s")
    planned["duration_seconds"] = seconds
    if kill_plan(fault, seconds):
        planned["kill_plan"] = kill_plan(fault, seconds)

    if kind in _NO_ACTUATOR:
        add(where, "actuator", False, _NO_ACTUATOR[kind])
    else:
        refused = None
        try:
            plans = translate(step.model_copy(deep=True)) if translate is not None else []  # plans only, as Arm will
            if any(getattr(plan, "action", None) == "delete_pod" for plan in plans):
                planned["kind"] = "Pod delete"  # the delete_pod backend deletes the pod itself, without Chaos Mesh
        except ValueError as exc:
            refused = str(exc)
        except Exception as exc:  # a planner that crashes must read as a failed check, not a pass
            refused = f"could not be planned: {type(exc).__name__}: {exc}"
        add(where, "actuator", refused is None,
            (f"Chaos Mesh {planned['kind']}" if planned["kind"] == _KIND[kind] else planned["kind"])
            if refused is None else f"{refused} (Settings, Inject backend)")
    problem = _param_problem(fault, limits) or _repeat_problem(fault, seconds)
    add(where, "params", problem is None, problem or "within bounds")
    if problem is None and kind == FaultType.NETWORK_PARTITION:
        _check_partition(step, fault, where, gate, blast, add)
    if problem is None and kind == FaultType.CONTAINER_KILL:
        _check_containers(step, fault, where, containers, add)
    if kind in _CALL_EFFECT and problem is None and seconds is not None and call_rate is not None:
        _check_call_traffic(step.target.name, fault, seconds, where, call_rate, add)

    try:
        blast(step)
        add(where, "blast_radius", True, "namespace and service are not protected")
    except ValueError as exc:
        add(where, "blast_radius", False, str(exc))

    copy = step.model_copy(deep=True)  # the gate fills namespace and success check in place
    if gated is not None:
        gated.append(copy)
    try:
        blocked = gate(copy)
    except Exception as exc:  # a probe that crashes must read as a failed check, not a pass
        blocked = f"gate could not run: {type(exc).__name__}: {exc}"
    add(where, "gate", blocked is None, blocked or "target ready, role set, success check can fail")
    abort = (copy.steady_state_check or {}).get("abort_if") if blocked is None else None
    if blocked is None:
        add(where, "abort_if", bool(abort),
            "abort condition set" if abort else "no abort condition: save this target's setup in the Catalog again to add one")
    return seconds, planned


def check_batch(payload: Any, *, gate: Gate, blast: Blast, gated: Optional[list] = None,
                limits: Optional[BatchSettings] = None, containers: Optional[Containers] = None,
                translate: Optional[Callable[[ChaosExperiment], Any]] = None,
                call_rate: Optional[Callable[[str], Optional[float]]] = None) -> dict[str, Any]:
    """``gated`` receives each step as the gate left it (effective success check), in plan order.
    ``limits`` are the operator's settings.batch; the defaults apply when there are none."""
    limits = limits or BatchSettings()
    checks: list[dict[str, Any]] = []

    def add(where: str, check: str, ok: bool, detail: str, *, warn: bool = False) -> None:
        checks.append({"where": where, "check": check, "status": "warn" if warn else ("pass" if ok else "fail"),
                       "detail": detail})

    try:
        batch = ChaosBatch.model_validate(payload)
    except ValidationError as exc:
        for error in exc.errors():
            add(".".join(map(str, error["loc"])) or "batch", "schema", False, error["msg"])
        return {"valid": False, "content_id": None, "checks": checks, "plan": [], "estimated_seconds": None}

    plan, clock, complete = [], 0, True
    for number, stage in enumerate(batch.stages, 1):
        mode = "parallel" if len(stage.steps) > 1 else "chain"
        steps, longest = [], 0
        for position, step in enumerate(stage.steps, 1):
            seconds, planned = _check_step(step, f"stage {number} step {position}", gate, blast, add, gated, limits,
                                         containers, translate, call_rate)
            steps.append(planned)
            complete = complete and seconds is not None
            longest = max(longest, seconds or 0)
        if mode == "parallel":
            add(f"stage {number}", "parallel_limit", len(stage.steps) <= limits.max_parallel_faults,
                f"{len(stage.steps)} faults at once" if len(stage.steps) <= limits.max_parallel_faults
                else f"{len(stage.steps)} faults at once is over the limit of {limits.max_parallel_faults} (Settings, Batches)")
            touched = [(s.target.namespace or "default", name) for s in stage.steps
                       for name in [s.target.name, *[getattr(f, "partition_target", None) for f in s.faults]] if name]
            targets = set(touched)
            add(f"stage {number}", "distinct_services", len(targets) == len(touched),
                f"{len(targets)} different services" if len(targets) == len(touched)
                else "two steps hit the same service, so their effects cannot be told apart")
        plan.append({"stage": number, "mode": mode, "starts_at_seconds": clock, "steps": steps})
        clock += longest + (batch.gap_seconds if number < len(batch.stages) else 0)

    if len(batch.stages) > limits.max_stages:
        add("batch", "stages", False, f"{len(batch.stages)} stages is over the limit of {limits.max_stages} (Settings, Batches)")
    if complete:
        cap = limits.max_batch_seconds
        add("batch", "total_time", clock <= cap,
            f"about {clock}s including {batch.gap_seconds}s gaps" if clock <= cap
            else f"about {clock}s is over the {cap}s batch limit (Settings, Batches)")
    valid = all(c["status"] != "fail" for c in checks)
    return {"valid": valid, "content_id": batch_content_id(batch) if valid else None,
            "checks": checks, "plan": plan, "estimated_seconds": clock if complete else None}
