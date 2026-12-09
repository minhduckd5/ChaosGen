"""Catalog lookup before generation: is this incident KNOWN (a judged experiment exists for exactly it) or new?

The signature is the incident's sorted "kind:signal" set (catalog_knowledge.signature), so stage count follows from
the match: a composite incident matches a multi-stage entry, a single-signal incident a single-fault entry.

- Known: a KNOWN entry of the same environment has exactly these signals. The entry is reused at its tested dose and
  no generation runs. With several, the one whose answered run ended last is chosen and the others are listed.
  A KNOWN batch has its targets filled, so it matches only on the profile it ran on; elsewhere it is related.
- New: anything else. Entries that share some signals (a single-fault entry covering part of the incident, a
  multi-stage entry with an extra fault), the same signals on another environment, and DESCRIBED entries saved from a
  proposal with the same signals are listed beside it, never joined or reused automatically.

The result is rebuilt on every read and never stored on a proposal. Entries built by hand record no anomaly signals
and never match; they are still loaded from the Catalog by hand.
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

from chaosgen.evaluation import catalog_knowledge as ck


def signals_of(anomalies: list[dict[str, Any]]) -> list[str]:
    return ck.signature("", "", anomalies, [])["signals"]


def index() -> dict[str, Any]:
    """Every Catalog entry of both kinds, and the signals of DESCRIBED entries saved from a proposal."""
    from chaosgen.storage import batch_templates, fault_templates, host_proposals

    saved_from: dict[str, dict[str, Any]] = {}
    for p in host_proposals.load():
        name = p.get("template") or p.get("batch")
        if name and p.get("state") in ("templated", "batched"):
            saved_from[name] = {"environment": "kubernetes" if p.get("kind") == "kubernetes" else "host",
                                "signals": signals_of(p.get("anomalies") or [])}
    entries = [("template", r) for r in fault_templates.load_all()] + [("batch", r) for r in batch_templates.load()]
    return {"entries": entries, "saved_from": saved_from}


def _ref(kind: str, row: dict[str, Any]) -> dict[str, Any]:
    result = (row.get("knowledge") or {}).get("run_result") or {}
    return {"name": row["name"], "kind": kind, "finished_at": result.get("finished_at"),
            "profile": result.get("profile"), "expectation_verdict": result.get("expectation_verdict"),
            "resilience": result.get("resilience"), "source_template": row.get("source_template")}


def _relation(theirs: set[str], ours: set[str]) -> Optional[str]:
    if theirs < ours:
        return "covers_part"        # it tests less than happened
    if theirs > ours:
        return "has_extra_faults"   # it would widen the blast radius
    return "shares_signals" if theirs & ours else None


def lookup(environment: str, anomalies: list[dict[str, Any]], profiles: Iterable[str],
           catalog: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    ours = set(signals_of(anomalies))
    out: dict[str, Any] = {"state": "new", "signals": sorted(ours), "match": None, "others": [], "related": [],
                           "described": []}
    if not ours:
        return out
    catalog = catalog or index()
    profiles = set(profiles)
    known: list[dict[str, Any]] = []
    for kind, row in catalog["entries"]:
        knowledge = row.get("knowledge") or {}
        sig = knowledge.get("signature") or {}
        if not knowledge:
            saved = catalog["saved_from"].get(row["name"])
            if saved and saved["environment"] == environment and set(saved["signals"]) == ours:
                out["described"].append(_ref(kind, row))
            continue
        if not sig.get("recorded"):
            continue
        theirs, same_env = set(sig.get("signals") or []), sig.get("environment") == environment
        ref = _ref(kind, row)
        if theirs == ours and same_env:
            if kind == "batch" and ref["profile"] not in profiles:
                out["related"].append({**ref, "relation": "targets_on_another_profile"})
            else:
                known.append(ref)
        elif theirs == ours:
            out["related"].append({**ref, "relation": "other_environment"})
        elif same_env and (relation := _relation(theirs, ours)):
            out["related"].append({**ref, "relation": relation})
    if known:
        known.sort(key=lambda r: str(r.get("finished_at") or ""), reverse=True)
        out.update(state="known", match=known[0], others=known[1:])
    return out
