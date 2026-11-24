"""One verdict for a whole batch: per stage, per service and overall, from the rows the runner recorded."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

ORDER = ["ABORTED", "FAIL", "ERROR", "BLOCKED", "NO_TARGET", "PARTIAL", "INCONCLUSIVE", "PASS"]


def worst(outcomes: List[Optional[str]]) -> Optional[str]:
    """A group is only as good as its worst member. An unknown outcome counts as INCONCLUSIVE."""
    known = [o for o in outcomes if o]
    if not known:
        return None
    return min(known, key=lambda o: ORDER.index(o) if o in ORDER else ORDER.index("INCONCLUSIVE"))


def batch_verdict(*, name: str, content_id: str, outcome: str, stopped: Optional[str],
                  rows: List[Dict[str, Any]], not_run: List[Dict[str, Any]]) -> Dict[str, Any]:
    """``rows`` are the steps that were attempted; ``not_run`` the steps dropped after the batch stopped.

    The overall outcome is the runner's (the stage that stopped the batch, or ABORTED on HALT): a batch
    that stopped early is never reported as PASS, even if every step that ran passed.
    """
    stages: Dict[int, Dict[str, Any]] = {}
    for row in [*rows, *({**r, "outcome": "NOT_RUN"} for r in not_run)]:
        stage = stages.setdefault(row["stage"], {"stage": row["stage"], "mode": row.get("mode") or "chain", "steps": []})
        stage["steps"].append({key: row.get(key) for key in ("step", "name", "target", "run_id", "outcome", "effect",
                                                            "recovery", "cleanup", "reason")})
    for stage in stages.values():
        ran = [s["outcome"] for s in stage["steps"] if s["outcome"] != "NOT_RUN"]
        stage["outcome"] = worst(ran) or "NOT_RUN"

    services: Dict[str, Dict[str, Any]] = {}
    for stage in sorted(stages.values(), key=lambda s: s["stage"]):
        for step in stage["steps"]:
            service = services.setdefault(step["target"], {"target": step["target"], "results": []})
            service["results"].append({"stage": stage["stage"], "name": step["name"], "outcome": step["outcome"]})
    for service in services.values():
        ran = [r["outcome"] for r in service["results"] if r["outcome"] != "NOT_RUN"]
        service["outcome"] = worst(ran) or "NOT_RUN"

    ordered = sorted(stages.values(), key=lambda s: s["stage"])
    passed = sum(1 for s in ordered if s["outcome"] == "PASS")
    headline = f"{outcome}: {passed} of {len(ordered)} stage(s) passed"
    if stopped:
        headline += f"; {stopped}"
    if not_run:
        headline += f"; {len(not_run)} step(s) not run"
    return {"batch": name, "content_id": content_id, "outcome": outcome, "headline": headline,
            "stopped": stopped, "stages": ordered, "services": list(services.values())}
