import asyncio

import pytest
from fastapi import HTTPException

from chaosgen.evaluation import run_baseline

H = 3600
START = 100 * H


def _analyze(dirty_ends, calls, fail=None):
    """A fake Analyze: the candidate baseline ending at end = start + 2 h has user impact when end is in dirty_ends."""
    async def analyze(minutes, start, baseline_end):
        calls.append((minutes, start, baseline_end))
        if fail is not None:
            raise fail
        windows = [{"service": "frontend", "signal": "latency_p95"}] if start + 2 * H in dirty_ends else []
        return {"user_impact": {"windows": windows}}
    return analyze


def _choose(analyze):
    return asyncio.run(run_baseline.choose(analyze, START, 2))


def test_a_quiet_lookback_is_kept():
    calls = []
    result = _choose(_analyze(set(), calls))
    assert (result["status"], result["end"]) == ("clean", START)
    assert calls == [(120, START - 2 * H, START - 2 * H)]  # the candidate against the 2 h before it


def test_an_incident_right_before_the_run_moves_the_baseline_back():
    """Track A/B: the misconfiguration was in the 2 h before the scenario run, and the audit log does not know it."""
    calls = []
    result = _choose(_analyze({START}, calls))
    assert (result["status"], result["end"]) == ("moved", START - 2 * H)
    assert result["skipped"] == [{"end": START, "impact": ["frontend latency p95"]}]
    assert "frontend latency p95" in result["detail"]


def test_impact_in_every_candidate_keeps_the_run_start_and_says_so():
    calls = []
    result = _choose(_analyze({START - k * 2 * H for k in range(run_baseline.STEPS)}, calls))
    assert (result["status"], result["end"], len(calls)) == ("contaminated", START, run_baseline.STEPS)
    assert "understated" in result["detail"]


def test_a_refused_check_falls_back_to_the_lookback():
    result = _choose(_analyze(set(), [], fail=HTTPException(429, "Another analysis is running")))
    assert (result["status"], result["end"]) == ("unchecked", START)
    assert "Another analysis is running" in result["detail"]


def test_a_programming_error_is_not_swallowed():
    with pytest.raises(KeyError):
        _choose(_analyze(set(), [], fail=KeyError("bug")))
