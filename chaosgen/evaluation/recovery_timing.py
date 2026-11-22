"""Recovery timed from injection. Scrapes bound it, so the result is an interval."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Callable, Optional

SCRAPE_GRACE_SECONDS = 45  # the lab scrapes readiness every 30 s


@dataclass(frozen=True)
class Recovery:
    status: str  # pass | fail | inconclusive
    detail: str
    observed: Optional[float] = None


def classify(samples: list[tuple[float, float]], holds: Callable[[float], bool],
             since: float, window: float, fresh_after: float) -> Optional[Recovery]:
    """None means a later sample is still needed."""
    points = sorted((t, v) for t, v in samples if t >= since and math.isfinite(v))
    if not points:
        return None
    last_t, last_v = points[-1]
    bad = [t for t, v in points if not holds(v)]
    if not holds(last_v):
        if last_t - since < window:
            return None
        return Recovery("fail", f"not recovered {last_t - since:.0f}s after injection (limit {window:.0f}s)", last_v)
    if last_t < fresh_after:
        return None  # a sample from before the fault ended proves nothing about the end state
    if not bad:
        return Recovery("pass", f"no breach sampled from injection to {last_t - since:.0f}s after it", last_v)
    low = bad[-1] - since
    high = next(t for t, _ in points if t > bad[-1]) - since
    measured = f"recovered between {low:.0f}s and {high:.0f}s after injection (limit {window:.0f}s)"
    if high <= window:
        return Recovery("pass", measured, last_v)
    if low >= window:
        return Recovery("fail", measured, last_v)
    return Recovery("inconclusive", f"{measured}; the scrape interval cannot decide it", last_v)


def pause(seconds: float, stop: Optional[Callable[[], bool]], sleep: Callable[[float], None] = time.sleep) -> None:
    """Sleep, but return within 0.2 s of a stop request."""
    if stop is None:
        sleep(seconds)
        return
    remaining = seconds
    while remaining > 0 and not stop():
        sleep(min(remaining, 0.2))
        remaining -= 0.2


def measure(read: Callable[[float, float], list[tuple[float, float]]], holds: Callable[[float], bool],
            since: float, window: float, interval: float,
            clock: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep,
            *, stop: Optional[Callable[[], bool]] = None) -> Recovery:
    fresh_after = clock()
    deadline = max(since + window, fresh_after) + SCRAPE_GRACE_SECONDS
    while True:
        if stop is not None and stop():
            return Recovery("inconclusive", "verification stopped by an abort")
        now = clock()
        result = classify(read(since, now), holds, since, window, fresh_after)
        if result is not None:
            return result
        if now >= deadline:
            return Recovery("inconclusive", "no Prometheus sample was fresh enough to time recovery")
        pause(max(interval, 1.0), stop, sleep)
