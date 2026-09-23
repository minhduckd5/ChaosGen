"""PR5 offline CPU probe tests — counter freshness, NaN, recovery lag; no live inject."""

from __future__ import annotations

import math

import pytest

from chaosgen.lab.pr5_cpu_probe import (
    CpuProbeErrorKind,
    CpuSample,
    CpuThresholds,
    CpuWindowResult,
    DEFAULT_TIMELINE_OPTION_A,
    RateWindowTimeline,
    collect_cpu_window,
    counter_freshness_transport,
    evaluate_cpu_windows,
    parse_prom_instant_sample,
    propose_thresholds_from_baseline,
    sanitize_cpu_cores,
    select_single_series,
)


def test_collect_window_marks_timeout():
    def boom(*, timeout_s: float) -> CpuSample:
        raise TimeoutError("prom timeout")

    w = collect_cpu_window(
        boom,
        name="baseline",
        duration_s=0.01,
        sample_interval_s=0.001,
        request_timeout_s=0.01,
        min_samples=1,
        min_fresh_samples=1,
        sleep_fn=lambda _s: None,
    )
    assert w.samples[0].error_kind == CpuProbeErrorKind.TIMEOUT.value
    assert w.abort_reason == CpuProbeErrorKind.TIMEOUTS_DOMINATE.value


def test_timeouts_dominate_even_with_some_ok():
    n = {"i": 0}

    def mixed(*, timeout_s: float) -> CpuSample:
        n["i"] += 1
        if n["i"] <= 2:
            return CpuSample(
                ok=True,
                cpu_cores=0.01,
                counter_scrape_ts=f"T{n['i']}",
                series_id="job=j|instance=i|...",
            )
        raise TimeoutError("slow")

    # Force many polls: duration large relative to sleep=0 → many timeouts
    calls = {"c": 0}

    def clock():
        calls["c"] += 1
        # 10 iterations then past deadline
        return 0.0 if calls["c"] <= 20 else 100.0

    sleeps: list[float] = []

    w = collect_cpu_window(
        counter_freshness_transport(mixed),
        name="during",
        duration_s=1.0,
        sample_interval_s=0.0,
        request_timeout_s=0.01,
        min_samples=4,
        min_fresh_samples=2,
        max_error_poll_ratio=0.5,
        sleep_fn=lambda s: sleeps.append(s),
        monotonic_fn=clock,
    )
    assert w.timeout_count >= w.fresh_count
    assert w.abort_reason == CpuProbeErrorKind.TIMEOUTS_DOMINATE.value


def test_poll_without_new_scrape_does_not_increase_fresh_count():
    """Many polls, same counter scrape ts → only one fresh."""

    def fixed(*, timeout_s: float) -> CpuSample:
        return CpuSample(
            ok=True,
            cpu_cores=0.01,
            counter_scrape_ts="1000.0",  # counter timestamp()
            rate_eval_ts=str(2000.0 + timeout_s),  # eval time changes every poll
            series_id="job=k3s|instance=x|namespace=default|pod=p|container=server",
        )

    transport = counter_freshness_transport(fixed)
    samples = [transport(timeout_s=float(i)) for i in range(10)]
    fresh = [s for s in samples if s.ok]
    stale = [s for s in samples if s.error_kind == CpuProbeErrorKind.STALE_SAMPLE.value]
    assert len(fresh) == 1
    assert len(stale) == 9


def test_rate_eval_ts_change_alone_is_not_fresh():
    """Regression: advancing rate evaluation time must not count as new scrape."""
    seen: set[str] = set()
    transport = counter_freshness_transport(
        lambda *, timeout_s: CpuSample(
            ok=True,
            cpu_cores=0.02,
            counter_scrape_ts="555.0",
            rate_eval_ts=str(9000 + timeout_s),
            series_id="sid",
        ),
        seen_counter_scrapes=seen,
    )
    assert transport(timeout_s=1).ok is True
    assert transport(timeout_s=2).ok is False


def test_ambiguous_series_rejected():
    sample = parse_prom_instant_sample(
        rate_result=[
            {"metric": {"pod": "a", "container": "server", "job": "j"}, "value": [1, "0.1"]},
            {"metric": {"pod": "b", "container": "server", "job": "j"}, "value": [1, "0.2"]},
        ],
        timestamp_result=[
            {"metric": {"pod": "a", "container": "server", "job": "j"}, "value": [1, "100"]},
        ],
    )
    assert sample.ok is False
    assert sample.error_kind == CpuProbeErrorKind.AMBIGUOUS_SERIES.value


def test_parse_prom_uses_counter_timestamp_not_rate_eval():
    sample = parse_prom_instant_sample(
        rate_result=[
            {
                "metric": {
                    "job": "k3s-cadvisor-worker2",
                    "instance": "10.50.1.210:6443",
                    "namespace": "default",
                    "pod": "cartservice-x",
                    "container": "server",
                },
                "value": [9999.0, "0.05"],  # eval ts
            }
        ],
        timestamp_result=[
            {
                "metric": {
                    "job": "k3s-cadvisor-worker2",
                    "instance": "10.50.1.210:6443",
                    "namespace": "default",
                    "pod": "cartservice-x",
                    "container": "server",
                },
                "value": [9999.0, "1234.5"],  # timestamp() value = scrape time
            }
        ],
    )
    assert sample.ok is True
    assert sample.counter_scrape_ts == "1234.5"
    assert sample.rate_eval_ts == "9999.0"
    assert sample.cpu_cores == pytest.approx(0.05)


def test_nan_sample_rejected_in_collect():
    def nan_ok(*, timeout_s: float) -> CpuSample:
        return CpuSample(
            ok=True,
            cpu_cores=float("nan"),
            counter_scrape_ts="1",
            series_id="s",
        )

    w = collect_cpu_window(
        counter_freshness_transport(nan_ok),
        name="baseline",
        duration_s=0.01,
        sample_interval_s=0.001,
        request_timeout_s=0.01,
        min_samples=1,
        min_fresh_samples=1,
        sleep_fn=lambda _s: None,
    )
    assert w.samples[0].ok is False
    assert w.samples[0].error_kind == CpuProbeErrorKind.INVALID_VALUE.value


def test_nan_mean_cannot_pass_evaluate():
    thr = CpuThresholds(
        impact_min_delta_cores=0.05,
        recovery_max_delta_cores=0.02,
        min_samples_per_window=1,
        min_fresh_samples=1,
    )

    def win(name: str, mean: float) -> CpuWindowResult:
        w = CpuWindowResult(name=name)
        w.mean_cpu_cores = mean
        w.fresh_count = 4
        w.samples = [
            CpuSample(ok=True, cpu_cores=0.01, counter_scrape_ts=f"{name}-{i}")
            for i in range(4)
        ]
        return w

    # Bypass summarize — inject NaN means directly (the bug path)
    result = evaluate_cpu_windows(
        win("baseline", float("nan")),
        win("during", 0.2),
        win("recovery", 0.01),
        thr,
    )
    assert result.verdict == "inconclusive"
    assert result.verdict != "pass"


def test_inf_delta_inconclusive():
    thr = CpuThresholds(impact_min_delta_cores=0.05, recovery_max_delta_cores=0.02)

    def win(name: str, mean: float) -> CpuWindowResult:
        w = CpuWindowResult(name=name)
        w.mean_cpu_cores = mean
        w.samples = [CpuSample(ok=True, cpu_cores=mean, counter_scrape_ts=f"{name}-0")]
        w.fresh_count = 1
        return w

    # inf - finite is inf; must not PASS
    r = evaluate_cpu_windows(
        win("baseline", 0.01),
        win("during", float("inf")),
        win("recovery", 0.01),
        thr,
    )
    assert r.verdict == "inconclusive"


def test_sanitize_rejects_negative():
    v, err = sanitize_cpu_cores(-0.1)
    assert v is None
    assert err == CpuProbeErrorKind.INVALID_VALUE.value


def test_evaluate_pass_and_fail():
    def window(name: str, mean: float) -> CpuWindowResult:
        w = CpuWindowResult(name=name)
        w.samples = [
            CpuSample(ok=True, cpu_cores=mean, counter_scrape_ts=f"{name}-{i}")
            for i in range(4)
        ]
        w.summarize(min_samples=4, min_fresh_samples=3)
        return w

    thr = CpuThresholds(
        impact_min_delta_cores=0.05,
        recovery_max_delta_cores=0.02,
        min_samples_per_window=4,
        min_fresh_samples=3,
    )
    assert (
        evaluate_cpu_windows(
            window("baseline", 0.01),
            window("during", 0.12),
            window("recovery", 0.015),
            thr,
        ).verdict
        == "pass"
    )
    fail = evaluate_cpu_windows(
        window("baseline", 0.01),
        window("during", 0.02),
        window("recovery", 0.015),
        thr,
    )
    assert fail.verdict == "fail"


def test_recovery_lag_fixed_deadline_option_a():
    tl = DEFAULT_TIMELINE_OPTION_A
    assert tl.fault_duration_s == 120.0
    assert tl.rate_window_s == 120.0
    assert tl.recovery_lag_s == 150.0  # 2m + 30s scrape allowance
    cleanup_mono = 1000.0
    deadline = tl.recovery_start_deadline_mono(cleanup_mono)
    assert deadline == 1150.0
    # Must not be "wait until PASS" — fixed offset only
    assert deadline - cleanup_mono == tl.recovery_lag_s


def test_propose_thresholds_not_load_percent():
    thr = propose_thresholds_from_baseline(0.001, cpu_limit_cores=0.3)
    assert thr.impact_min_delta_cores < 0.5
    assert thr.impact_min_delta_cores >= 0.05
    assert thr.max_error_poll_ratio == 0.5
