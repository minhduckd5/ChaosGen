"""One verdict for a whole batch: per stage, per service and overall, from the rows the runner recorded."""

from __future__ import annotations

import time

from typing import Any, Dict, List, Optional

ORDER = ["ABORTED", "FAIL", "ERROR", "BLOCKED", "NO_TARGET", "INCONCLUSIVE", "PASS"]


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


# --- the thesis question for a Kubernetes batch: what did users feel? Stored values resilient / recovered / collapsed
# are shown as unaffected / recovered / still affected (renamed for display 2026-12-13; values and logic unchanged) ---
# Step outcomes say whether the fault did what it should and was cleaned up. They do not say what users felt:
# Track B (2026-12-04) killed the only productcatalogservice pod, every step PASSed, and frontend errors ran for 2 min.
EFFECT_LEAD_SECONDS = 60     # same window shape as a Bare Metal run (host_fault_verdict.effect_window)
EFFECT_TAIL_SECONDS = 300
MIN_EFFECT_MINUTES = 5
_UNTESTED = ("ABORTED", "BLOCKED", "NO_TARGET", "ERROR", "INCONCLUSIVE")  # no answer: kept out of the class, as on Bare Metal
RESILIENCE_TEXT = {
    "resilient": "Users saw no impact during the batch or after it, and every step recovered.",
    "recovered": "Users were affected, and the system came back by itself before the run window closed.",
    "collapsed": "Users were still affected when the run window closed, or a step failed its recovery check.",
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
    felt = impact_class(effect)
    if felt:
        return felt
    crashed = crashed_unseen(effect)
    if crashed:
        return {"class": "untested", "reason": crashed}
    return {"class": "resilient", "reason": RESILIENCE_TEXT["resilient"]}


# faults that restart their target on purpose: a restart in their window is the fault, not a crash
RESTARTING_FAULTS = frozenset({"process_kill", "node_failure", "service_failure", "pod_failure", "container_kill"})


def crashed_unseen(effect: Optional[Dict[str, Any]]) -> Optional[str]:
    """Why "no user impact" cannot be claimed: a target restarted during faults that do not restart it, so it crashed,
    and users were not seen to suffer only because too few requests came. School monolith 8ab966a46042 (2026-12-11):
    the app was OOM-killed under a 1.5Gi memory stress, traffic over the window stayed at 0.8x (comparable), and Analyze
    triaged the restart TRANSIENT for lack of user impact. None when no restart was recorded, when a fault was meant
    to restart the target, or when the batch's faults are unknown (run windows read before 2026-12-11)."""
    restarts = (effect or {}).get("target_restarts") or []
    if not restarts or (effect or {}).get("restart_planned") is not False:
        return None
    where = ", ".join(sorted({f"{r['unit']} ({r['signal'].replace('_', ' ')}"
                              + (f", {_clock(r['minute_end'] - 60)} UTC)" if r.get("minute_end") else ")")
                              for r in restarts}))
    return (f"The target restarted during a fault that does not restart it: {where}. It crashed, and no user impact "
            "showed only because too few requests came to fail. A crash of a serving unit is user impact, so "
            "resilience was not tested.")


def impact_class(effect: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """{class, reason, summary} from the run-window user impact (recovered or collapsed), or None when users saw none.
    Shared by Kubernetes and Bare Metal runs, so the same impact gives the same class in every environment. The reason
    gives each window's size and timing, so the operator can tell a short warm-up tail from users still failing; the
    summary is its first sentence without the details, for text that already sits beside the reason."""
    impact = sorted(effect.get("impact_windows") or [], key=lambda w: w["first_minute_end"])
    if effect.get("status") != "observed" or not impact:
        return None
    window = effect["window"]
    close = window["observation_start"] + window["observation_minutes"] * 60
    faults = effect.get("faults") or []
    still = [w for w in impact if w["last_minute_end"] >= close]
    if still:
        ended = [w for w in impact if w["last_minute_end"] < close]
        head = f"Users were still affected when the run window closed at {_clock(close)} UTC"
        reason = f"{head}: " + "; ".join(_describe(w, faults) for w in still) + "."
        if ended:
            reason += " Earlier, and ended inside the window: " + "; ".join(_describe(w, faults) for w in ended) + "."
        where = ", ".join(f"{w['service']} {w['signal'].replace('_', ' ')}" for w in still)
        return {"class": "collapsed", "reason": reason, "summary": f"{head} ({where})."}
    minutes = sum(_minutes(w) for w in impact)
    head = f"Users were affected ({minutes} impact minute(s)) and it ended before the run window closed at {_clock(close)} UTC"
    return {"class": "recovered", "reason": f"{head}: " + "; ".join(_describe(w, faults) for w in impact) + ".",
            "summary": f"{head}."}


def _clock(epoch: float) -> str:
    return time.strftime("%H:%M", time.gmtime(epoch))


def _minutes(w: Dict[str, Any]) -> int:
    return int(w.get("minutes") or (w["last_minute_end"] - w["first_minute_end"]) // 60 + 1)


def _amount(signal: str, value: float) -> str:
    """Latency in ms or s; error rates per minute (readable at lab traffic) with the per-second rate the pages show."""
    if signal.startswith("latency"):
        return f"{value * 1000:.0f} ms" if value < 1 else f"{value:.2f} s"
    return f"{value * 60:.2g}/min ({value:.3g}/s)"


def _after(seconds: float) -> str:
    return f"{round(seconds)} s" if seconds < 90 else f"{round(seconds / 60)} min"


def _describe(w: Dict[str, Any], faults: List[Dict[str, Any]]) -> str:
    """One impact window: where, when, how big against normal, and when it started relative to the faults."""
    signal = w["signal"]
    start = w["first_minute_end"] - 60
    text = (f"{w['service']} {signal.replace('_', ' ')} {_clock(start)}–{_clock(w['last_minute_end'])} UTC "
            f"({_minutes(w)} min), peak {_amount(signal, w['peak'])}")
    normal, limit = w.get("baseline_p95"), w.get("material_limit")
    if normal is not None and limit is not None:
        if normal > 0:
            ratio = w["peak"] / normal
            text += f", {ratio:.1f}x" if ratio < 10 else f", {ratio:.0f}x"
            text += f" the normal {_amount(signal, normal)}"
        else:
            text += f", normal {_amount(signal, normal)}"
        text += f", counted as impact above {_amount(signal, limit)}"
    return text + _timing(start, w["last_minute_end"], faults)


def _timing(start: int, last: int, faults: List[Dict[str, Any]]) -> str:
    """Impact windows are whole minutes, so a start is known to within a minute."""
    if not faults:
        return ""
    during = [f for f in faults if f["start"] < last and f["end"] > start]
    if during:
        return ", during " + " and ".join(f"{f['name']} ({_clock(f['start'])}–{_clock(f['end'])})" for f in during)
    before = [f for f in faults if f["end"] <= start]
    if not before:
        return ", before the first fault started"
    last_fault = max(before, key=lambda f: f["end"])
    return f", began about {_after(start - last_fault['end'])} after {last_fault['name']} ended ({_clock(last_fault['end'])})"
