"""Recent audit events — reuses AuditStore / iter_jsonl (A9)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from chaosgen.storage.audit import AuditStore

router = APIRouter(prefix="/v1", tags=["audit"])


@router.get("/audit/recent")
def audit_recent(limit: int = Query(50, ge=1, le=500)) -> dict[str, Any]:
    store = AuditStore()
    events = store.read_events()
    events.sort(key=lambda e: str(e.timestamp), reverse=True)
    if limit < len(events):
        events = events[:limit]
    return {
        "count": len(events),
        "events": [e.model_dump(mode="json") for e in events],
    }


@router.get(
    "/audit/summary",
    summary="Counted audit summary for filter tabs",
    description=(
        "pass/fail/partial/inconclusive count run verdicts (event_type 'verdict') only; "
        "success/failure/aborted/blocked count the outcome of every other event."
    ),
)
def audit_summary() -> dict[str, int]:
    events = AuditStore().read_events()
    verdicts = ("pass", "fail", "partial", "inconclusive")
    operations = ("success", "failure", "aborted", "blocked")
    counts = dict.fromkeys(verdicts + operations, 0)
    no_target = 0

    for ev in events:
        outcome = (ev.outcome or "").lower()
        if ev.event_type == "verdict":
            if outcome in verdicts:
                counts[outcome] += 1
        elif outcome in operations:
            counts[outcome] += 1
        if "no_target" in (ev.notes or "").lower():
            no_target += 1

    return {"all": len(events), "total": len(events), **counts, "no_target": no_target}
