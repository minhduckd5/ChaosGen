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


# --- the thesis question for a Kubernetes batch: did the system survive, recover or collapse ---
# Step outcomes say whether the fault did what it should and was cleaned up. They do not say what users felt:
# Track B (2026-12-04) killed the only productcatalogservice pod, every step PASSed, and frontend errors ran for 2 min.
EFFECT_LEAD_SECONDS = 60     # same window shape as a Bare Metal run (host_fault_verdict.effect_window)
EFFECT_TAIL_SECONDS = 300
MIN_EFFECT_MINUTES = 5
_UNTESTED = ("ABORTED", "BLOCKED", "NO_TARGET", "ERROR")
RESILIENCE_TEXT = {
    "resilient": "Users saw no impact during the batch or after it, and every step recovered.",
    "recovered": "Users were affected, and the system came back by itself before the run window closed.",
    "collapsed": "The system did not come back: a step failed its recovery check, or users were still affected when "
                 "the run window closed.",
    "untested": "The batch did not run to a usable answer, so resilience was not tested.",
    "not_judged": "The run-window evidence is not available yet, so resilience is not judged.",
}


def _ran(verdict: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [s for stage in verdict.get("stages") or [] for s in stage["steps"] if s.get("run_id") and s["outcome"] != "NOT_RUN"]


def run_span(verdict: Dict[str, Any], runs: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """First fault start to the last run stop, from the audited runs of the steps that ran."""
    ids = {s["run_id"] for s in _ran(verdict)}
    mine = [r for r in runs if r["run_id"] in ids]
    if not mine:
        return None
    return {"start": min(r["start"] for r in mine), "end": max(r["end"] for r in mine),
            "closed": all(r["closed"] for r in mine), "infra_ids": sorted({r["infra_id"] for r in mine if r.get("infra_id")})}


def fault_spans(verdict: Dict[str, Any], runs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Each step that ran, with its audited start and stop, for the Verdict page's timeline (one lane per fault)."""
    audited = {r["run_id"]: r for r in runs}
    spans = [{"name": s["name"], "target": s.get("target"), "start": audited[s["run_id"]]["start"],
              "end": audited[s["run_id"]]["end"], "closed": audited[s["run_id"]]["closed"]}
             for s in _ran(verdict) if s["run_id"] in audited]
    return sorted(spans, key=lambda f: (f["start"], f["name"]))


def effect_window(span: Dict[str, Any]) -> Dict[str, int]:
    start = (int(span["start"]) - EFFECT_LEAD_SECONDS) // 60 * 60
    end = int(span["end"]) + EFFECT_TAIL_SECONDS
    return {"observation_start": start, "observation_minutes": max(MIN_EFFECT_MINUTES, -(-(end - start) // 60)),
            "baseline_end": start}


def targets(verdict: Dict[str, Any]) -> List[str]:
    """Service names of the steps that ran ('default/productcatalogservice' -> 'productcatalogservice')."""
    return sorted({str(s["target"]).rsplit("/", 1)[-1] for s in _ran(verdict) if s.get("target")})


def resilience(verdict: Dict[str, Any], effect: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """{class, reason}: untested and a failed recovery come from the steps; otherwise the run-window user impact decides."""
    ran = _ran(verdict)
    if verdict.get("outcome") in _UNTESTED or not ran:
        return {"class": "untested", "reason": RESILIENCE_TEXT["untested"]}
    failed = [s["name"] for s in ran if s.get("recovery") == "fail"]
    if failed:
        return {"class": "collapsed", "reason": f"{', '.join(failed)} failed the recovery check."}
    if not effect or effect.get("status") not in ("observed", "none"):
        detail = (effect or {}).get("detail")
        return {"class": "not_judged", "reason": RESILIENCE_TEXT["not_judged"] + (f" {detail}" if detail else "")}
    return impact_class(effect) or {"class": "resilient", "reason": RESILIENCE_TEXT["resilient"]}


def impact_class(effect: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """{class, reason} from the run-window user impact (recovered or collapsed), or None when users saw none. Shared by
    Kubernetes and Bare Metal runs, so the same impact gives the same class in every environment."""
    impact = effect.get("impact_windows") or []
    if effect.get("status") != "observed" or not impact:
        return None
    window = effect["window"]
    close = window["observation_start"] + window["observation_minutes"] * 60
    where = ", ".join(f"{w['service']} {w['signal']}" for w in impact)
    if any(w["last_minute_end"] >= close for w in impact):
        return {"class": "collapsed", "reason": f"Users were still affected when the run window closed ({where})."}
    minutes = sum((w["last_minute_end"] - w["first_minute_end"]) // 60 + 1 for w in impact)
    return {"class": "recovered",
            "reason": f"Users were affected ({where}; {minutes} impact minute(s)) and it ended before the run window closed."}
