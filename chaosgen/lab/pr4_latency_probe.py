"""PR4 latency measurement: baseline / during / recovery windows.

Offline-first: transports are injectable. Live gRPC uses an optional
``grpcurl`` binary or a caller-supplied transport — never HTTP to cartservice.
"""

from __future__ import annotations

import statistics
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Optional, Protocol, Sequence

from chaosgen.lab.pr4_scenario import (
    PinnedEndpoint,
    Pr4ProbeSpec,
    Pr4ScenarioSpec,
    default_pr4_scenario,
    grpcurl_argv,
)


class ProbeErrorKind(str, Enum):
    TIMEOUT = "timeout"
    REQUEST_FAILED = "request_failed"
    INSUFFICIENT_SAMPLES = "insufficient_samples"
    PROTOCOL_REJECTED = "protocol_rejected"


@dataclass(frozen=True)
class ProbeSample:
    ok: bool
    rtt_ms: Optional[float]
    error_kind: Optional[str] = None
    detail: str = ""


class ProbeTransport(Protocol):
    def __call__(self, *, timeout_s: float) -> ProbeSample:
        ...


TransportFactory = Callable[[Pr4ScenarioSpec], ProbeTransport]


@dataclass
class WindowResult:
    name: str
    samples: list[ProbeSample] = field(default_factory=list)
    mean_rtt_ms: Optional[float] = None
    error_rate: float = 1.0
    ok_count: int = 0
    fail_count: int = 0
    abort_reason: Optional[str] = None

    def summarize(self, min_samples: int, max_error_rate: float) -> None:
        oks = [s for s in self.samples if s.ok and s.rtt_ms is not None]
        self.ok_count = len(oks)
        self.fail_count = len(self.samples) - self.ok_count
        total = len(self.samples)
        self.error_rate = (self.fail_count / total) if total else 1.0
        if total < min_samples:
            self.abort_reason = ProbeErrorKind.INSUFFICIENT_SAMPLES.value
            self.mean_rtt_ms = None
            return
        if self.error_rate > max_error_rate:
            self.abort_reason = (
                f"error_rate={self.error_rate:.3f}>{max_error_rate:.3f}"
            )
            self.mean_rtt_ms = (
                statistics.mean(float(s.rtt_ms) for s in oks) if oks else None  # type: ignore[arg-type]
            )
            return
        if self.ok_count < min_samples:
            self.abort_reason = ProbeErrorKind.INSUFFICIENT_SAMPLES.value
            self.mean_rtt_ms = None
            return
        self.mean_rtt_ms = statistics.mean(float(s.rtt_ms) for s in oks)  # type: ignore[arg-type]
        self.abort_reason = None


@dataclass(frozen=True)
class EvaluationResult:
    passed: bool
    baseline: WindowResult
    during: WindowResult
    recovery: WindowResult
    impact_delta_ms: Optional[float]
    recovery_delta_ms: Optional[float]
    reasons: tuple[str, ...]


def reject_http_protocol(spec: Pr4ScenarioSpec) -> None:
    if str(spec.probe.protocol).lower() != "grpc":
        raise ValueError(
            f"{ProbeErrorKind.PROTOCOL_REJECTED.value}: cartservice probe must be "
            f"grpc, got {spec.probe.protocol!r}"
        )


def collect_window(
    *,
    name: str,
    transport: ProbeTransport,
    probe: Pr4ProbeSpec,
    clock: Callable[[], float] = time.monotonic,
    sleeper: Callable[[float], None] = time.sleep,
    max_iterations: Optional[int] = None,
) -> WindowResult:
    """Collect RTT samples until window duration elapses (or max_iterations)."""
    if str(probe.protocol).lower() != "grpc":
        raise ValueError(
            f"{ProbeErrorKind.PROTOCOL_REJECTED.value}: protocol must be grpc"
        )

    window_s = {
        "baseline": probe.window_baseline_s,
        "during": probe.window_during_s,
        "recovery": probe.window_recovery_s,
    }.get(name, probe.window_baseline_s)

    result = WindowResult(name=name)
    start = clock()
    iterations = 0
    while True:
        if max_iterations is not None and iterations >= max_iterations:
            break
        if clock() - start >= window_s and iterations > 0:
            break
        sample = transport(timeout_s=probe.request_timeout_s)
        result.samples.append(sample)
        iterations += 1
        # Stop early once duration met after at least one sample.
        if clock() - start >= window_s:
            break
        sleeper(probe.sample_interval_s)

    result.summarize(probe.min_samples_per_window, probe.max_error_rate)
    return result


def evaluate_windows(
    *,
    baseline: WindowResult,
    during: WindowResult,
    recovery: WindowResult,
    probe: Pr4ProbeSpec,
) -> EvaluationResult:
    reasons: list[str] = []
    for w in (baseline, during, recovery):
        if w.abort_reason:
            reasons.append(f"{w.name}:{w.abort_reason}")

    impact = None
    recovery_delta = None
    if (
        baseline.mean_rtt_ms is not None
        and during.mean_rtt_ms is not None
        and baseline.abort_reason is None
        and during.abort_reason is None
    ):
        impact = during.mean_rtt_ms - baseline.mean_rtt_ms
        if impact < probe.impact_min_delta_ms:
            reasons.append(
                f"impact_delta_ms={impact:.2f}<{probe.impact_min_delta_ms:.2f}"
            )
    else:
        reasons.append("impact_not_computable")

    if (
        baseline.mean_rtt_ms is not None
        and recovery.mean_rtt_ms is not None
        and baseline.abort_reason is None
        and recovery.abort_reason is None
    ):
        recovery_delta = recovery.mean_rtt_ms - baseline.mean_rtt_ms
        if recovery_delta > probe.recovery_max_delta_ms:
            reasons.append(
                f"recovery_delta_ms={recovery_delta:.2f}>{probe.recovery_max_delta_ms:.2f}"
            )
    else:
        reasons.append("recovery_not_computable")

    passed = len(reasons) == 0
    return EvaluationResult(
        passed=passed,
        baseline=baseline,
        during=during,
        recovery=recovery,
        impact_delta_ms=impact,
        recovery_delta_ms=recovery_delta,
        reasons=tuple(reasons),
    )


def run_three_phase_measure(
    *,
    spec: Pr4ScenarioSpec | None = None,
    transport: ProbeTransport,
    clock: Callable[[], float] = time.monotonic,
    sleeper: Callable[[float], None] = time.sleep,
    max_iterations_per_window: Optional[int] = None,
) -> EvaluationResult:
    """Offline/live runner: collect baseline → during → recovery, then evaluate."""
    spec = spec or default_pr4_scenario()
    reject_http_protocol(spec)
    baseline = collect_window(
        name="baseline",
        transport=transport,
        probe=spec.probe,
        clock=clock,
        sleeper=sleeper,
        max_iterations=max_iterations_per_window,
    )
    during = collect_window(
        name="during",
        transport=transport,
        probe=spec.probe,
        clock=clock,
        sleeper=sleeper,
        max_iterations=max_iterations_per_window,
    )
    recovery = collect_window(
        name="recovery",
        transport=transport,
        probe=spec.probe,
        clock=clock,
        sleeper=sleeper,
        max_iterations=max_iterations_per_window,
    )
    return evaluate_windows(
        baseline=baseline, during=during, recovery=recovery, probe=spec.probe
    )


@dataclass
class ScriptedTransport:
    """Deterministic transport for offline tests (queue of samples)."""

    queue: list[ProbeSample]
    _idx: int = 0

    def __call__(self, *, timeout_s: float) -> ProbeSample:
        if self._idx >= len(self.queue):
            return ProbeSample(
                ok=False,
                rtt_ms=None,
                error_kind=ProbeErrorKind.REQUEST_FAILED.value,
                detail="scripted transport exhausted",
            )
        sample = self.queue[self._idx]
        self._idx += 1
        return sample


@dataclass
class SequenceLatencyTransport:
    """Yields successful RTTs from a repeating sequence (offline / dry-run)."""

    latencies_ms: Sequence[float]
    _i: int = 0
    fail_every: int = 0  # 0 = never; N = fail every Nth call

    def __call__(self, *, timeout_s: float) -> ProbeSample:
        self._i += 1
        if self.fail_every and self._i % self.fail_every == 0:
            return ProbeSample(
                ok=False,
                rtt_ms=None,
                error_kind=ProbeErrorKind.TIMEOUT.value,
                detail="injected timeout",
            )
        rtt = float(self.latencies_ms[(self._i - 1) % len(self.latencies_ms)])
        return ProbeSample(ok=True, rtt_ms=rtt)


def grpcurl_transport(
    spec: Pr4ScenarioSpec,
    *,
    pinned: Optional[PinnedEndpoint] = None,
) -> ProbeTransport:
    """
    Live transport via ``grpcurl`` against the **pinned pod** endpoint.

    Requires vendored ``-proto`` (see ``grpcurl_argv``). Does **not** use HTTP.
    """
    import shutil
    import subprocess

    if pinned is None:
        raise ValueError("grpcurl_transport requires pinned pod endpoint (not Service DNS)")

    bin_path = shutil.which("grpcurl")

    def _call(*, timeout_s: float) -> ProbeSample:
        if not bin_path:
            return ProbeSample(
                ok=False,
                rtt_ms=None,
                error_kind=ProbeErrorKind.REQUEST_FAILED.value,
                detail="grpcurl not on PATH (install for live probe)",
            )
        try:
            argv = grpcurl_argv(spec, pinned=pinned, grpcurl_bin=bin_path)
        except (FileNotFoundError, ValueError) as exc:
            return ProbeSample(
                ok=False,
                rtt_ms=None,
                error_kind=ProbeErrorKind.REQUEST_FAILED.value,
                detail=str(exc),
            )
        t0 = time.perf_counter()
        try:
            proc = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                timeout=timeout_s,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return ProbeSample(
                ok=False,
                rtt_ms=None,
                error_kind=ProbeErrorKind.TIMEOUT.value,
                detail=f"grpcurl timeout after {timeout_s}s",
            )
        except OSError as exc:
            return ProbeSample(
                ok=False,
                rtt_ms=None,
                error_kind=ProbeErrorKind.REQUEST_FAILED.value,
                detail=str(exc),
            )
        rtt_ms = (time.perf_counter() - t0) * 1000.0
        if proc.returncode != 0:
            return ProbeSample(
                ok=False,
                rtt_ms=None,
                error_kind=ProbeErrorKind.REQUEST_FAILED.value,
                detail=(proc.stderr or proc.stdout or f"exit={proc.returncode}")[:500],
            )
        return ProbeSample(ok=True, rtt_ms=rtt_ms)

    return _call
