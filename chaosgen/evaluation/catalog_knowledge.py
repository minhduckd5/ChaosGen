"""The Catalog as a knowledge base of experiments (thesis Chapter 3, Unknown -> Described -> Known).

An entry is KNOWN when an operator added it from a finished run that gave an answer. Its knowledge record has four
parts: the signature it answers (environment and the anomalies the scenario explained), the experiment itself (a
template: its targets become slots, so it can run on another profile), the run result (both verdict axes) and its origin (model or rules, approver, source incident).

KNOWN describes the experiment, not the system: a later run that collapses leaves the entry KNOWN, and the run history
shows the weakness. The history is rebuilt from the saved verdicts on every read and never stored or scored.
"""
from __future__ import annotations

from typing import Any, Optional

ANSWERED = ("PASS", "FAIL")   # INCONCLUSIVE, ERROR, BLOCKED, HALTED and ABORTED mean "no answer"
LEGACY = {"PARTIAL": "FAIL"}   # PARTIAL retired 2026-12-11: a check that did not hold is FAIL


def answered(outcome: Optional[str]) -> bool:
    outcome = (outcome or "").upper()
    return LEGACY.get(outcome, outcome) in ANSWERED


def needs_reason(outcome: Optional[str], resilience_class: Optional[str]) -> bool:
    """A written residual risk is required where the two axes disagree: PASS while users were affected (recovered
    or collapsed). Optional otherwise; FAIL is plain from its result."""
    return (outcome or "").upper() == "PASS" and resilience_class in ("recovered", "collapsed")


def incident_anomalies(proposal: Optional[dict[str, Any]]) -> list[dict[str, Any]]:
    """The whole incident a proposal was generated for: the anomalies the Catalog lookup keys on. A proposal filed
    before this was kept holds only the anomalies its scenario explains."""
    proposal = proposal or {}
    return proposal.get("incident_anomalies") or proposal.get("anomalies") or []


def signature(environment: str, architecture: str, anomalies: list[dict[str, Any]],
              units: list[str], explained: Optional[list[dict[str, Any]]] = None) -> dict[str, Any]:
    """What the experiment answers: kind and signal of each anomaly of the incident it was generated for, the key
    the Catalog lookup matches. ``explained`` are the anomalies its faults explain (all of them when omitted).
    ``units`` are the targets it ran on; they name one system and stay beside the signals, never inside them, so a
    lookup can match another profile."""
    signals = set()
    for a in anomalies:
        if a.get("kind") == "network_path":
            signals.add(f"network_path:{a.get('status')}")
        elif a.get("signal"):
            signals.add(f"{a.get('kind')}:{a['signal']}")
    return {"environment": environment, "architecture": architecture or "unknown", "signals": sorted(signals),
            "anomaly_ids": [a["id"] for a in anomalies if a.get("id")],
            "explained_ids": [a["id"] for a in (anomalies if explained is None else explained) if a.get("id")],
            "units": sorted(set(u for u in units if u)),
            "recorded": bool(anomalies)}


def origin(proposal: Optional[dict[str, Any]], *, queued_by: Optional[str], added_by: str,
           source_template: Optional[str], edited: bool = False) -> dict[str, Any]:
    """Model or rules and why, who approved the run, the incident window it came from; or that a person built it.
    edited: the operator changed the proposal in the Run builder before it ran (a dose, a target, a stage)."""
    if proposal is None:
        return {"kind": "operator", "model": None, "note": None, "approved_by": queued_by, "added_by": added_by,
                "source_template": source_template, "proposal_id": None, "source_incident": None, "edited": False}
    window = proposal.get("window") or {}
    return {"kind": "model" if proposal.get("source") == "model" else "rules", "model": proposal.get("model"),
            "trigger": proposal.get("trigger"), "approved_by": proposal.get("approved_by") or queued_by,
            "added_by": added_by, "source_template": source_template, "proposal_id": proposal.get("id"), "edited": edited,
            "source_incident": {"profile_id": proposal.get("profile_id"), "window": window} if window else None}


def run_result(*, run_id: str, environment: str, profile: Optional[str], finished_at: Any, outcome: str,
               resilience: dict[str, Any], residual_risk: Optional[str], content_id: Optional[str] = None) -> dict[str, Any]:
    """Where and how the run that made the entry KNOWN ended; content_id is the checked plan it ran."""
    return {"run_id": run_id, "content_id": content_id, "environment": environment, "profile": profile, "finished_at": finished_at,
            "expectation_verdict": outcome.upper(), "resilience": resilience.get("class"),
            "resilience_reason": resilience.get("reason"), "residual_risk": (residual_risk or "").strip() or None}


def record(sig: dict[str, Any], result: dict[str, Any], org: dict[str, Any]) -> dict[str, Any]:
    """The knowledge part of a Catalog template; the experiment is the template the record already holds."""
    return {"state": "KNOWN", "signature": sig, "run_result": result, "origin": org}


def history_row(*, run_id: str, environment: str, profile: Optional[str], finished_at: Any, outcome: Optional[str],
                resilience: dict[str, Any], link: dict[str, str]) -> dict[str, Any]:
    """One run filled from a Catalog entry, both axes side by side. Listed, never scored."""
    return {"run_id": run_id, "environment": environment, "profile": profile, "finished_at": finished_at,
            "outcome": (outcome or "INCONCLUSIVE").upper(), "answered": answered(outcome),
            "resilience": resilience.get("class") or "not_judged", "resilience_reason": resilience.get("reason"),
            "link": link}
