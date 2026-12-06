"""VM power fault (``vm_stop``): AIO hard-stops a Proxmox VM through the Proxmox API and starts it again on revert.

It speaks the host wrapper's verbs (identity, arm, revert), so host_fault_executor.execute runs it unchanged. Nothing on
a stopped host can end the fault, so the end is guarded twice:
  1. revert: the executor's normal revert (start, then wait until Proxmox reports the VM running), retried with backoff;
  2. a watchdog: a detached process, started *before* the stop, that starts the VM after the planned end plus a grace
     period if it is still stopped. It outlives the AIO API; it does not outlive the machine AIO runs on.

The API token should hold only VM.PowerMgmt and VM.Audit on the target VMs. Its secret reaches the watchdog through
the environment of the child process, never its command line, and is never written anywhere.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from chaosgen.lab.host_fault_executor import TransportError

WATCHDOG_GRACE_SECONDS = 60   # after the planned end, so the executor's own revert normally wins
START_WAIT_SECONDS = 90       # revert waits this long for Proxmox to report the VM running
TOKEN_ENV = "CHAOSGEN_PVE_TOKEN_SECRET"


@dataclass
class ProxmoxApi:
    api_url: str
    node: str
    token_id: str
    secret: str
    verify_tls: bool = True
    timeout: float = 15.0
    opener: Optional[Callable[..., Any]] = None

    def _call(self, method: str, path: str) -> Any:
        request = urllib.request.Request(f"{self.api_url}/api2/json/nodes/{self.node}/qemu/{path}", method=method,
                                         headers={"Authorization": f"PVEAPIToken={self.token_id}={self.secret}"})
        context = None if self.verify_tls else ssl._create_unverified_context()  # noqa: S323 - an explicit profile choice
        try:
            if self.opener is not None:
                return self.opener(request, self.timeout)
            with urllib.request.urlopen(request, timeout=self.timeout, context=context) as response:  # noqa: S310
                return json.loads(response.read() or b"{}").get("data")
        except urllib.error.HTTPError as exc:
            raise TransportError(f"Proxmox API {method} {path}: HTTP {exc.code}") from exc
        except (OSError, ValueError) as exc:
            raise TransportError(f"Proxmox API {method} {path}: {type(exc).__name__}") from exc

    def status(self, vmid: int) -> str:
        return str((self._call("GET", f"{vmid}/status/current") or {}).get("status") or "unknown")

    def stop(self, vmid: int) -> Any:
        return self._call("POST", f"{vmid}/status/stop")  # immediate power-off, like pulling the plug

    def start(self, vmid: int) -> Any:
        return self._call("POST", f"{vmid}/status/start")


def spawn_watchdog(power: dict[str, Any], secret: str, deadline: float, run_id: str, log_dir: Path) -> int:
    """Start the detached watchdog; returns its pid. Raises OSError when it cannot start (then nothing is armed)."""
    argv = [sys.executable, "-m", "chaosgen.lab.vm_power", "--api-url", power["api_url"], "--node", power["node"],
            "--token-id", power["token_id"], "--vmid", str(power["vmid"]), "--deadline", str(int(deadline)),
            "--run-id", run_id, "--log-dir", str(log_dir)] + ([] if power.get("verify_tls", True) else ["--insecure"])
    env = {**os.environ, TOKEN_ENV: secret}
    flags = 0
    if os.name == "nt":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS  # type: ignore[attr-defined]
    process = subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, creationflags=flags, start_new_session=os.name != "nt",
                               close_fds=True)
    return process.pid


@dataclass
class VmPowerTransport:
    """The executor's Transport for vm_stop plans."""

    api: ProxmoxApi
    vmid: int
    seconds_by_run: dict[str, int] = field(default_factory=dict)
    watchdog: Optional[Callable[[float, str], int]] = None
    clock: Callable[[], float] = time.time
    sleep: Callable[[float], None] = time.sleep

    def call(self, remote: list[str]) -> dict[str, Any]:
        verb, args = remote[3], remote[4:]
        if verb == "identity":
            return {"vmid": self.vmid, "status": self.api.status(self.vmid)}
        if verb == "arm":
            return self._arm(*args)
        if verb == "revert":
            return self._revert(args[0])
        return {"refused": f"unknown verb {verb}"}

    def _arm(self, fault: str, service: str, dose: str, seconds: str, run_id: str) -> dict[str, Any]:
        if self.api.status(self.vmid) != "running":
            return {"refused": f"VM {self.vmid} is not running"}
        deadline = self.clock() + int(seconds) + WATCHDOG_GRACE_SECONDS
        try:
            pid = self.watchdog(deadline, run_id) if self.watchdog else None
        except OSError as exc:
            return {"refused": f"watchdog did not start ({type(exc).__name__}); nothing was stopped"}
        self.api.stop(self.vmid)
        return {"armed": True, "expiry": int(deadline), "expiry_kind": "AIO watchdog starts the VM", "watchdog_pid": pid,
                "vmid": self.vmid, "service": service}

    def _revert(self, run_id: str) -> dict[str, Any]:
        if self.api.status(self.vmid) != "running":
            self.api.start(self.vmid)
        waited, until = 0.0, self.clock() + START_WAIT_SECONDS
        while self.clock() < until:
            if self.api.status(self.vmid) == "running":
                return {"reverted": True, "vmid": self.vmid, "status": "running", "waited_s": round(waited)}
            self.sleep(3)
            waited += 3
        return {"error": f"VM {self.vmid} not running {START_WAIT_SECONDS}s after start"}


def transport_for(plan: dict[str, Any], secret: Optional[str], log_dir: Path) -> VmPowerTransport:
    if not secret:
        raise TransportError("no Proxmox API token secret saved for this profile (PUT .../proxmox-token)")
    power = plan["power"]
    api = ProxmoxApi(power["api_url"], power["node"], power["token_id"], secret, power.get("verify_tls", True))
    return VmPowerTransport(api, int(power["vmid"]),
                            watchdog=lambda deadline, run_id: spawn_watchdog(power, secret, deadline, run_id, log_dir))


def watchdog_main(argv: Optional[list[str]] = None, *, api: Optional[ProxmoxApi] = None,
                  clock: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """Sleep until the deadline, then start the VM if it is still stopped. Writes one JSON line per action."""
    parser = argparse.ArgumentParser(description="AIO VM power watchdog")
    for name in ("--api-url", "--node", "--token-id", "--vmid", "--deadline", "--run-id", "--log-dir"):
        parser.add_argument(name, required=True)
    parser.add_argument("--insecure", action="store_true")
    args = parser.parse_args(argv)
    api = api or ProxmoxApi(args.api_url, args.node, args.token_id, os.environ.get(TOKEN_ENV, ""), not args.insecure)
    log = Path(args.log_dir) / f"vm-watchdog-{args.run_id}.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)

    def note(**entry: Any) -> dict[str, Any]:
        entry = {"at": int(clock()), "vmid": int(args.vmid), **entry}
        with log.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(entry) + "\n")
        return entry

    note(event="armed", deadline=int(args.deadline))
    while clock() < float(args.deadline):
        sleep(min(5.0, float(args.deadline) - clock()))
    for attempt in range(5):
        try:
            if api.status(int(args.vmid)) == "running":
                return note(event="nothing to do", status="running")
            api.start(int(args.vmid))
            return note(event="started", attempt=attempt + 1)
        except TransportError as exc:
            note(event="retry", attempt=attempt + 1, error=str(exc))
            sleep(2 ** attempt + random.uniform(0, 0.5))
    return note(event="gave up", detail="start the VM by hand")


if __name__ == "__main__":
    watchdog_main()
