"""Read-only smoke planning with one explicitly scoped holdout exception.

Does not modify strict lab admission or perform network I/O.
"""

import math
from dataclasses import dataclass

from chaosgen.ingestion.lab_domain_bundle import PROTECTED

CADENCE = 60
FEATURE_HISTORY = 6 * CADENCE
MAX_SELECTOR_LOOKBACK = 300
TOTAL_SUPPORT = FEATURE_HISTORY + MAX_SELECTOR_LOOKBACK


@dataclass(frozen=True)
class SmokeWindow:
    session: int
    start: float
    end: float
    query_start: float
    earliest_support: float
    holdout_overlap: bool


def sequence_windows(now):
    if not math.isfinite(now):
        raise ValueError("Finite current time required")
    end = math.floor(now / CADENCE) * CADENCE
    first_start = max(b for _, b in PROTECTED) + TOTAL_SUPPORT
    second_start = end - 168 * 3600
    if first_start >= end:
        raise ValueError("No post-holdout analysis interval available")
    return tuple(SmokeWindow(session, start, end, start - FEATURE_HISTORY,
                             start - TOTAL_SUPPORT,
                             any(start - TOTAL_SUPPORT < b and a < end for a, b in PROTECTED))
                 for session, start in ((1, first_start), (2, second_start)))


def plan_queries(window, queries, *, holdout_exception_session=None):
    """Bound implicit support and preserve 60s sampling, up to six hours/chunk.

    The caller may pass the owner-approved exception only for session 2. No
    global protected range or strict collector behavior is changed.
    """
    if window.holdout_overlap and not (window.session == 2 and holdout_exception_session == 2):
        raise PermissionError("This smoke session has no holdout exception")
    planned = []
    for query in queries:
        lookback = query["lookback_seconds"]
        if not 0 <= lookback <= MAX_SELECTOR_LOOKBACK:
            raise ValueError("Query exceeds planned source support")
        start = window.query_start
        while start < window.end:
            end = min(start + 6 * 3600, window.end)
            planned.append({**query, "start": start, "end": end - CADENCE,
                            "step": CADENCE, "support_start": start - lookback})
            start = end
    return planned
