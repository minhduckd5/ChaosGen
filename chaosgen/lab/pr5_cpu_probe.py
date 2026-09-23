"""PR5 CPU measurement: baseline / during / recovery.

Primary SLI = container CPU cores from PromQL ``rate(...[2m])``.
Freshness MUST use the **counter series scrape timestamp** (via ``timestamp()``),
never the rate() evaluation timestamp alone.

RTT is secondary and optional. Transports are injectable — no live StressChaos here.
"""

from __future__ import annotations

import math
import statistics
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Mapping, Optional, Protocol, Sequence


class CpuProbeErrorKind(str, Enum):
    TIMEOUT = "timeout"
    REQUEST_FAILED = "request_failed"
    MISSING_SERIES = "missing_series"
    AMBIGUOUS_SERIES = "ambiguous_series"
    STALE_SAMPLE = "stale_sample"
    INVALID_VALUE = "invalid_value"
    INSUFFICIENT_SAMPLES = "insufficient_samples"
    INSUFFICIENT_FRESH = "insufficient_fresh_samples"
    TIMEOUTS_DOMINATE = "timeouts_dominate"


# Polls with TIMEOUT (or REQUEST_FAILED) / total ≥ this → window abort.
DEFAULT_MAX_ERROR_POLL_RATIO = 0.50


@dataclass(frozen=True)
class CpuSample:
    ok: bool
    cpu_cores: Optional[float]
    # Counter scrape time (Prometheus timestamp() of container_cpu_usage_seconds_total).
    counter_scrape_ts: Optional[str] = None
    # Optional rate() evaluation time — diagnostic only; never used for freshness.
    rate_eval_ts: Optional[str] = None
    series_id: Optional[str] = None  # stable job|instance|namespace|pod|container|...
    error_kind: Optional[str] = None
    detail: str = ""
    client_monotonic_s: Optional[float] = None

    @property
    def source_timestamp(self) -> Optional[str]:
        """Freshness key — counter scrape only."""
        return self.counter_scrape_ts


class CpuTransport(Protocol):
    def __call__(self, *, timeout_s: float) -> CpuSample:
        ...


@dataclass(frozen=True)
class RateWindowTimeline:
    """Fixed timeline for sliding rate[W]; recovery waits W + scrape allowance.

    During samples are sliding-window rates — **not** instantaneous CPU.
    Recovery must not start until stress data can leave the rate window.
    Deadline is fixed (no wait-until-PASS).
    """

    fault_duration_s: float = 120.0
    rate_window_s: float = 120.0  # rate[2m]
    scrape_interval_s: float = 30.0
    scrape_allowance_s: float = 30.0  # one extra scrape after window clears
    window_baseline_s: float = 90.0
    window_during_s: float = 90.0
    window_recovery_s: float = 90.0
    sample_interval_s: float = 10.0

    @property
    def recovery_lag_s(self) -> float:
        """Seconds after cleanup verified before recovery measure may start."""
        return self.rate_window_s + self.scrape_allowance_s

    def recovery_start_deadline_mono(
        self, cleanup_verified_mono: float
    ) -> float:
        """Fixed monotonic deadline: cleanup + lag (then measure; do not extend for PASS)."""
        return cleanup_verified_mono + self.recovery_lag_s


DEFAULT_TIMELINE_OPTION_A = RateWindowTimeline()


@dataclass
class CpuWindowResult:
    name: str
    samples: list[CpuSample] = field(default_factory=list)
    mean_cpu_cores: Optional[float] = None
    fresh_count: int = 0
    stale_count: int = 0
    fail_count: int = 0
    timeout_count: int = 0
    abort_reason: Optional[str] = None

    def summarize(
        self,
        *,
        min_samples: int,
        min_fresh_samples: int,
        max_error_poll_ratio: float = DEFAULT_MAX_ERROR_POLL_RATIO,
    ) -> None:
        oks = [
            s
            for s in self.samples
            if s.ok and s.cpu_cores is not None and math.isfinite(s.cpu_cores)
        ]
        fails = [s for s in self.samples if not s.ok]
        stales = [
            s
            for s in self.samples
            if s.error_kind == CpuProbeErrorKind.STALE_SAMPLE.value
        ]
        timeouts = [
            s
            for s in self.samples
            if s.error_kind
            in (
                CpuProbeErrorKind.TIMEOUT.value,
                CpuProbeErrorKind.REQUEST_FAILED.value,
            )
        ]
        self.fail_count = len(fails)
        self.stale_count = len(stales)
        self.timeout_count = len(timeouts)
        self.fresh_count = len(oks)
        total = len(self.samples)
        if total < min_samples:
            self.abort_reason = CpuProbeErrorKind.INSUFFICIENT_SAMPLES.value
            self.mean_cpu_cores = None
            return
        if total > 0 and (len(timeouts) / total) >= max_error_poll_ratio:
            self.abort_reason = CpuProbeErrorKind.TIMEOUTS_DOMINATE.value
            self.mean_cpu_cores = None
            return
        if self.fresh_count < min_fresh_samples:
            self.abort_reason = CpuProbeErrorKind.INSUFFICIENT_FRESH.value
            self.mean_cpu_cores = _finite_mean([float(s.cpu_cores) for s in oks])  # type: ignore[arg-type]
            return
        mean = _finite_mean([float(s.cpu_cores) for s in oks])  # type: ignore[arg-type]
        if mean is None:
            self.abort_reason = CpuProbeErrorKind.INVALID_VALUE.value
            self.mean_cpu_cores = None
            return
        self.mean_cpu_cores = mean
        self.abort_reason = None


@dataclass(frozen=True)
class CpuThresholds:
    """Locked after no-fault baseline with the live rate query; cores absolute."""

    impact_min_delta_cores: float
    recovery_max_delta_cores: float
    min_samples_per_window: int = 4
    min_fresh_samples: int = 3
    max_error_poll_ratio: float = DEFAULT_MAX_ERROR_POLL_RATIO
    rtt_impact_min_delta_ms: Optional[float] = None


@dataclass
class CpuEvaluationResult:
    verdict: str  # pass | fail | inconclusive | abort
    reasons: list[str] = field(default_factory=list)
    impact_delta_cores: Optional[float] = None
    recovery_delta_cores: Optional[float] = None
    baseline_mean_cores: Optional[float] = None
    during_mean_cores: Optional[float] = None
    recovery_mean_cores: Optional[float] = None


def is_valid_cpu_cores(value: Optional[float]) -> bool:
    if value is None:
        return False
    try:
        v = float(value)
    except (TypeError, ValueError):
        return False
    return math.isfinite(v) and v >= 0.0


def _finite_mean(values: Sequence[float]) -> Optional[float]:
    finite = [v for v in values if math.isfinite(v) and v >= 0.0]
    if not finite:
        return None
    return statistics.mean(finite)


def sanitize_cpu_cores(value: Any) -> tuple[Optional[float], Optional[str]]:
    """Return (cores, error_kind) — rejects NaN/Inf/negative/non-numeric."""
    if value is None:
        return None, CpuProbeErrorKind.MISSING_SERIES.value
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None, CpuProbeErrorKind.INVALID_VALUE.value
    if not math.isfinite(v):
        return None, CpuProbeErrorKind.INVALID_VALUE.value
    if v < 0.0:
        return None, CpuProbeErrorKind.INVALID_VALUE.value
    return v, None


def series_id_from_metric(metric: Mapping[str, Any]) -> str:
    """Stable identity for a Prometheus series (job/instance + pod/container)."""
    keys = (
        "job",
        "instance",
        "namespace",
        "pod",
        "container",
        "node",
        "__name__",
    )
    parts = [f"{k}={metric.get(k, '')}" for k in keys]
    return "|".join(parts)


def collect_cpu_window(
    transport: CpuTransport,
    *,
    name: str,
    duration_s: float,
    sample_interval_s: float,
    request_timeout_s: float,
    min_samples: int,
    min_fresh_samples: int,
    max_error_poll_ratio: float = DEFAULT_MAX_ERROR_POLL_RATIO,
    sleep_fn: Callable[[float], None] = time.sleep,
    monotonic_fn: Callable[[], float] = time.monotonic,
) -> CpuWindowResult:
    result = CpuWindowResult(name=name)
    deadline = monotonic_fn() + duration_s
    while monotonic_fn() < deadline:
        try:
            sample = transport(timeout_s=request_timeout_s)
        except TimeoutError as exc:
            sample = CpuSample(
                ok=False,
                cpu_cores=None,
                error_kind=CpuProbeErrorKind.TIMEOUT.value,
                detail=str(exc),
                client_monotonic_s=monotonic_fn(),
            )
        except Exception as exc:  # noqa: BLE001 — probe must not crash window
            sample = CpuSample(
                ok=False,
                cpu_cores=None,
                error_kind=CpuProbeErrorKind.REQUEST_FAILED.value,
                detail=str(exc),
                client_monotonic_s=monotonic_fn(),
            )
        sample = _ensure_mono(sample, monotonic_fn)
        sample = _reject_invalid_ok_sample(sample)
        result.samples.append(sample)
        remaining = deadline - monotonic_fn()
        if remaining <= 0:
            break
        sleep_fn(min(sample_interval_s, remaining))
    result.summarize(
        min_samples=min_samples,
        min_fresh_samples=min_fresh_samples,
        max_error_poll_ratio=max_error_poll_ratio,
    )
    return result


def _ensure_mono(sample: CpuSample, monotonic_fn: Callable[[], float]) -> CpuSample:
    if sample.client_monotonic_s is not None:
        return sample
    return CpuSample(
        ok=sample.ok,
        cpu_cores=sample.cpu_cores,
        counter_scrape_ts=sample.counter_scrape_ts,
        rate_eval_ts=sample.rate_eval_ts,
        series_id=sample.series_id,
        error_kind=sample.error_kind,
        detail=sample.detail,
        client_monotonic_s=monotonic_fn(),
    )


def _reject_invalid_ok_sample(sample: CpuSample) -> CpuSample:
    if not sample.ok:
        return sample
    cores, err = sanitize_cpu_cores(sample.cpu_cores)
    if err:
        return CpuSample(
            ok=False,
            cpu_cores=None,
            counter_scrape_ts=sample.counter_scrape_ts,
            rate_eval_ts=sample.rate_eval_ts,
            series_id=sample.series_id,
            error_kind=err,
            detail=f"invalid cpu_cores={sample.cpu_cores!r}",
            client_monotonic_s=sample.client_monotonic_s,
        )
    return CpuSample(
        ok=True,
        cpu_cores=cores,
        counter_scrape_ts=sample.counter_scrape_ts,
        rate_eval_ts=sample.rate_eval_ts,
        series_id=sample.series_id,
        error_kind=None,
        detail=sample.detail,
        client_monotonic_s=sample.client_monotonic_s,
    )


def evaluate_cpu_windows(
    baseline: CpuWindowResult,
    during: CpuWindowResult,
    recovery: CpuWindowResult,
    thresholds: CpuThresholds,
) -> CpuEvaluationResult:
    reasons: list[str] = []
    for w in (baseline, during, recovery):
        if w.abort_reason:
            reasons.append(f"{w.name}:{w.abort_reason}")
    if reasons:
        return CpuEvaluationResult(verdict="inconclusive", reasons=reasons)

    b, d, r = baseline.mean_cpu_cores, during.mean_cpu_cores, recovery.mean_cpu_cores
    for label, val in (("baseline", b), ("during", d), ("recovery", r)):
        if not is_valid_cpu_cores(val):
            return CpuEvaluationResult(
                verdict="inconclusive",
                reasons=[f"{label}:invalid_or_missing_mean"],
                baseline_mean_cores=b,
                during_mean_cores=d,
                recovery_mean_cores=r,
            )

    assert b is not None and d is not None and r is not None
    impact = d - b
    recovery_delta = r - b
    if not math.isfinite(impact) or not math.isfinite(recovery_delta):
        return CpuEvaluationResult(
            verdict="inconclusive",
            reasons=["non_finite_delta"],
            impact_delta_cores=impact if math.isfinite(impact) else None,
            recovery_delta_cores=(
                recovery_delta if math.isfinite(recovery_delta) else None
            ),
            baseline_mean_cores=b,
            during_mean_cores=d,
            recovery_mean_cores=r,
        )
    if impact < thresholds.impact_min_delta_cores:
        reasons.append(
            f"cpu_impact_delta={impact:.6f}<{thresholds.impact_min_delta_cores}"
        )
        return CpuEvaluationResult(
            verdict="fail",
            reasons=reasons,
            impact_delta_cores=impact,
            recovery_delta_cores=recovery_delta,
            baseline_mean_cores=b,
            during_mean_cores=d,
            recovery_mean_cores=r,
        )
    if recovery_delta > thresholds.recovery_max_delta_cores:
        reasons.append(
            f"cpu_recovery_delta={recovery_delta:.6f}>{thresholds.recovery_max_delta_cores}"
        )
        return CpuEvaluationResult(
            verdict="fail",
            reasons=reasons,
            impact_delta_cores=impact,
            recovery_delta_cores=recovery_delta,
            baseline_mean_cores=b,
            during_mean_cores=d,
            recovery_mean_cores=r,
        )
    return CpuEvaluationResult(
        verdict="pass",
        reasons=[],
        impact_delta_cores=impact,
        recovery_delta_cores=recovery_delta,
        baseline_mean_cores=b,
        during_mean_cores=d,
        recovery_mean_cores=r,
    )


def counter_freshness_transport(
    inner: CpuTransport,
    *,
    seen_counter_scrapes: Optional[set[str]] = None,
) -> CpuTransport:
    """Freshness = distinct counter_scrape_ts (not rate eval time)."""
    seen = seen_counter_scrapes if seen_counter_scrapes is not None else set()

    def _call(*, timeout_s: float) -> CpuSample:
        sample = inner(timeout_s=timeout_s)
        if not sample.ok:
            return sample
        ts = sample.counter_scrape_ts
        if ts is None or ts == "":
            return CpuSample(
                ok=False,
                cpu_cores=sample.cpu_cores,
                counter_scrape_ts=ts,
                rate_eval_ts=sample.rate_eval_ts,
                series_id=sample.series_id,
                error_kind=CpuProbeErrorKind.MISSING_SERIES.value,
                detail="missing counter_scrape_ts (timestamp of counter series)",
                client_monotonic_s=sample.client_monotonic_s,
            )
        key = f"{sample.series_id or ''}|{ts}"
        if key in seen:
            return CpuSample(
                ok=False,
                cpu_cores=sample.cpu_cores,
                counter_scrape_ts=ts,
                rate_eval_ts=sample.rate_eval_ts,
                series_id=sample.series_id,
                error_kind=CpuProbeErrorKind.STALE_SAMPLE.value,
                detail="duplicate counter scrape timestamp (poll ≠ new scrape)",
                client_monotonic_s=sample.client_monotonic_s,
            )
        seen.add(key)
        return sample

    return _call


# Back-compat alias — delegates to counter freshness (not eval-ts dedupe).
def stale_aware_transport(
    inner: CpuTransport,
    *,
    seen_timestamps: Optional[set[str]] = None,
) -> CpuTransport:
    return counter_freshness_transport(inner, seen_counter_scrapes=seen_timestamps)


def propose_thresholds_from_baseline(
    baseline_mean_cores: float,
    *,
    cpu_limit_cores: float,
) -> CpuThresholds:
    """Draft thresholds from no-fault baseline — lock before inject; do not retune on fault."""
    if not is_valid_cpu_cores(baseline_mean_cores):
        raise ValueError("baseline_mean_cores must be finite and >= 0")
    impact = max(float(baseline_mean_cores) * 3.0, 0.05)
    headroom = max(0.0, cpu_limit_cores - float(baseline_mean_cores))
    if headroom > 0:
        impact = min(impact, max(headroom * 0.5, 0.05))
    recovery = max(float(baseline_mean_cores) * 2.0, 0.02)
    return CpuThresholds(
        impact_min_delta_cores=round(impact, 6),
        recovery_max_delta_cores=round(recovery, 6),
        min_samples_per_window=4,
        min_fresh_samples=3,
        max_error_poll_ratio=DEFAULT_MAX_ERROR_POLL_RATIO,
        rtt_impact_min_delta_ms=None,
    )


def select_single_series(
    results: Sequence[Mapping[str, Any]],
) -> tuple[Optional[Mapping[str, Any]], Optional[str]]:
    """Exactly one series required; else (None, error_kind)."""
    if not results:
        return None, CpuProbeErrorKind.MISSING_SERIES.value
    if len(results) > 1:
        return None, CpuProbeErrorKind.AMBIGUOUS_SERIES.value
    return results[0], None


def parse_prom_instant_sample(
    *,
    rate_result: Sequence[Mapping[str, Any]],
    timestamp_result: Sequence[Mapping[str, Any]],
) -> CpuSample:
    """Combine rate() value with timestamp(counter) for freshness.

    ``rate_result`` evaluation time is stored as ``rate_eval_ts`` only.
    Freshness uses ``timestamp_result`` value (counter last-sample time).
    """
    rate_row, rate_err = select_single_series(rate_result)
    if rate_err or rate_row is None:
        return CpuSample(
            ok=False,
            cpu_cores=None,
            error_kind=rate_err or CpuProbeErrorKind.MISSING_SERIES.value,
            detail="rate query series select failed",
        )
    ts_row, ts_err = select_single_series(timestamp_result)
    if ts_err or ts_row is None:
        return CpuSample(
            ok=False,
            cpu_cores=None,
            error_kind=ts_err or CpuProbeErrorKind.MISSING_SERIES.value,
            detail="timestamp(counter) series select failed",
        )
    rate_metric = rate_row.get("metric") or {}
    ts_metric = ts_row.get("metric") or {}
    rate_sid = series_id_from_metric(rate_metric)
    ts_sid = series_id_from_metric(ts_metric)
    # Compare pod/container/job/instance identity ignoring __name__
    def _core(sid: str) -> str:
        return "|".join(p for p in sid.split("|") if not p.startswith("__name__="))

    if _core(rate_sid) != _core(ts_sid):
        return CpuSample(
            ok=False,
            cpu_cores=None,
            series_id=rate_sid,
            error_kind=CpuProbeErrorKind.AMBIGUOUS_SERIES.value,
            detail=f"rate series {_core(rate_sid)} != timestamp series {_core(ts_sid)}",
        )
    rate_val = (rate_row.get("value") or [None, None])
    ts_val = (ts_row.get("value") or [None, None])
    rate_eval = rate_val[0]
    cores_raw = rate_val[1]
    counter_ts = ts_val[1]  # timestamp() returns the sample time as the *value*
    cores, err = sanitize_cpu_cores(cores_raw)
    if err:
        return CpuSample(
            ok=False,
            cpu_cores=None,
            counter_scrape_ts=str(counter_ts) if counter_ts is not None else None,
            rate_eval_ts=str(rate_eval) if rate_eval is not None else None,
            series_id=rate_sid,
            error_kind=err,
            detail=f"rate value invalid: {cores_raw!r}",
        )
    if counter_ts is None or counter_ts == "":
        return CpuSample(
            ok=False,
            cpu_cores=cores,
            rate_eval_ts=str(rate_eval) if rate_eval is not None else None,
            series_id=rate_sid,
            error_kind=CpuProbeErrorKind.MISSING_SERIES.value,
            detail="timestamp(counter) empty",
        )
    return CpuSample(
        ok=True,
        cpu_cores=cores,
        counter_scrape_ts=str(counter_ts),
        rate_eval_ts=str(rate_eval) if rate_eval is not None else None,
        series_id=rate_sid,
    )


# Locked PromQL templates (Option A / rate[2m]).
PROM_RATE_QUERY = (
    'rate(container_cpu_usage_seconds_total{{namespace="default",pod="{pod}",'
    'container="server"}}[2m])'
)
PROM_COUNTER_TIMESTAMP_QUERY = (
    'timestamp(container_cpu_usage_seconds_total{{namespace="default",pod="{pod}",'
    'container="server"}})'
)
