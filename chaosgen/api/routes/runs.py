"""Active-run observability (MS-Q2) — journal / CTK / audit lines for one run."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter

from chaosgen.api.deps import OrchestratorDep

router = APIRouter(prefix="/v1", tags=["runs"])

_ACTIVE_STATES = frozenset(
    {"steady_state_check", "injecting", "verifying", "rollback"}
)


def _pinned_or_active_infra(orch) -> Optional[str]:
    exp = getattr(orch, "current_experiment", None)
    pinned = getattr(exp, "pinned_infra_id", None) if exp else None
    if pinned:
        return pinned
    try:
        from chaosgen.config.infra_id import resolve_infra_id_from_settings

        return resolve_infra_id_from_settings(getattr(orch, "_cg_settings", None))
    except Exception:
        return None


def _audit_lines_for_run(run_id: Optional[str], limit: int = 80) -> list[str]:
    if not run_id:
        return []
    try:
        from chaosgen.storage.audit import AuditStore

        events = AuditStore().read_events()
    except Exception:
        return []
    matched: list[str] = []
    for ev in events:
        if getattr(ev, "run_id", None) != run_id:
            continue
        ts = getattr(ev, "timestamp", None) or ""
        et = getattr(ev, "event_type", None) or "event"
        if hasattr(et, "value"):
            et = et.value
        notes = getattr(ev, "notes", None) or ""
        matched.append(f"{ts} [{et}] {notes}".strip())
    return matched[-limit:]


def _journal_lines(path: Optional[str], max_chars: int = 12000) -> list[str]:
    if not path:
        return []
    p = Path(path)
    if not p.is_file():
        return []
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return [f"(unable to read journal: {path})"]
    if len(text) > max_chars:
        text = text[-max_chars:]
    try:
        data = json.loads(text if text.strip().startswith("{") else p.read_text(encoding="utf-8"))
        pretty = json.dumps(data, indent=2, ensure_ascii=False)
        if len(pretty) > max_chars:
            pretty = pretty[-max_chars:]
        return pretty.splitlines()
    except Exception:
        return text.splitlines()[-200:]


@router.get(
    "/runs/active/log",
    summary="Verbose/log lines for the single active run (MS-Q2)",
    description=(
        "G2=A: one active run. Prefer CTK stdout/stderr captured after inject, "
        "else journal JSON, else audit events for run_id. Not a live CTK pipe."
    ),
)
def get_active_run_log(orch: OrchestratorDep) -> dict[str, Any]:
    run_id = getattr(orch, "_run_id", None)
    state = getattr(orch, "state", "idle")
    verbose = getattr(orch, "_last_run_verbose", None) or {}
    verbose_run = verbose.get("run_id")
    journal_path = verbose.get("journal_path") if verbose_run == run_id else None
    if not journal_path and verbose_run == run_id:
        journal_path = verbose.get("journal_path")

    # Prefer verbose attached to current run_id
    if verbose_run and run_id and verbose_run != run_id:
        verbose = {}
        journal_path = None

    lines: list[str] = []
    sources: list[str] = []

    stdout = (verbose.get("stdout") or "").strip()
    stderr = (verbose.get("stderr") or "").strip()
    if stdout or stderr:
        sources.append("ctk_stdio")
        if stdout:
            lines.append("--- CTK stdout ---")
            lines.extend(stdout.splitlines()[-120:])
        if stderr:
            lines.append("--- CTK stderr ---")
            lines.extend(stderr.splitlines()[-80:])

    j_lines = _journal_lines(journal_path or verbose.get("journal_path"))
    if j_lines:
        sources.append("journal")
        lines.append("--- CTK journal ---")
        lines.extend(j_lines[-150:])

    audit_lines = _audit_lines_for_run(run_id)
    if audit_lines:
        sources.append("audit")
        lines.append("--- audit (this run_id) ---")
        lines.extend(audit_lines)

    if not lines:
        if state in _ACTIVE_STATES:
            lines = [
                f"state={state} run_id={run_id or 'none'}",
                "No CTK stdout/journal yet — inject may still be starting. "
                "SSE carries FSM only; verbose appears when CTK writes output.",
            ]
            sources.append("status")
        else:
            lines = ["No active run verbose (orchestrator idle / pending_approval)."]
            sources.append("empty")

    exp = getattr(orch, "current_experiment", None)
    return {
        "run_id": run_id,
        "state": state,
        "active": state in _ACTIVE_STATES,
        "infra_id": _pinned_or_active_infra(orch),
        "experiment_name": getattr(exp, "name", None) if exp else None,
        "journal_path": journal_path or verbose.get("journal_path"),
        "sources": sources,
        "lines": lines,
    }
