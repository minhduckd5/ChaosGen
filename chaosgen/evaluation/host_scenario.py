"""Multi-step Bare Metal scenario: stages run one after another, the faults inside a stage run together.

Every step is planned by host_fault_plan.plan_host_fault, so it keeps that module's checks; the scenario adds the rules
that only exist across steps. Nothing here connects to a host.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from chaosgen.evaluation.host_fault_plan import plan_host_fault

MAX_SCENARIO_SECONDS = 1800  # stages + gaps; the recovery watch after each step comes on top


def check_scenario(profile: Any, request: dict[str, Any], max_parallel: int = 3, max_stages: int = 10) -> dict[str, Any]:
    """``request`` = {name, gap_seconds, stages: [{steps: [{unit, fault, dose, seconds}]}]}. ``max_parallel`` and
    ``max_stages`` are Settings, Batches: the same limits as a Kubernetes batch.
    Returns checks and, when all pass, the plan: {run_id, name, gap_seconds, stages: [{steps: [step plan]}]}."""
    checks: list[dict[str, str]] = []

    def add(where: str, check: str, ok: bool, detail: str) -> bool:
        checks.append({"where": where, "check": check, "status": "pass" if ok else "fail", "detail": detail})
        return ok

    stages = request.get("stages") or []
    add("scenario", "name", bool(str(request.get("name") or "").strip()), str(request.get("name") or "") or "give it a name")
    add("scenario", "stages", 1 <= len(stages) <= max_stages, f"{len(stages)} stage(s), at most {max_stages} (Settings, Batches)")
    planned: list[dict[str, Any]] = []
    total = 0
    for s, stage in enumerate(stages, 1):
        steps = stage.get("steps") or []
        add(f"stage {s}", "parallel", 1 <= len(steps) <= max_parallel,
            f"{len(steps)} fault(s) together, at most {max_parallel} (Settings, Batches)")
        plans = []
        for i, step in enumerate(steps, 1):
            result = plan_host_fault(profile, step.get("unit", ""), step.get("fault", ""), int(step.get("dose", 0)),
                                     int(step.get("seconds", 0)))
            for c in result["checks"]:
                if c["status"] != "pass":
                    add(f"stage {s} step {i}", c["check"], False, c["detail"])
            if result["valid"]:
                plans.append(result["plan"])
            else:
                add(f"stage {s} step {i}", "plan", False, f"{step.get('fault')} on {step.get('unit')} does not plan")
        # Load runs in AIO, not in the host wrapper, so it may share a stage with a fault on the host it loads.
        hosts = [p["ssh"]["host"] for p in plans if p.get("executor") != "local"]
        add(f"stage {s}", "one fault per host", len(hosts) == len(set(hosts)),
            "faults run on different hosts" if len(hosts) == len(set(hosts)) else
            "two faults in one stage share a host; the host wrapper runs one fault per host at a time. Chain them instead")
        loads = sum(1 for p in plans if p.get("executor") == "local")
        if loads > 1:
            add(f"stage {s}", "one load per stage", False, f"{loads} load steps together; one load step sets the whole rate")
        total += max((p["seconds"] for p in plans), default=0)
        planned.append({"steps": plans})
    gap = int(request.get("gap_seconds", 30))
    add("scenario", "gap", 0 <= gap <= 300, f"{gap}s between stages")
    total += gap * max(0, len(stages) - 1)
    add("scenario", "length", total <= MAX_SCENARIO_SECONDS, f"about {total}s of faults and gaps, at most {MAX_SCENARIO_SECONDS}s")
    valid = all(c["status"] == "pass" for c in checks)
    plan = {"run_id": uuid.uuid4().hex[:16], "name": str(request.get("name")).strip(), "gap_seconds": gap,
            "stages": planned} if valid else None
    return {"valid": valid, "checks": checks, "plan": plan, "estimated_seconds": total if valid else None,
            "content_id": scenario_hash(plan) if plan else None}


def scenario_hash(plan: dict[str, Any]) -> str:
    """Hash of what will run, without any run id, so re-planning the same scenario compares equal."""
    from chaosgen.storage.host_fault_queue import plan_hash

    body = {"name": plan["name"], "gap_seconds": plan["gap_seconds"],
            "stages": [[plan_hash(step) for step in stage["steps"]] for stage in plan["stages"]]}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def step_ids(plan: dict[str, Any]) -> list[str]:
    return [step["run_id"] for stage in plan.get("stages", []) for step in stage["steps"]]


def scenario_units(plan: dict[str, Any]) -> list[str]:
    return sorted({step["unit"] for stage in plan.get("stages", []) for step in stage["steps"]})
