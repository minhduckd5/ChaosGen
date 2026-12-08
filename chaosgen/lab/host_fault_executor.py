"""Bare Metal fault executor (docs/adr-bare-metal-fault-executor.md, step 3): one attempt, no retry of the fault.

Flow: preflight (read-only) -> arm through ``aio-fault`` over SSH -> watch the profile's Prometheus -> revert
(early on an abort rule) -> observe recovery -> receipt. The host wrapper armed its own expiry before the fault
started, so if this process or the SSH path dies, the fault still ends on the host's clock.

Everything external is injected (transport, probe, audit, clock), so the flow is tested without a host.
"""
from __future__ import annotations

import json
import math
import random
import shlex
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional, Protocol

ABORT_FOR_SECONDS = 120     # ADR section 5; shortened for short faults so an abort can still fire (see execute)
DOWN_POLLS = 2              # a non-target unit must read down on this many polls in a row
REVERT_ATTEMPTS = 3         # reverting is retried; the fault itself never is
RECOVERY_HEALTHY_POLLS = 4  # consecutive healthy polls that count as recovered
PREFLIGHT_TRAFFIC_POLLS = 4  # preflight samples while waiting for a request to show up (only for "no traffic")
RECENT_TRAFFIC_REQUESTS = 2  # "recent" = the time in which an entry point's own usual rate brings this many requests
RECENT_TRAFFIC_MAX_SECONDS = 300  # never looser than the fixed 5 m window this replaced
LOAD_GENERATOR = "load generator"  # the name a load fault's own error share gets in an abort reason


class TransportError(RuntimeError):
    """SSH did not deliver a readable wrapper answer. The host-side expiry still ends any armed fault."""


class Transport(Protocol):
    def call(self, remote: list[str]) -> dict[str, Any]: ...


class Probe(Protocol):
    def sample(self) -> dict[str, Any]: ...


@dataclass
class SshTransport:
    """OpenSSH to the unit's host. Host keys must already be in known_hosts (never accept-new); keys stay with ssh."""

    host: str
    user: str
    port: int = 22
    jump_hosts: list[str] = field(default_factory=list)
    identity_file: Optional[str] = None
    timeout: float = 45.0
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run

    def argv(self, remote: list[str]) -> list[str]:
        # The remote side runs one command string; every word was validated by the plan and is quoted again here.
        return self.options() + [f"{self.user}@{self.host}", "--", shlex.join(remote)]

    def options(self) -> list[str]:
        cmd = ["ssh", "-p", str(self.port), "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
               "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=10", "-o", "ServerAliveCountMax=2"]
        if self.identity_file:
            cmd += ["-i", self.identity_file, "-o", "IdentitiesOnly=yes"]
        if self.jump_hosts:
            cmd += ["-J", ",".join(self.jump_hosts)]
        return cmd

    def call(self, remote: list[str]) -> dict[str, Any]:
        try:
            done = self.runner(self.argv(remote), capture_output=True, text=True, timeout=self.timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise TransportError(f"ssh did not finish: {type(exc).__name__}") from exc
        lines = [line for line in (done.stdout or "").splitlines() if line.strip()]
        try:
            if lines:
                return json.loads(lines[-1])
        except json.JSONDecodeError:
            pass
        raise TransportError(f"ssh exit {done.returncode} with no wrapper answer")


@dataclass
class PrometheusProbe:
    """Error share of each entry point, plus up/down and identity (process start or boot time) of every non-target
    unit, from the profile's Prometheus."""

    prom: Any                      # chaosgen.ingestion.live_evidence.Prometheus (vector queries)
    profile: Any                   # chaosgen.ingestion.system_profiles.Profile
    target_unit: str
    also_targeted: tuple[str, ...] = ()  # a scenario's other targets: their own faults restart them on purpose

    def sample(self) -> dict[str, Any]:
        from chaosgen.ingestion import host_evidence

        def value(query: str) -> Optional[float]:
            found = self.prom.vector(query)
            return float(found[0]["value"][1]) if found else None

        shares = {}
        for entry in self.profile.entry_points:
            q = host_evidence.http_queries(entry, "1m")
            requests, errors = value(q["request_rate"]), value(q["error_rate"])
            shares[entry.name] = None if not requests else (errors or 0.0) / requests
        others = [u for u in self.profile.units if u.name != self.target_unit and u.name not in self.also_targeted]
        down = [u.name for u in others if value(f"max(up{host_evidence._sel(u.selector)})") != 1]
        identities = {u.name: value(host_evidence.identity_query(u)) for u in others}
        return {"error_share": shares, "down_units": down, "identities": identities}

    traffic_windows: dict[str, Optional[int]] = field(default_factory=dict)  # last recent_traffic answer, for the receipt

    def traffic_window(self, entry: Any) -> Optional[int]:
        """Seconds that count as "recent" for one entry point, from its own traffic: the time its rate over the profile's
        baseline brings RECENT_TRAFFIC_REQUESTS requests, at least four scrapes (the profile's own rate rule), at most
        RECENT_TRAFFIC_MAX_SECONDS. None when it had no traffic in the whole baseline. A fixed 5 m window let a later
        stage arm about 100 s after a 2 rpm client had stopped (scenarios df107f49, 4d2ea781)."""
        from chaosgen.ingestion import host_evidence

        found = self.prom.vector(host_evidence.http_queries(entry, f"{self.profile.baseline_hours}h")["request_rate"])
        rate = float(found[0]["value"][1]) if found else 0.0
        if rate <= 0:
            return None
        floor = 4 * self.profile.scrape_interval_seconds
        return int(min(RECENT_TRAFFIC_MAX_SECONDS, max(floor, math.ceil(RECENT_TRAFFIC_REQUESTS / rate))))

    def recent_traffic(self) -> bool:
        """Every entry point had a request within its own "recent" window (traffic_window). Preflight asks this when the
        1-minute rate reads empty: at a few requests a minute, a 1-minute rate from 15 s scrapes is often zero while
        traffic is flowing."""
        from chaosgen.ingestion import host_evidence

        self.traffic_windows = {}
        for entry in self.profile.entry_points:
            window = self.traffic_windows[entry.name] = self.traffic_window(entry)
            if window is None:
                return False
            found = self.prom.vector(host_evidence.http_queries(entry, f"{window}s")["request_rate"])
            if not found or not float(found[0]["value"][1]):
                return False
        return True


IDENTITY_TOLERANCE_SECONDS = 1.0  # start/boot times are whole seconds; anything larger is a restart or reboot


def _identity_changes(before: dict[str, Any], now: dict[str, Any]) -> list[str]:
    """Non-target units whose start or boot time moved since preflight. A missing value is not a change: a unit
    that stops reporting is handled by the down rule."""
    was, seen = before.get("identities") or {}, now.get("identities") or {}
    return [name for name, start in was.items() if start is not None and seen.get(name) is not None
            and abs(seen[name] - start) > IDENTITY_TOLERANCE_SECONDS]


def _unhealthy(sample: dict[str, Any], limit: float) -> list[str]:
    over = [f"{name} errors {share:.1%}" for name, share in sample["error_share"].items()
            if share is not None and share > limit]
    return over + [f"{name} down" for name in sample["down_units"]]


def execute(plan: dict[str, Any], *, transport: Transport, probe: Probe, audit: Any, actor: str, profile_id: str,
            approved_by: str, abort_error_percent: float, poll_seconds: float = 15.0,
            recovery_seconds: float = 300.0, clock: Callable[[], float] = time.time,
            sleep: Callable[[float], None] = time.sleep,
            halted: Callable[[], bool | str] = lambda: False,
            log_recovery: Optional[Callable[[int, int, int], Any]] = None) -> dict[str, Any]:
    """Run one approved plan from host_fault_plan.plan_host_fault. Returns the receipt; never raises for a host
    problem (it is recorded instead). ``log_recovery(start, stopped, end)``, when given, measures recovery from
    access-log counts (host_evidence.clean_request_recovery) and is kept beside the poll-based result."""
    if not plan.get("wrapper_argv") or not approved_by.strip():
        raise ValueError("execute needs a valid plan and the approving operator")
    from chaosgen.storage.audit import TargetClusterContext

    run_id, service = plan["run_id"], plan["wrapper_argv"][5]
    wrapper = plan["wrapper_argv"][:3]
    limit = abort_error_percent / 100
    # A 60 s fault could never stay over the limit for 120 s, so short faults abort after half their length.
    abort_for = min(ABORT_FOR_SECONDS, max(2 * poll_seconds, plan["seconds"] / 2))
    context = TargetClusterContext(infra_id=f"connect-host:{profile_id}", environment_hint="bare_metal")
    receipt: dict[str, Any] = {"schema": "chaosgen-host-fault-receipt/1", "run_id": run_id, "plan": plan,
                               "approved_by": approved_by, "abort_error_percent": abort_error_percent, "abort_after_seconds": abort_for,
                               "fault_window": None, "abort_reason": None, "revert": None, "recovery": None}

    def emit(event_type: str, outcome: Optional[str] = None, notes: Optional[str] = None) -> None:
        audit.emit(event_type=event_type, path_used="api_hitl", actor=actor, run_id=run_id,
                   experiment_name=f"host-{plan['fault']}-{plan['unit']}", target_cluster_context=context,
                   outcome=outcome, notes=notes)

    def identity() -> dict:
        try:
            return transport.call([*wrapper, "identity", service])
        except TransportError as exc:
            return {"error": str(exc)}

    # 1. Preflight: read-only. Nothing is armed when the system already looks unwell. At a few requests a minute the
    # 1-minute rate often reads empty, so "no traffic" alone waits a few polls for a request; it is never skipped.
    attempts = 0
    while True:
        attempts += 1
        try:
            first = probe.sample()
        except Exception as exc:  # noqa: BLE001 - any telemetry failure blocks the run
            return {**receipt, "outcome": "blocked", "preflight": {"error": f"telemetry unreadable: {type(exc).__name__}"}}
        unwell = _unhealthy(first, limit)
        quiet = not all(v is not None for v in first["error_share"].values())
        if quiet and not unwell and callable(getattr(probe, "recent_traffic", None)):
            try:
                quiet = not probe.recent_traffic()
            except Exception:  # noqa: BLE001 - unreadable counts as quiet; the run stays blocked
                pass
        if unwell or not quiet or attempts >= PREFLIGHT_TRAFFIC_POLLS or halted():
            break
        sleep(poll_seconds)
    problems = unwell + (["an entry point has no traffic, so impact cannot be watched"] if quiet else [])
    receipt["preflight"] = {"sample": first, "problems": problems, "samples": attempts,
                            **({"traffic_windows_s": probe.traffic_windows} if getattr(probe, "traffic_windows", None) else {})}
    receipt["identity_before"] = identity()
    if problems or "error" in (receipt["identity_before"] or {}) or "refused" in (receipt["identity_before"] or {}):
        return {**receipt, "outcome": "blocked"}

    # 2. Arm. Without the wrapper's own report of the expiry it armed, revert at once.
    emit("inject_started", notes=f"{plan['fault']} on {service} at {plan['ssh']['host']}, approved by {approved_by}")
    started = clock()
    try:
        armed = transport.call(plan["wrapper_argv"])
    except TransportError as exc:
        armed = {"error": str(exc)}
    receipt["armed"] = armed
    if not (armed.get("armed") is True and armed.get("expiry")):
        receipt["revert"] = _revert(transport, wrapper, run_id, sleep)
        emit("inject_finished", outcome="failure", notes=f"not armed: {armed.get('refused') or armed.get('error')}")
        receipt["fault_window"] = {"start": int(started), "end": int(clock())}
        return {**receipt, "outcome": "failure"}

    # 3. Watch until the planned end, or abort. Each poll also asks the target host for its identity over SSH: a
    # host AIO cannot reach is one it cannot revert, so the run stops early and leaves the end to the host's expiry.
    end, over_since, down_streak, unreachable, samples = started + plan["seconds"], None, 0, 0, 0
    live_share = getattr(transport, "live_error_share", None)
    live_share = live_share if callable(live_share) else None
    receipt["traffic_last_seen_s"] = None  # when a client stops mid-fault, the verdict says when it was last heard
    while clock() < end:
        wake = clock() + min(poll_seconds, max(0.0, end - clock()))
        while clock() < wake and not halted():
            sleep(min(1.0, wake - clock()))  # short steps, so an operator Halt reverts within about a second
        why = halted()
        if why:  # True from an operator Halt, or a reason string when a scenario stops its other steps
            receipt["abort_reason"] = why if isinstance(why, str) else "operator halt"
            break
        if "error" in identity():
            unreachable += 1
            if unreachable >= DOWN_POLLS:
                receipt["abort_reason"] = (f"target host {plan['ssh']['host']} unreachable over ssh on {unreachable} "
                                           "polls in a row; the host's armed expiry ends the fault")
                break
            continue  # a partition usually blinds the tunnel too; waiting out a Prometheus timeout only delays the abort
        unreachable = 0
        try:
            now_sample = probe.sample()
        except Exception:  # noqa: BLE001 - a blind poll is not an abort; the host expiry still bounds the fault
            continue
        samples += 1
        if any(s is not None for s in now_sample["error_share"].values()):
            receipt["traffic_last_seen_s"] = int(clock() - started)
        shares = dict(now_sample["error_share"])
        if live_share is not None:  # a load fault's own requests: failures the server never saw count too
            share = live_share(run_id)
            shares[LOAD_GENERATOR] = share
            if share is not None:
                receipt["load_error_share_peak"] = max(share, receipt.get("load_error_share_peak") or 0.0)
        over = [n for n, s in shares.items() if s is not None and s > limit]
        over_since = (over_since or clock()) if over else None
        down_streak = down_streak + 1 if now_sample["down_units"] else 0
        changed = _identity_changes(first, now_sample)
        if changed:  # one observation is enough: a restart of a unit the fault must not touch is definite
            receipt["abort_reason"] = f"non-target unit restarted (identity changed): {', '.join(changed)}"
        elif over_since is not None and clock() - over_since >= abort_for:
            receipt["abort_reason"] = f"error share over {abort_error_percent}% for {abort_for:g}s: {', '.join(over)}"
        elif down_streak >= DOWN_POLLS:
            receipt["abort_reason"] = f"non-target unit down: {', '.join(now_sample['down_units'])}"
        if receipt["abort_reason"]:
            break
    receipt["watch_samples"] = samples

    # 4. Revert (early on abort). Reverting is retried; the self-expiry is the backstop.
    receipt["revert"] = _revert(transport, wrapper, run_id, sleep)
    stopped = clock()
    receipt["fault_window"] = {"start": int(started), "end": int(stopped)}
    if receipt["abort_reason"]:
        emit("rollback", outcome="aborted", notes=receipt["abort_reason"])

    # 5. Recovery: healthy for RECOVERY_HEALTHY_POLLS polls in a row, or the window ends. An entry point with no
    # traffic is not healthy here: a restarting service has no series yet, and silence must not pass as recovered.
    healthy, deadline, polls = 0, stopped + recovery_seconds, []
    while clock() < deadline and healthy < RECOVERY_HEALTHY_POLLS:
        sleep(poll_seconds)
        poll: dict[str, Any] = {"at": int(clock() - stopped)}
        try:
            sample = probe.sample()
            problems = _unhealthy(sample, limit) + [f"{name} no traffic" for name, share
                                                    in sample["error_share"].items() if share is None]
            poll.update(error_share=sample["error_share"], down_units=sample["down_units"])
        except Exception as exc:  # noqa: BLE001
            problems = [f"telemetry unreadable: {type(exc).__name__}"]
        poll["problems"] = problems
        polls.append(poll)
        healthy = 0 if problems else healthy + 1
    receipt["recovery"] = {"recovered": healthy >= RECOVERY_HEALTHY_POLLS, "seconds": int(clock() - stopped),
                           "polls": polls}
    if log_recovery is not None:
        try:
            receipt["recovery"]["access_logs"] = log_recovery(int(started), int(stopped), int(clock()))
        except Exception as exc:  # noqa: BLE001 - a missing log measure never changes the run's outcome
            receipt["recovery"]["access_logs"] = {"error": f"access logs unreadable: {type(exc).__name__}"}
    receipt["identity_after"] = identity()
    outcome = "aborted" if receipt["abort_reason"] else "success" if receipt["revert"]["ok"] else "partial"
    emit("inject_finished", outcome=outcome,
         notes=None if receipt["revert"]["ok"] else "revert unconfirmed; the host's armed expiry ends the fault")
    return {**receipt, "outcome": outcome}


def _revert(transport: Transport, wrapper: list[str], run_id: str, sleep: Callable[[float], None]) -> dict[str, Any]:
    answers = []
    for attempt in range(REVERT_ATTEMPTS):
        try:
            answer = transport.call([*wrapper, "revert", run_id])
        except TransportError as exc:
            answer = {"error": str(exc)}
        answers.append(answer)
        # "no such run" means the host already ended it (self-expiry or an earlier revert).
        if "reverted" in answer:
            return {"ok": True, "attempts": attempt + 1, "answer": answer}
        sleep(2 ** attempt + random.uniform(0, 0.5))  # jittered backoff
    return {"ok": False, "attempts": REVERT_ATTEMPTS, "answers": answers}


def save_receipt(receipt: dict[str, Any], directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"host-fault-{receipt['run_id']}.json"
    with path.open("x", encoding="utf-8") as stream:  # never overwrite an earlier receipt
        json.dump(receipt, stream, indent=2)
    return path
