"""Dry-run plan for one fault on a Bare Metal profile unit (docs/adr-bare-metal-fault-executor.md, step 1).

Nothing here connects to a host. The plan names the exact SSH target and the closed ``aio-fault`` call the
executor would send; the host wrapper re-checks every value against its own allow list.
"""
from __future__ import annotations

import re
import uuid
from typing import Any

WRAPPER = "/usr/local/sbin/aio-fault"
FAULTS = ("cpu", "memory", "kill", "stop", "latency", "loss", "partition", "db_block", "db_pause", "db_stop", "heap",
          "load", "load_ramp")
# Faults AIO runs itself instead of the host wrapper (lab/load_generator.py); they never touch the host's services.
LOCAL_FAULTS = ("load", "load_ramp")
LOCAL_WRAPPER = ["chaosgen", "local", "load"]
# (unit, low, high) of the dose; None means the fault takes no dose and the wrapper gets 0.
DOSES: dict[str, tuple[str, int, int] | None] = {
    "cpu": ("% of one core", 1, 100), "memory": ("MiB", 16, 4096), "latency": ("ms", 1, 5000),
    "loss": ("% of packets", 1, 100), "partition": ("direction (1 one-way, 2 both)", 1, 2),
    "kill": None, "stop": None, "db_block": None, "db_pause": None, "db_stop": None,
    # the JVM's new -Xmx: a smaller limit is the harsher dose (Track A: 36 MiB held the heap full after every GC)
    "heap": ("MiB heap limit (-Xmx)", 16, 4096),
    # requests per second at the peak; the profile's load.max_rps caps it again
    "load": ("requests per second", 1, 200), "load_ramp": ("requests per second at the peak", 1, 200),
}
# How the host ends the fault if AIO disappears mid-run (ADR section 2).
EXPIRY = {"cpu": "RuntimeMaxSec on the stress unit", "memory": "RuntimeMaxSec on the stress unit",
          "kill": "none needed: the service's own Restart= policy", "stop": "restart timer armed before the stop",
          "latency": "qdisc removal timer armed before the change",
          "loss": "qdisc removal timer armed before the change",
          "partition": "qdisc removal timer(s) armed before the change",
          "db_block": "qdisc removal timer armed before the change",
          "db_pause": "resume timer (SIGCONT) armed before the pause",
          "db_stop": "restart timer armed before the stop",
          "heap": "restore timer armed before the change: removes the runtime drop-in and restarts the service",
          "load": "the generator runs inside AIO and stops itself at the planned end; AIO stopping ends it too",
          "load_ramp": "the generator runs inside AIO and stops itself at the planned end; AIO stopping ends it too"}
_SERVICE = re.compile(r"^[A-Za-z0-9@._-]{1,120}\.service$")
_HOST = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$")
_USER = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")


def plan_host_fault(profile: Any, unit: str, fault: str, dose: int, seconds: int) -> dict[str, Any]:
    """``profile`` is a saved HostConnectProfile. Returns checks and, when every check passes, the plan."""
    checks: list[dict[str, str]] = []

    def add(check: str, ok: bool, detail: str) -> bool:
        checks.append({"check": check, "status": "pass" if ok else "fail", "detail": detail})
        return ok

    telemetry = profile.telemetry
    row = next((u for u in telemetry.units if u.name == unit), None)
    if not add("unit", row is not None, f"unit {unit!r}" + ("" if row else " is not in this profile")):
        return {"valid": False, "checks": checks, "plan": None}
    add("role", row.role == "target",
        "target" if row.role == "target" else f"{unit} is protected; faults can never select it")
    add("fault", fault in FAULTS and fault in row.allowed_faults,
        f"{fault} is allowed on {unit}" if fault in row.allowed_faults
        else f"{fault} is not in {unit}'s allowed faults ({', '.join(row.allowed_faults) or 'none'})")
    add("service", bool(_SERVICE.match(row.service)),
        row.service if _SERVICE.match(row.service) else "set the systemd service, e.g. petclinic.service")
    add("ssh_host", bool(_HOST.match(row.ssh_host)), row.ssh_host or "set the host this unit runs on")
    add("ssh_user", bool(_USER.match(profile.user or "")),
        profile.user or "set the profile's SSH user (the host's aio-chaos account)")
    rule = DOSES.get(fault)
    if rule is None:
        add("dose", dose == 0, "takes no dose" if dose == 0 else f"{fault} takes no dose; send 0")
    else:
        what, low, high = rule
        if fault in LOCAL_FAULTS:
            high = min(high, telemetry.load.max_rps)
        add("dose", low <= dose <= high, f"{dose} {what}" + ("" if low <= dose <= high else f" is outside {low}-{high}"
                                                             + (" (the profile's load limit)" if fault in LOCAL_FAULTS else "")))
    cap = telemetry.max_fault_seconds
    add("duration", 10 <= seconds <= cap,
        f"{seconds}s" + ("" if 10 <= seconds <= cap else f" is outside 10-{cap}s (the profile's fault limit)"))
    valid = all(c["status"] == "pass" for c in checks)
    if not valid:
        return {"valid": False, "checks": checks, "plan": None}
    run_id = uuid.uuid4().hex[:16]
    local = fault in LOCAL_FAULTS
    wrapper = LOCAL_WRAPPER if local else ["sudo", "-n", WRAPPER]
    return {"valid": True, "checks": checks, "plan": {
        "run_id": run_id, "unit": unit, "fault": fault, "dose": dose, "seconds": seconds,
        "dose_unit": rule[0] if rule else None, "expiry": EXPIRY[fault],
        "ssh": {"host": row.ssh_host, "user": profile.user, "port": profile.port, "jump_hosts": list(profile.jump_hosts)},
        "wrapper_argv": [*wrapper, "arm", fault, row.service, str(dose), str(seconds), run_id],
        "revert_argv": [*wrapper, "revert", run_id],
        **({"executor": "local", "load": {"remote_port": telemetry.load.remote_port, "paths": list(telemetry.load.paths),
                                          "timeout_seconds": telemetry.load.timeout_seconds}} if local else {}),
        "executes": False,  # step 1: dry run only; no executor is wired
    }}
