"""Dry-run plan for one fault on a Bare Metal profile unit (docs/adr-bare-metal-fault-executor.md, step 1).

Nothing here connects to a host. The plan names the exact SSH target and the closed ``aio-fault`` call the
executor would send; the host wrapper re-checks every value against its own allow list.
"""
from __future__ import annotations

import re
import uuid
from typing import Any, Callable

WRAPPER = "/usr/local/sbin/aio-fault"
FAULTS = ("cpu", "memory", "kill", "stop", "latency", "loss", "partition", "db_block", "db_pause", "db_stop", "heap",
          "load", "load_ramp", "vm_stop")
# Faults AIO runs itself instead of the host wrapper: load (lab/load_generator.py) never touches the host, so it may
# share a scenario stage with a fault on that host; a VM power fault (lab/vm_power.py) takes the whole host down.
LOAD_FAULTS = ("load", "load_ramp")
POWER_FAULTS = ("vm_stop",)
LOCAL_FAULTS = LOAD_FAULTS + POWER_FAULTS
LOCAL_WRAPPER = ["chaosgen", "local", "load"]
POWER_WRAPPER = ["chaosgen", "local", "power"]
_TOKEN_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}@[A-Za-z0-9._-]{1,32}![A-Za-z0-9._-]{1,64}$")
_NODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,62}$")
_API_URL = re.compile(r"^https://[A-Za-z0-9.-]{1,253}(:[0-9]{1,5})?/?$")
# (unit, low, high) of the dose; None means the fault takes no dose and the wrapper gets 0.
DOSES: dict[str, tuple[str, int, int] | None] = {
    "cpu": ("% of one core", 1, 100), "memory": ("MiB", 16, 4096), "latency": ("ms", 1, 5000),
    "loss": ("% of packets", 1, 100), "partition": ("direction (1 one-way, 2 both)", 1, 2),
    "kill": None, "stop": None, "db_block": None, "db_pause": None, "db_stop": None, "vm_stop": None,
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
          "load_ramp": "the generator runs inside AIO and stops itself at the planned end; AIO stopping ends it too",
          "vm_stop": "a detached AIO watchdog, armed before the stop, starts the VM after the planned end plus a grace "
                     "period even if the AIO API dies; nothing on the stopped host can end it"}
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
    if fault in POWER_FAULTS:
        _power_checks(profile, row, add)
    cap = telemetry.max_fault_seconds
    add("duration", 10 <= seconds <= cap,
        f"{seconds}s" + ("" if 10 <= seconds <= cap else f" is outside 10-{cap}s (the profile's fault limit)"))
    valid = all(c["status"] == "pass" for c in checks)
    if not valid:
        return {"valid": False, "checks": checks, "plan": None}
    run_id = uuid.uuid4().hex[:16]
    local = fault in LOCAL_FAULTS
    wrapper = POWER_WRAPPER if fault in POWER_FAULTS else LOCAL_WRAPPER if local else ["sudo", "-n", WRAPPER]
    return {"valid": True, "checks": checks, "plan": {
        "run_id": run_id, "unit": unit, "fault": fault, "dose": dose, "seconds": seconds,
        "dose_unit": rule[0] if rule else None, "expiry": EXPIRY[fault],
        "ssh": {"host": row.ssh_host, "user": profile.user, "port": profile.port, "jump_hosts": list(profile.jump_hosts)},
        "wrapper_argv": [*wrapper, "arm", fault, row.service, str(dose), str(seconds), run_id],
        "revert_argv": [*wrapper, "revert", run_id],
        **({"executor": "local", "shares_host": True,
            "load": {"remote_port": telemetry.load.remote_port, "paths": list(telemetry.load.paths),
                     "timeout_seconds": telemetry.load.timeout_seconds,
                     "clients": telemetry.load.clients if telemetry.load.client_header else 1,
                     "client_header": telemetry.load.client_header}} if fault in LOAD_FAULTS else {}),
        **({"executor": "local", "affects": sorted(u.name for u in telemetry.units if u.ssh_host == row.ssh_host),
            "power": {"api_url": telemetry.proxmox.api_url.rstrip("/"), "node": telemetry.proxmox.node,
                      "token_id": telemetry.proxmox.token_id, "verify_tls": telemetry.proxmox.verify_tls,
                      "vmid": telemetry.proxmox.vmids[row.ssh_host]}} if fault in POWER_FAULTS else {}),
        "executes": False,  # step 1: dry run only; no executor is wired
    }}


def _power_checks(profile: Any, row: Any, add: Callable[[str, bool, str], bool]) -> None:
    """A VM stop takes every unit on the host down, so all of them must be targets, and the host must map to a VM."""
    px = profile.telemetry.proxmox
    add("proxmox", bool(_API_URL.match(px.api_url) and _NODE.match(px.node) and _TOKEN_ID.match(px.token_id)),
        f"{px.api_url} node {px.node}, token {px.token_id}" if _API_URL.match(px.api_url) and _NODE.match(px.node)
        and _TOKEN_ID.match(px.token_id) else "set the profile's Proxmox API URL (https), node and token id (user@realm!name)")
    vmid = px.vmids.get(row.ssh_host)
    add("vm", vmid is not None, f"{row.ssh_host} is VM {vmid}" if vmid is not None
        else f"{row.ssh_host} has no VM id in the profile's Proxmox map")
    sharing = [u for u in profile.telemetry.units if u.ssh_host == row.ssh_host]
    protected = [u.name for u in sharing if u.role != "target"]
    add("whole host", not protected, f"stops {', '.join(u.name for u in sharing)} together" if not protected
        else f"{', '.join(protected)} on {row.ssh_host} is protected; a VM stop would take it down too")
