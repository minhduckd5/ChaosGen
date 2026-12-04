"""A clean baseline for a run-window Analyze.

The run window is compared with the hours right before the run. When those hours hold an incident nobody injected
through AIO (Track A's small heap, Track B's CPU limit: the audit log only drops AIO's own faults), the baseline's
limits rise with it and the run's own impact can hide. Each candidate baseline is therefore analyzed first, against
the hours before it; the first one without user impact of its own is used, walking back one baseline length at a time.
"""

from __future__ import annotations

import time
from typing import Any, Awaitable, Callable, Dict, List

STEPS = 3  # the run start and two earlier baselines: with 2 h baselines, back to 6 h before the run

# (observation_minutes, observation_start, baseline_end) -> Analyze report
Analyze = Callable[[int, int, int], Awaitable[Dict[str, Any]]]


def _impact(report: Dict[str, Any]) -> List[str]:
    return sorted({f"{w['service']} {w['signal'].replace('_', ' ')}"
                   for w in (report.get("user_impact") or {}).get("windows") or []})


def _clock(epoch: int) -> str:
    return time.strftime("%H:%M UTC", time.gmtime(epoch))


async def choose(analyze: Analyze, run_start: int, hours: int) -> Dict[str, Any]:
    """{end, status, detail, skipped}: status clean (the hours before the run), moved (an earlier baseline),
    contaminated (every candidate had user impact; the run start is kept) or unchecked (a candidate could not be read)."""
    length = hours * 3600
    skipped: List[Dict[str, Any]] = []
    for step in range(STEPS):
        end = run_start - step * length
        try:
            impact = _impact(await analyze(hours * 60, end - length, end - length))
        except Exception as exc:  # an HTTP refusal (busy, unreachable, retention): keep the plain lookback and say so
            if not hasattr(exc, "status_code"):
                raise
            detail = getattr(exc, "detail", None) or str(exc)
            return {"end": run_start, "status": "unchecked", "skipped": skipped,
                    "detail": f"The baseline before {_clock(end)} could not be checked ({detail}); the {hours} h before the run are used."}
        if not impact:
            if step == 0:
                return {"end": end, "status": "clean", "skipped": skipped,
                        "detail": f"The {hours} h before the run had no user impact of their own."}
            moved = "; ".join(f"the {hours} h before {_clock(s['end'])} had user impact ({', '.join(s['impact'])})" for s in skipped)
            return {"end": end, "status": "moved", "skipped": skipped,
                    "detail": f"Baseline moved back to the {hours} h before {_clock(end)}: {moved}."}
        skipped.append({"end": end, "impact": impact})
    return {"end": run_start, "status": "contaminated", "skipped": skipped,
            "detail": f"Every baseline back to {_clock(run_start - STEPS * length)} had user impact of its own; the {hours} h "
                      "before the run are used, so this run's impact may be understated."}
