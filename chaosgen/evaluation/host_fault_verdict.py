"""Operational verdict of one Bare Metal fault, derived from its receipt (chaosgen/lab/host_fault_executor.py).

The receipt is the only record, so the verdict is rebuilt from it on request instead of being stored twice.
Resilience (the thesis question "what did users feel"; the values below are stored, and shown as unaffected /
recovered / still affected for resilient / recovered / collapsed since 2026-12-13, logic unchanged):
  resilient  - no abort, and every recovery poll after the revert was healthy
  recovered  - it broke (an abort, or unhealthy polls after the revert) and came back within the recovery window
  collapsed  - it was not healthy again within the recovery window
  untested   - the fault never ran, or ran without a usable answer (blocked, failure, operator halt, host unreachable,
               or no traffic at any entry point through the whole recovery window: the client stopped, so recovery
               was not measured)
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional

from chaosgen.evaluation.expectation_verdict import ExpectationCheckResult, ExpectationVerdictReport
from chaosgen.schemas.scenarios import ExperimentVerdict

RUN_ID = re.compile(r"[0-9a-f]{16}")
MEASURED_ABORTS = ("error share", "non-target")  # aborts that are themselves an answer: the claim failed during the fault
_UNTESTED_ABORTS = ("operator halt", "target host", "scenario stopped")  # the run stopped for a reason that says nothing about the system


def receipt_path(directory: Path, run_id: str) -> Path:
    if not RUN_ID.fullmatch(run_id):
        raise ValueError("A Bare Metal run_id is 16 lowercase hex characters")
    return directory / f"host-fault-{run_id}.json"


def load_receipt(directory: Path, run_id: str) -> dict[str, Any]:
    path = receipt_path(directory, run_id)
    if not path.exists():
        raise FileNotFoundError(f"No receipt for Bare Metal run {run_id}")
    return json.loads(path.read_text(encoding="utf-8"))


NO_TRAFFIC_REASON = "no traffic at any entry point by the end of the recovery window, so recovery was not measured (the client stopped)"


def _is_silent(poll: dict[str, Any]) -> bool:
    """Telemetry read, no unit down, and no entry point had any traffic."""
    return (bool(poll.get("error_share")) and all(v is None for v in poll["error_share"].values()) and not poll.get("down_units")
            and all(str(x).endswith(" no traffic") for x in poll.get("problems") or []))


def _trailing_silence(polls: list[dict[str, Any]]) -> int:
    count = 0
    for poll in reversed(polls):
        if not _is_silent(poll):
            break
        count += 1
    return count


def _silent_recovery(recovery: dict[str, Any]) -> bool:
    """Not recovered only because nothing sent requests: the window closed on at least as many silent polls as the
    executor needs to confirm a recovery, so there was room to see one but nobody was asking, and no poll ever read a
    unit down or failed to read telemetry. Errors early in the window do not change that (scenario ce6bff1e: nginx 100 %
    errors for 30 s after the revert, a clean request at +26 s, then the loader's p95 guard stopped it). Silence is no
    evidence of failure; errors right before the close still are."""
    from chaosgen.lab.host_fault_executor import RECOVERY_HEALTHY_POLLS

    polls = recovery.get("polls") or []
    return (not recovery.get("recovered") and bool(polls) and _trailing_silence(polls) >= min(len(polls), RECOVERY_HEALTHY_POLLS)
            and all(p.get("error_share") and not p.get("down_units") for p in polls))


def untested_reason(receipt: dict[str, Any]) -> str:
    """Why a run gave no answer, in words: never just the outcome repeated ("blocked: blocked")."""
    preflight = receipt.get("preflight") or {}
    return (receipt.get("abort_reason") or preflight.get("error") or "; ".join(preflight.get("problems") or [])
            or (NO_TRAFFIC_REASON if _silent_recovery(receipt.get("recovery") or {}) else None)
            or "no reason recorded")


def client_stopped(receipt: dict[str, Any]) -> str | None:
    """The client sent requests before the fault (preflight passes only with traffic) and then stopped before recovery
    was confirmed. Why is outside AIO's view (runs 1734a24c, ce6bff1e: the loader's own p95 guard), but a client that
    gives up under a fault is user impact, so the verdict names it instead of only saying "not measured"."""
    recovery = receipt.get("recovery") or {}
    if not _silent_recovery(recovery) or (receipt.get("preflight") or {}).get("problems"):
        return None
    polls = recovery.get("polls") or []
    quiet = _trailing_silence(polls)
    if quiet == len(polls):
        seen = receipt.get("traffic_last_seen_s")
        when = (f"; the last request was seen {seen}s into the {receipt['plan']['seconds']}s fault" if seen is not None
                else "" if "traffic_last_seen_s" not in receipt else "; no request was seen at all during the fault")
        what = f"during the fault: every entry point had traffic before it and none after the revert{when}"
    else:
        what = f"about {polls[len(polls) - quiet].get('at')}s after the revert, before recovery was confirmed"
    clean = _first_clean(recovery)
    seen_clean = f" A clean request was seen {clean:g}s after the revert (access log)." if clean is not None else ""
    return (f"The client stopped sending {what}.{seen_clean} A client that gives up under a fault means "
            "users were affected; why it stopped is outside AIO's view.")


def _resilience(receipt: dict[str, Any]) -> str:
    abort = receipt.get("abort_reason") or ""
    if receipt.get("outcome") in ("blocked", "failure") or abort.startswith(_UNTESTED_ABORTS):
        return "untested"
    recovery = receipt.get("recovery") or {}
    if _silent_recovery(recovery):
        return "untested"
    if not recovery.get("recovered"):
        return "collapsed"
    polls = recovery.get("polls")
    if abort or (polls is not None and any(p.get("problems") for p in polls)):
        return "recovered"
    # receipts before 4885a46 kept no polls: without them a clean run cannot be told from a quick recovery
    return "resilient" if polls is not None else "recovered"


def _first_clean(recovery: dict[str, Any]) -> float | None:
    rows = recovery.get("access_logs")
    if not isinstance(rows, list):
        return None
    times = [row["first_clean_after_revert_s"] for row in rows if row.get("first_clean_after_revert_s") is not None]
    return float(max(times)) if times else None


def _load_failure_share(revert: dict[str, Any]) -> Optional[dict[str, Any]]:
    """A load fault's own requests over the whole fault. Counted as failed: a 5xx, or no answer before the client's
    timeout (the server was too slow). Other unanswered requests (reset, disconnect) may have been lost on AIO's own SSH
    forward and never reached the entry point (step test aa489d1f: 88 such, none in nginx's counters), so they are kept
    apart and not counted; receipts from before error kinds were recorded count their 5xx only. A 429 is an answer.
    None for other faults or when nothing finished."""
    load = (revert.get("answer") or {}).get("load") if isinstance(revert.get("answer"), dict) else None
    if not isinstance(load, dict):
        return None
    by_class = load.get("by_class") or {}
    errors = int(load.get("errors") or 0)
    timeouts = int((load.get("error_kinds") or {}).get("TimeoutError", 0))
    finished = errors + sum(int(v) for v in by_class.values())
    if not finished:
        return None
    failed = timeouts + int(by_class.get("5xx", 0))
    return {"share": failed / finished, "failed": failed, "finished": finished, "uncounted": errors - timeouts}


def _error_budget(abort: str, limit: Optional[float], revert: dict[str, Any]) -> ExpectationCheckResult:
    """Broken by an error-share abort, or (load faults) by the run's own request totals: the abort needs the share to stay
    over the limit for a while, so a breakdown late in the fault can end with the fault and never trip it (S2, 2026-12-07:
    25 % of 11 221 requests failed, no abort)."""
    if abort.startswith("error share"):
        return ExpectationCheckResult(id="error_budget", check_type="host_fault", passed=False, threshold=limit, op="<=",
                                      message=abort)
    load = _load_failure_share(revert)
    if load is not None and limit is not None:
        pct = load["share"] * 100
        uncounted = (f" {load['uncounted']} more got no answer without a timeout (possibly lost on AIO's own forward; "
                     "not counted)." if load["uncounted"] else "")
        return ExpectationCheckResult(
            id="error_budget", check_type="host_fault", passed=pct <= limit, threshold=limit, op="<=",
            observed=round(pct, 2),
            message=(f"The load's own requests: {load['failed']} of {load['finished']} failed ({pct:.1f}%: 5xx or timed "
                     f"out), " + ("within" if pct <= limit else "over") + f" the {limit:g}% budget." + uncounted))
    return ExpectationCheckResult(id="error_budget", check_type="host_fault", passed=True, threshold=limit, op="<=",
                                  message=f"Entry-point errors never stayed over {limit:g}% long enough to abort.")


def verdict_from_receipt(receipt: dict[str, Any]) -> ExpectationVerdictReport:
    plan = receipt["plan"]
    abort = receipt.get("abort_reason") or ""
    limit = receipt.get("abort_error_percent")
    recovery = receipt.get("recovery") or {}
    revert = receipt.get("revert") or {}
    dose = f" {plan['dose']} {plan['dose_unit']}" if plan.get("dose_unit") else ""
    fault = f"{plan['fault']}{dose} on {plan['unit']} for {plan['seconds']}s"
    resilience = _resilience(receipt)
    claim = (f"{plan['unit']} tolerates {fault}: entry-point errors stay under {limit:g}% "
             f"and the system is healthy again after the revert." if limit is not None else f"{plan['unit']} tolerates {fault}.")

    # an error-budget or collateral abort is an answer (the claim failed) even when the recovery after it went unmeasured
    measured_failure = abort.startswith(MEASURED_ABORTS) and _silent_recovery(recovery)
    if resilience == "untested" and not measured_failure:
        reason = untested_reason(receipt)
        stopped = client_stopped(receipt)
        checks = [ExpectationCheckResult(id="fault_ran", check_type="host_fault", passed=False, inconclusive=True,
                                         message=f"Outcome {receipt.get('outcome')}: {reason}.")]
        if stopped:
            checks.append(ExpectationCheckResult(id="client_stopped", check_type="host_fault", required=False,
                                                 passed=False, message=stopped))
        metadata = _metadata(receipt, resilience, "ABORTED" if abort else "INCONCLUSIVE")
        if stopped:
            metadata.update(client_stopped=True, resilience_reason=(
                "Recovery not measured: the client stopped sending during the fault, so nothing showed whether users "
                "were served again. Users were affected: a client that gives up under a fault is user impact."))
        return ExpectationVerdictReport(
            claim=claim, verdict=ExperimentVerdict.FAIL, experiment_name=f"Bare Metal {fault}", checks=checks,
            rationale=(f"The fault ran, but {reason}; the claim was not tested." if reason == NO_TRAFFIC_REASON else
                       f"The fault did not run to a usable answer ({reason}), so the claim was not tested.")
            + (" Users were affected: the client stopped sending during the fault." if stopped else ""),
            metadata=metadata)

    seconds = recovery.get("seconds")
    first_clean = _first_clean(recovery)
    checks = [
        ExpectationCheckResult(id="revert_confirmed", check_type="host_fault", passed=bool(revert.get("ok")),
                               message="The host confirmed the revert." if revert.get("ok") else
                               "The revert was not confirmed; the host's armed expiry ended the fault."),
        _error_budget(abort, limit, revert),
        ExpectationCheckResult(id="no_collateral", check_type="host_fault", passed=not abort.startswith("non-target"),
                               message=abort if abort.startswith("non-target") else "No other unit restarted or went down."),
        ExpectationCheckResult(id="recovered", check_type="host_fault", passed=bool(recovery.get("recovered")),
                               observed=float(seconds) if seconds is not None else None, inconclusive=measured_failure,
                               message=f"Healthy again {seconds}s after the revert." if recovery.get("recovered") else
                               f"Recovery not measured: {NO_TRAFFIC_REASON}." if measured_failure else
                               f"Not healthy within {seconds}s after the revert."),
    ]
    stopped = client_stopped(receipt) if measured_failure else None
    if stopped:
        checks.append(ExpectationCheckResult(id="client_stopped", check_type="host_fault", required=False,
                                             passed=False, message=stopped))
    if first_clean is not None:
        checks.append(ExpectationCheckResult(id="first_clean_request", check_type="access_log", required=False, passed=True,
                                             observed=first_clean,
                                             message=f"First clean request {first_clean:g}s after the revert (access log)."
                                             if first_clean >= 0 else f"Clean requests resumed {-first_clean:g}s before the revert: "
                                             "the service came back by itself during the fault window (access log)."))
    failed = [c.id for c in checks if c.required and not c.passed and not c.inconclusive]
    verdict = ExperimentVerdict.FAIL if failed else ExperimentVerdict.PASS
    rationale = {
        "resilient": "The system kept serving within its error budget and was healthy right after the revert.",
        "recovered": "The system degraded but came back by itself within the recovery window.",
        "collapsed": "The system did not return to health within the recovery window after the revert.",
        "untested": f"The fault broke the claim ({abort}); whether the system recovered was not measured ({NO_TRAFFIC_REASON}).",
    }[resilience]
    if resilience == "recovered" and not abort and recovery.get("polls") is None:
        rationale = (f"The system was healthy again {seconds}s after the revert. This receipt predates recovery polls, "
                     "so a clean run cannot be told from a quick recovery.")
    if failed:
        rationale += f" Missed: {', '.join(failed)}."
    metadata = _metadata(receipt, resilience, verdict.value.upper())
    if measured_failure:
        metadata["recovery_not_measured"] = True
        metadata["resilience_reason"] = ("Recovery not measured: the client stopped sending after the fault, so nothing "
                                         "showed whether users were served again." + (" Users were affected." if stopped else ""))
        if stopped:
            metadata["client_stopped"] = True
            rationale += " Users were affected: the client stopped sending."
    return ExpectationVerdictReport(claim=claim, verdict=verdict, rationale=rationale, checks=checks,
                                    experiment_name=f"Bare Metal {fault}", metadata=metadata)


def _metadata(receipt: dict[str, Any], resilience: str, run_outcome: str) -> dict[str, Any]:
    recovery = receipt.get("recovery") or {}
    return {"run_id": receipt["run_id"], "source": "host_fault_receipt", "resilience": resilience,
            "run_outcome": run_outcome, "host_outcome": receipt.get("outcome"), "abort_reason": receipt.get("abort_reason"),
            "fault_window": receipt.get("fault_window"), "approved_by": receipt.get("approved_by"),
            "cleanup_status": "reverted" if (receipt.get("revert") or {}).get("ok") else "host expiry",
            "recovery_status": (f"{recovery.get('seconds')}s" if recovery.get("recovered") else
                                "not measured (no traffic)" if _silent_recovery(recovery) else "not recovered")
            if recovery else "not measured"}


# --- G4: what Analyze saw over the run's own window (verification evidence, not anomaly discovery) ---
EFFECT_LEAD_SECONDS = 60  # one minute before the fault, so the onset is inside the window
EFFECT_TAIL_SECONDS = 300  # after-effects outlast the recovery polls: run 9ab20680's JVM warm-up latency came 2-5 min later
MIN_EFFECT_MINUTES = 5    # the Analyze route's shortest window


def effect_window(receipt: dict[str, Any]) -> dict[str, int] | None:
    """Minute-aligned Analyze window over the fault and its recovery, with the baseline ending where the window starts."""
    fault = receipt.get("fault_window")
    if not fault:
        return None
    start = (int(fault["start"]) - EFFECT_LEAD_SECONDS) // 60 * 60
    end = int(fault["end"]) + int((receipt.get("recovery") or {}).get("seconds") or 0) + EFFECT_TAIL_SECONDS
    minutes = max(MIN_EFFECT_MINUTES, -(-(end - start) // 60))
    return {"observation_start": start, "observation_minutes": minutes, "baseline_end": start}


RESTART_SIGNALS = ("pod_lifecycle", "restarts")  # Kubernetes pod events; a Bare Metal unit's restart count


def summarize_effect(report: dict[str, Any], window: dict[str, int], target_unit: str | list[str]) -> dict[str, Any]:
    """The parts of an Analyze report a verdict needs; status observed when users or the target unit were affected."""
    impact = (report.get("user_impact") or {}).get("windows") or []
    ranking = report.get("eligible_ranking") or []
    services = {row["service"]: row for row in report.get("services") or []}
    eligible = [{"unit": row["service"], "rank": row.get("rank"),
                 "signals": [d["signal"] for d in ((services.get(row["service"]) or {}).get("triage") or {}).get("deviations", [])]}
                for row in ranking]
    paths = [{"caller": p["caller"], "callee": p["callee"], "status": p["status"]} for p in report.get("network_paths") or []]
    # the detector's own bar travels with each window, so the verdict can say how big the impact was against normal
    windows = [{"service": w["service"], "signal": w["signal"], "first_minute_end": w["first_minute_end"],
                "last_minute_end": w["last_minute_end"], "peak": w["peak"],
                **{k: w[k] for k in ("minutes", "baseline_p95", "material_limit") if w.get(k) is not None}}
               for w in impact]
    targets = [target_unit] if isinstance(target_unit, str) else list(target_unit)
    target_flagged = any(e["unit"] in targets for e in eligible)
    parts = []
    if windows:
        parts.append(f"{len(windows)} user-impact window(s): " + ", ".join(f"{w['service']} {w['signal']}" for w in windows))
    if eligible:
        parts.append("flagged: " + ", ".join(f"#{e['rank']} {e['unit']}" for e in eligible))
    if paths:
        parts.append("paths: " + ", ".join(f"{p['caller']}→{p['callee']} {p['status']}" for p in paths))
    # the entry points' traffic against the baseline, shown with the evidence; not rated: a busy baseline (school
    # class hours) makes the lab's own light load look like a drop (monolith CPU runs c90abd5c0f32, c792d81e60ce)
    workload = (report.get("user_impact") or {}).get("workload") or {}
    traffic = {"status": workload.get("status") or "unknown",
               "ratios": {svc: round(row["ratio"], 2) for svc, row in (workload.get("services") or {}).items()
                          if row.get("ratio") is not None}}
    # a target that restarted in the window, even when Analyze triaged it as no user impact (too little traffic to show)
    restarts = [{"unit": name, "signal": d["signal"], "minute_end": d.get("last_minute_end")}
                for name, row in services.items() if name in targets
                for d in ((row.get("triage") or {}).get("deviations") or []) if d.get("signal") in RESTART_SIGNALS]
    return {"status": "observed" if windows or target_flagged else "none",
            "detail": "; ".join(parts) or "Analyze saw no user impact and did not flag the target unit.",
            "window": window, "impact_windows": windows, "eligible": eligible, "network_paths": paths,
            "target_flagged": target_flagged, "log_cross_check": report.get("log_cross_check") or [], "traffic": traffic,
            "target_restarts": restarts}


def with_effect(report: ExpectationVerdictReport, effect: dict[str, Any]) -> ExpectationVerdictReport:
    """Attach the run-window evidence. The optional check records whether the fault showed at all; it never flips the verdict."""
    report.metadata["effect"] = effect
    # Resilience is what users felt over the run window: impact the recovery polls missed (they watch error share, not
    # latency) lowers the class, by the same rule a Kubernetes run gets. The run window never raises it.
    from chaosgen.evaluation.batch_verdict import impact_class

    felt = impact_class(effect)
    now = report.metadata.get("resilience")
    if felt and now in _RESILIENCE_ORDER and _RESILIENCE_ORDER.index(felt["class"]) > _RESILIENCE_ORDER.index(now):
        report.metadata["resilience"], report.metadata["resilience_reason"] = felt["class"], felt["reason"]
        report.rationale += f" Over the run window, though: {felt['summary']} The resilience reason gives each window's size and timing."
    if effect.get("status") in ("observed", "none") and report.metadata.get("resilience") != "untested":
        report.checks.append(ExpectationCheckResult(
            id="effect_observed", check_type="live_evidence", required=False, passed=effect["status"] == "observed",
            message=("Analyze over the run window saw it: " + effect["detail"]) if effect["status"] == "observed" else
            "Analyze over the run window saw no user impact and did not flag the target; the fault may sit in a blind spot."))
    return report


def effect_path(directory: Path, run_id: str) -> Path:
    if not RUN_ID.fullmatch(run_id):
        raise ValueError("A Bare Metal run_id is 16 lowercase hex characters")
    return directory / f"host-fault-run-window-{run_id}.json"  # renamed with the clean-baseline check: old caches are redone


def history_outcome(receipt: dict[str, Any]) -> tuple[str, str]:
    """(status, outcome) for run history: the receipt's verdict, so a finished Bare Metal run is never left NOT_JUDGED."""
    if receipt.get("outcome") == "failure":
        return "INJECTION_FAILED", "ERROR"
    report = verdict_from_receipt(receipt)
    run_outcome = report.metadata.get("run_outcome")
    if run_outcome == "ABORTED":
        return "ABORTED", "ABORTED"
    if run_outcome == "INCONCLUSIVE":
        return "COMPLETED", "INCONCLUSIVE"
    return "COMPLETED", report.verdict.value.upper()


# --- B1: one verdict for a multi-step scenario, from its steps' receipts ---
_RESILIENCE_ORDER = ("resilient", "recovered", "collapsed")  # worst last


def fault_spans(receipts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each step's fault window and when its unit was healthy again, for the Verdict page's timeline."""
    spans = []
    for r in receipts:
        fault = r.get("fault_window")
        if not fault:
            continue
        seconds = (r.get("recovery") or {}).get("seconds")
        spans.append({"name": f"{r['plan'].get('fault', 'fault')} on {r['plan']['unit']}", "target": r["plan"]["unit"],
                      "start": fault["start"], "end": fault["end"], "closed": True,
                      **({"recovered": fault["end"] + int(seconds)} if seconds is not None else {})})
    return sorted(spans, key=lambda f: (f["start"], f["name"]))


def scenario_window(row: dict[str, Any], receipts: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    """A receipt-shaped span over every step that ran, for effect_window: first start to the last end + recovery."""
    ran = [r for r in receipts.values() if r.get("fault_window")]
    if not ran:
        return None
    start = min(r["fault_window"]["start"] for r in ran)
    end = max(r["fault_window"]["end"] + int((r.get("recovery") or {}).get("seconds") or 0) for r in ran)
    units = sorted({r["plan"]["unit"] for r in ran})
    return {"run_id": row["plan"]["run_id"], "plan": {"unit": units}, "fault_window": {"start": start, "end": end},
            "recovery": {"seconds": 0}}


def scenario_verdict(row: dict[str, Any], receipts: dict[str, dict[str, Any]]) -> ExpectationVerdictReport:
    """Every step's checks, tagged with its place (s1a, s1b, s2 ...); the scenario fails when any step fails and is
    only as resilient as its worst step. Skipped steps are recorded, never counted as passed."""
    plan = row["plan"]
    checks: list[ExpectationCheckResult] = []
    tested: list[ExpectationVerdictReport] = []
    no_answer: list[str] = []  # steps with a receipt but no usable answer, each with its reason
    stopped: list[str] = []    # steps during which the client stopped sending
    measured: list[str] = []   # steps that gave an answer, with their resilience class
    halted = row.get("abort_reason") == "operator halt"
    for s, stage in enumerate(plan["stages"], 1):
        for i, step in enumerate(stage["steps"]):
            tag = f"s{s}{chr(97 + i) if len(stage['steps']) > 1 else ''}"
            what = f"{tag} {step['fault']} on {step['unit']}"
            receipt = receipts.get(step["run_id"])
            if receipt is None:
                checks.append(ExpectationCheckResult(id=f"{tag}:ran", check_type="host_fault", required=False, passed=False,
                                                     inconclusive=True, message=f"{what}: skipped, an earlier step did not succeed or recover"
                                                     if not halted else f"{what}: skipped, the scenario was halted"))
                continue
            report = verdict_from_receipt(receipt)
            checks += [c.model_copy(update={"id": f"{tag}:{c.id}", "message": f"{what}: {c.message}"}) for c in report.checks]
            if report.metadata["resilience"] != "untested":
                tested.append(report)
                measured.append(f"{tag} {report.metadata['resilience']}")
            elif report.metadata.get("recovery_not_measured"):
                no_answer.append(f"{what}: recovery after it, {NO_TRAFFIC_REASON}")
            else:
                no_answer.append(f"{what}: {untested_reason(receipt)}")
            if report.metadata.get("client_stopped"):
                stopped.append(tag)
    steps = sum(len(stage["steps"]) for stage in plan["stages"])
    claim = (f"The system tolerates scenario {plan['name']} ({len(plan['stages'])} stage(s), {steps} fault(s)): every step stays "
             "within its error budget and the system is healthy again after each revert.")
    users = f" Users were affected: the client stopped sending during {', '.join(stopped)}." if stopped else ""
    # an unmeasured step is "no answer", never a miss: only checks that measured something can fail the scenario
    failed = [c.id for c in checks if c.required and not c.passed and not c.inconclusive]
    if not tested and not failed:
        metadata = _scenario_metadata(row, "untested", "ABORTED" if halted or row.get("abort_reason") else "INCONCLUSIVE")
        if stopped:
            metadata.update(client_stopped=True, resilience_reason=(
                f"Recovery not measured: the client stopped sending during {', '.join(stopped)}, so nothing showed "
                "whether users were served again. Users were affected: a client that gives up under a fault is user impact."))
        return ExpectationVerdictReport(
            claim=claim, verdict=ExperimentVerdict.FAIL, experiment_name=f"Scenario {plan['name']}", checks=checks,
            rationale="No step gave a usable answer, so the claim was not tested"
            + (f" ({'; '.join(no_answer)})." if no_answer else ".") + users,
            metadata=metadata)
    if no_answer and not failed:
        reasons = no_answer + ([f"the client stopped sending during {', '.join(stopped)}"] if stopped else [])
        metadata = _scenario_metadata(row, "untested", "ABORTED" if halted else "INCONCLUSIVE")
        metadata.update(inconclusive_reasons=reasons, measured_steps=measured, resilience_reason=(
            f"Only part of the scenario was measured ({'; '.join(measured)}), so it has no class as a whole"
            + (". Users were affected: a client that gives up under a fault is user impact" if stopped else "") + "."))
        if stopped:
            metadata["client_stopped"] = True
        return ExpectationVerdictReport(
            claim=claim, verdict=ExperimentVerdict.FAIL, experiment_name=f"Scenario {plan['name']}", checks=checks,
            rationale=f"Part of the scenario gave no usable answer, so the claim was not tested as a whole. Measured: "
            f"{'; '.join(measured)}. No usable answer from {'; '.join(no_answer)}." + users,
            metadata=metadata)
    resilience = max((r.metadata["resilience"] for r in tested), key=_RESILIENCE_ORDER.index) if tested else "untested"
    verdict = ExperimentVerdict.FAIL if failed else ExperimentVerdict.PASS
    skipped = len([c for c in checks if c.id.endswith(":ran")])
    rationale = {"resilient": "Every step kept serving within its error budget and was healthy right after its revert.",
                 "recovered": "The system degraded during the scenario but came back by itself after each step.",
                 "collapsed": "After at least one step the system did not return to health within the recovery window.",
                 "untested": "A step broke the claim, but no step's recovery was measured."}[resilience]
    if skipped:
        rationale += f" {skipped} step(s) did not run."
    if no_answer:
        rationale += f" No usable answer from {'; '.join(no_answer)}."
    if failed:
        rationale += f" Missed: {', '.join(failed)}."
    rationale += users
    return ExpectationVerdictReport(claim=claim, verdict=verdict, rationale=rationale, checks=checks,
                                    experiment_name=f"Scenario {plan['name']}",
                                    metadata={**_scenario_metadata(row, resilience, verdict.value.upper()),
                                              **({"client_stopped": True} if stopped else {})})


def _scenario_metadata(row: dict[str, Any], resilience: str, run_outcome: str) -> dict[str, Any]:
    return {"run_id": row["plan"]["run_id"], "source": "host_scenario", "resilience": resilience, "run_outcome": run_outcome,
            "host_outcome": row.get("outcome"), "abort_reason": row.get("abort_reason"), "approved_by": row.get("queued_by"),
            "steps": row.get("steps") or [], "source_template": row.get("source_template"), "cleanup_status": "per step, see checks", "recovery_status": "per step, see checks"}


def scenario_history_outcome(row: dict[str, Any], receipts: dict[str, dict[str, Any]]) -> tuple[str, str]:
    report = scenario_verdict(row, receipts)
    run_outcome = report.metadata["run_outcome"]
    if run_outcome in ("ABORTED", "INCONCLUSIVE"):
        return ("ABORTED", "ABORTED") if run_outcome == "ABORTED" else ("COMPLETED", "INCONCLUSIVE")
    return "COMPLETED", report.verdict.value.upper()


def scenario_receipts(row: dict[str, Any], directory: Path) -> dict[str, dict[str, Any]]:
    found = {}
    for step in row.get("steps") or []:
        try:
            found[step["run_id"]] = load_receipt(directory, step["run_id"])
        except (FileNotFoundError, ValueError):
            continue
    return found
