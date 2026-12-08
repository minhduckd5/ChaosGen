"""Load faults (``load``, ``load_ramp``) that AIO runs itself: GET requests to a unit's host through an SSH local
forward to 127.0.0.1:<remote_port> there (the entry point listens on loopback only).

It speaks the same verbs as the host wrapper (identity, arm, revert), so host_fault_executor.execute runs it
unchanged. Fail-stop: the generator is a thread of the AIO process. It ends at the planned time on its own, closes its
forward when it ends, and stops when AIO stops. A request that finds every slot busy is skipped, never queued, so a slow
system is not hit by a backlog when it recovers.
"""
from __future__ import annotations

import math
import queue
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from chaosgen.lab.host_fault_executor import SshTransport, TransportError

FORWARD_READY_SECONDS = 10.0
MAX_IN_FLIGHT = 256


def requests_due(fault: str, dose: int, seconds: int, elapsed: float) -> int:
    """How many requests should have been sent ``elapsed`` seconds in. ``load`` holds ``dose`` per second from the start;
    ``load_ramp`` rises linearly to ``dose`` over the first half of the run, then holds."""
    t = max(0.0, min(float(elapsed), float(seconds)))
    if fault == "load":
        return int(dose * t)
    half = seconds / 2
    if t <= half:
        return int(dose * t * t / (2 * half))
    return int(dose * half / 2 + dose * (t - half))


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def fetch(url: str, timeout: float, headers: Optional[dict[str, str]] = None) -> int:
    """GET one URL; returns the HTTP status. Raises for a connection error or a timeout."""
    opener = _OPENER
    request = urllib.request.Request(url, headers={"User-Agent": "chaosgen-load/1", **(headers or {})})
    try:
        with opener.open(request, timeout=timeout) as response:
            response.read(65536)
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code


@dataclass
class SshForward:
    """``ssh -N -L 127.0.0.1:<free port>:127.0.0.1:<remote_port>`` with the same options as the fault transport."""

    ssh: SshTransport
    remote_port: int
    popen: Callable[..., Any] = subprocess.Popen
    connect: Callable[[int], bool] = None  # type: ignore[assignment]
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep

    def open(self) -> tuple[str, Callable[[], None]]:
        port = _free_port()
        argv = self.ssh.options() + ["-N", "-o", "ExitOnForwardFailure=yes",
                                     "-L", f"127.0.0.1:{port}:127.0.0.1:{self.remote_port}",
                                     f"{self.ssh.user}@{self.ssh.host}"]
        process = self.popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        connect = self.connect or _accepts
        deadline = self.clock() + FORWARD_READY_SECONDS

        def close() -> None:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()

        while self.clock() < deadline:
            if process.poll() is not None:
                raise TransportError(f"load forward to {self.ssh.host}:{self.remote_port} closed (ssh exit "
                                     f"{process.returncode}); the host key may refuse port forwarding")
            if connect(port):
                return f"http://127.0.0.1:{port}", close
            self.sleep(0.25)
        close()
        raise TransportError(f"load forward to {self.ssh.host}:{self.remote_port} not ready in {FORWARD_READY_SECONDS:g}s")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _accepts(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


@dataclass
class _Run:
    run_id: str
    fault: str
    dose: int
    seconds: int
    stop: threading.Event = field(default_factory=threading.Event)
    lock: threading.Lock = field(default_factory=threading.Lock)
    planned: int = 0
    sent: int = 0
    skipped: int = 0
    errors: int = 0
    error_kinds: dict[str, int] = field(default_factory=dict)  # no-answer failures by exception class
    by_class: dict[str, int] = field(default_factory=dict)
    latencies_ms: list[float] = field(default_factory=list)
    started: float = 0.0
    ended: Optional[float] = None
    thread: Optional[threading.Thread] = None
    seen: tuple[int, int] = (0, 0)  # (failed, finished) at the last live_error_share read
    clients: int = 1

    def stats(self) -> dict[str, Any]:
        with self.lock:
            done = sorted(self.latencies_ms)
            ran = max(1e-9, (self.ended or time.monotonic()) - self.started)

            def pct(q: float) -> Optional[int]:
                return round(done[min(len(done) - 1, math.ceil(q * len(done)) - 1)]) if done else None

            return {"fault": self.fault, "dose_rps": self.dose, "clients": self.clients,
                    "planned": self.planned, "sent": self.sent, "skipped": self.skipped,
                    "errors": self.errors, "error_kinds": dict(sorted(self.error_kinds.items())), "by_class": dict(sorted(self.by_class.items())),
                    "achieved_rps": round(self.sent / ran, 2), "latency_ms": {"p50": pct(0.5), "p95": pct(0.95)},
                    "ran_seconds": round(ran, 1)}


@dataclass
class LocalLoadTransport:
    """The executor's Transport for load plans. ``open_forward()`` returns (base URL, close)."""

    open_forward: Callable[[], tuple[str, Callable[[], None]]]
    paths: list[str]
    timeout_seconds: float
    fetch: Callable[..., int] = fetch
    clients: int = 1
    client_header: str = ""
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    runs: dict[str, _Run] = field(default_factory=dict)

    def call(self, remote: list[str]) -> dict[str, Any]:
        verb, args = remote[3], remote[4:]
        if verb == "identity":
            return {"local": True, "service": args[0] if args else "", "generator": "load"}
        if verb == "arm":
            return self._arm(*args)
        if verb == "revert":
            return self._revert(args[0])
        return {"refused": f"unknown verb {verb}"}

    def live_error_share(self, run_id: str) -> Optional[float]:
        """Share of this run's requests finished since the last call that failed: no HTTP answer at all (refused, reset,
        timed out) or a 5xx. The executor feeds it to the error-budget abort beside the entry points, because a request
        that never got an answer is invisible to the server's own metrics. A 4xx is an answer (a 429 is admission control
        doing its job), so it does not count. None when nothing finished since the last call."""
        run = self.runs.get(run_id)
        if run is None:
            return None
        with run.lock:
            failed = run.errors + run.by_class.get("5xx", 0)
            finished = run.errors + sum(run.by_class.values())
            before_failed, before_finished = run.seen
            run.seen = (failed, finished)
        if finished == before_finished:
            return None
        return (failed - before_failed) / (finished - before_finished)

    def _arm(self, fault: str, service: str, dose: str, seconds: str, run_id: str) -> dict[str, Any]:
        if run_id in self.runs:
            return {"refused": "run already armed"}
        try:
            base, close = self.open_forward()
        except TransportError as exc:
            return {"error": str(exc)}
        run = self.runs[run_id] = _Run(run_id, fault, int(dose), int(seconds),
                                       clients=self.clients if self.client_header else 1)
        run.started = self.clock()
        run.thread = threading.Thread(target=self._generate, args=(run, base, close), name=f"load-{run_id}", daemon=True)
        run.thread.start()
        return {"armed": True, "expiry": int(time.time()) + run.seconds, "service": service, "target": base,
                "expiry_kind": "generator stops itself at the planned end"}

    def _revert(self, run_id: str) -> dict[str, Any]:
        run = self.runs.get(run_id)
        if run is None:
            return {"reverted": True, "detail": "no such run (nothing was armed)"}
        run.stop.set()
        if run.thread is not None:
            run.thread.join(timeout=self.timeout_seconds + 5)
        return {"reverted": True, "load": run.stats()}

    def _generate(self, run: _Run, base: str, close: Callable[[], None]) -> None:
        # A fixed pool takes requests from a queue no longer than the pool: starting a thread per request could not keep
        # up past ~30 rps (S2, 2026-12-06: 8479 of 11250 sent). A full queue means every worker is busy: skip, never queue.
        size = min(MAX_IN_FLIGHT, max(4, math.ceil(run.dose * self.timeout_seconds) + 2))
        work: queue.Queue = queue.Queue(maxsize=size)
        workers = [threading.Thread(target=self._worker, args=(run, work), daemon=True) for _ in range(size)]
        for worker in workers:
            worker.start()
        try:
            while not run.stop.is_set():
                elapsed = self.clock() - run.started
                if elapsed >= run.seconds:
                    break
                run.planned = requests_due(run.fault, run.dose, run.seconds, elapsed)
                while run.sent + run.skipped < run.planned and not run.stop.is_set():
                    n = run.sent + run.skipped
                    url = base + self.paths[n % len(self.paths)]
                    # Consecutive requests go to different clients, so each client sends dose/clients per second.
                    headers = {self.client_header: f"aio-{run.run_id[:8]}-{n % run.clients}"} if run.clients > 1 else None
                    try:
                        work.put_nowait((url, headers))
                    except queue.Full:
                        with run.lock:
                            run.skipped += 1
                        continue
                    with run.lock:
                        run.sent += 1
                self.sleep(0.02)
        finally:
            for _ in workers:
                work.put(None)  # one stop marker each; queued requests ahead of them still run
            for worker in workers:
                worker.join(timeout=self.timeout_seconds + 1)
            run.ended = self.clock()
            close()

    def _worker(self, run: _Run, work: queue.Queue) -> None:
        while True:
            item = work.get()
            if item is None:
                return
            url, headers = item
            began = self.clock()
            try:
                status = self.fetch(url, self.timeout_seconds, headers) if headers else self.fetch(url, self.timeout_seconds)
                with run.lock:
                    key = f"{status // 100}xx"
                    run.by_class[key] = run.by_class.get(key, 0) + 1
                    run.latencies_ms.append((self.clock() - began) * 1000)
            except Exception as exc:  # noqa: BLE001 - a refused or timed-out request is the measurement, not a crash
                kind = type(getattr(exc, "reason", None) or exc).__name__  # URLError wraps the socket error
                with run.lock:
                    run.errors += 1
                    run.error_kinds[kind] = run.error_kinds.get(kind, 0) + 1


def transport_for(plan: dict[str, Any], identity_file: Optional[str]) -> LocalLoadTransport:
    ssh = SshTransport(plan["ssh"]["host"], plan["ssh"]["user"], plan["ssh"]["port"], plan["ssh"]["jump_hosts"],
                       identity_file=identity_file)
    load = plan["load"]
    return LocalLoadTransport(SshForward(ssh, load["remote_port"]).open, list(load["paths"]), load["timeout_seconds"],
                              clients=int(load.get("clients", 1)), client_header=load.get("client_header", ""))
