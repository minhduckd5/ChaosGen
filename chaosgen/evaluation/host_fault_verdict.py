"""Operational verdict of one Bare Metal fault, derived from its receipt (chaosgen/lab/host_fault_executor.py).

The receipt is the only record, so the verdict is rebuilt from it on request instead of being stored twice.
Resilience (the thesis question "did it handle the fault, recover, or collapse"):
  resilient  - no abort, and every recovery poll after the revert was healthy
  recovered  - it broke (an abort, or unhealthy polls after the revert) and came back within the recovery window
  collapsed  - it was not healthy again within the recovery window
  untested   - the fault never ran, or ran without a usable answer (blocked, failure, operator halt, host unreachable)
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from chaosgen.evaluation.expectation_verdict import ExpectationCheckResult, ExpectationVerdictReport
from chaosgen.schemas.scenarios import ExperimentVerdict

RUN_ID = re.compile(r"[0-9a-f]{16}")
_UNTESTED_ABORTS = ("operator halt", "target host")  # the run stopped for a reason that says nothing about the system


def receipt_path(directory: Path, run_id: str) -> Path:
    if not RUN_ID.fullmatch(run_id):
        raise ValueError("A Bare Metal run_id is 16 lowercase hex characters")
    return directory / f"host-fault-{run_id}.json"


def load_receipt(directory: Path, run_id: str) -> dict[str, Any]:
    path = receipt_path(directory, run_id)
    if not path.exists():
        raise FileNotFoundError(f"No receipt for Bare Metal run {run_id}")
    return json.loads(path.read_text(encoding="utf-8"))


def _resilience(receipt: dict[str, Any]) -> str:
    abort = receipt.get("abort_reason") or ""
    if receipt.get("outcome") in ("blocked", "failure") or abort.startswith(_UNTESTED_ABORTS):
        return "untested"
    recovery = receipt.get("recovery") or {}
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

    if resilience == "untested":
        reason = abort or receipt.get("preflight", {}).get("error") or receipt.get("outcome", "not run")
        return ExpectationVerdictReport(
            claim=claim, verdict=ExperimentVerdict.FAIL, experiment_name=f"Bare Metal {fault}",
            rationale=f"The fault did not run to a usable answer ({reason}), so the claim was not tested.",
            checks=[ExpectationCheckResult(id="fault_ran", check_type="host_fault", passed=False, inconclusive=True,
                                           message=f"Outcome {receipt.get('outcome')}: {reason}.")],
            metadata=_metadata(receipt, resilience, "ABORTED" if abort else "INCONCLUSIVE"))

    seconds = recovery.get("seconds")
    first_clean = _first_clean(recovery)
    checks = [
        ExpectationCheckResult(id="revert_confirmed", check_type="host_fault", passed=bool(revert.get("ok")),
                               message="The host confirmed the revert." if revert.get("ok") else
                               "The revert was not confirmed; the host's armed expiry ended the fault."),
        ExpectationCheckResult(id="error_budget", check_type="host_fault", passed=not abort.startswith("error share"),
                               threshold=limit, op="<=",
                               message=abort if abort.startswith("error share") else
                               f"Entry-point errors never stayed over {limit:g}% long enough to abort."),
        ExpectationCheckResult(id="no_collateral", check_type="host_fault", passed=not abort.startswith("non-target"),
                               message=abort if abort.startswith("non-target") else "No other unit restarted or went down."),
        ExpectationCheckResult(id="recovered", check_type="host_fault", passed=bool(recovery.get("recovered")),
                               observed=float(seconds) if seconds is not None else None,
                               message=f"Healthy again {seconds}s after the revert." if recovery.get("recovered") else
                               f"Not healthy within {seconds}s after the revert."),
    ]
    if first_clean is not None:
        checks.append(ExpectationCheckResult(id="first_clean_request", check_type="access_log", required=False, passed=True,
                                             observed=first_clean,
                                             message=f"First clean request {first_clean:g}s after the revert (access log)."))
    failed = [c.id for c in checks if c.required and not c.passed]
    verdict = ExperimentVerdict.FAIL if failed else ExperimentVerdict.PASS
    rationale = {
        "resilient": "The system kept serving within its error budget and was healthy right after the revert.",
        "recovered": "The system degraded but came back by itself within the recovery window.",
        "collapsed": "The system did not return to health within the recovery window after the revert.",
    }[resilience]
    if resilience == "recovered" and not abort and recovery.get("polls") is None:
        rationale = (f"The system was healthy again {seconds}s after the revert. This receipt predates recovery polls, "
                     "so a clean run cannot be told from a quick recovery.")
    if failed:
        rationale += f" Missed: {', '.join(failed)}."
    return ExpectationVerdictReport(claim=claim, verdict=verdict, rationale=rationale, checks=checks,
                                    experiment_name=f"Bare Metal {fault}",
                                    metadata=_metadata(receipt, resilience, verdict.value.upper()))


def _metadata(receipt: dict[str, Any], resilience: str, run_outcome: str) -> dict[str, Any]:
    recovery = receipt.get("recovery") or {}
    return {"run_id": receipt["run_id"], "source": "host_fault_receipt", "resilience": resilience,
            "run_outcome": run_outcome, "host_outcome": receipt.get("outcome"), "abort_reason": receipt.get("abort_reason"),
            "fault_window": receipt.get("fault_window"), "approved_by": receipt.get("approved_by"),
            "cleanup_status": "reverted" if (receipt.get("revert") or {}).get("ok") else "host expiry",
            "recovery_status": (f"{recovery.get('seconds')}s" if recovery.get("recovered") else "not recovered")
            if recovery else "not measured"}
