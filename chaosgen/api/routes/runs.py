"""Active-run observability (MS-Q2) — journal / CTK / audit lines for one run."""

from __future__ import annotations

import json
from datetime import datetime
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


def _parse_ts(value: Any) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def _value(field: Any) -> str:
    return str(getattr(field, "value", field))


def _audit_lines_for_run(run_id: Optional[str], limit: int = 80) -> list[str]:
    """One line per audit event: time, offset from the first event, type, outcome, who, how, where."""
    if not run_id:
        return []
    try:
        from chaosgen.storage.audit import AuditStore

        events = [ev for ev in AuditStore().read_events() if getattr(ev, "run_id", None) == run_id]
    except Exception:
        return []
    events = events[-limit:]
    if not events:
        return []
    start = _parse_ts(events[0].timestamp)
    first_at: dict[str, datetime] = {}
    lines: list[str] = []
    for ev in events:
        at = _parse_ts(ev.timestamp)
        event_type = _value(ev.event_type)
        if at is not None:
            first_at.setdefault(event_type, at)
        offset = f"+{(at - start).total_seconds():7.1f}s" if at and start else " " * 9
        parts = [str(ev.timestamp), offset, f"[{event_type}]"]
        if ev.outcome:
            parts.append(f"outcome={_value(ev.outcome)}")
        parts.append(f"actor={ev.actor}")
        parts.append(f"path={_value(ev.path_used)}")
        ctx = ev.target_cluster_context
        if ctx is not None:
            if ctx.kube_context:
                parts.append(f"ctx={ctx.kube_context}")
            if ctx.kube_namespace:
                parts.append(f"ns={ctx.kube_namespace}")
        if ev.notes:
            parts.append(f"| {ev.notes}")
        lines.append(" ".join(parts))
    lines.extend(_timing_lines(first_at))
    return lines


def _timing_lines(first_at: dict[str, datetime]) -> list[str]:
    """How long each phase took, from the first event of each type."""
    phases = (
        ("approve -> inject", "approved", "inject_started"),
        ("fault active", "inject_started", "inject_finished"),
        ("verification", "inject_finished", "verdict"),
    )
    parts = [
        f"{label} {(first_at[end] - first_at[begin]).total_seconds():.1f}s"
        for label, begin, end in phases
        if begin in first_at and end in first_at
    ]
    if first_at:
        span = (max(first_at.values()) - min(first_at.values())).total_seconds()
        parts.append(f"total {span:.1f}s")
    return [f"timing: {' | '.join(parts)}"] if parts else []


def _target_line(exp: Any) -> list[str]:
    target = getattr(exp, "target", None)
    if target is None:
        return []
    where = f"{target.namespace}/{target.name}" if target.namespace else target.name
    lines = [f"target: {_value(target.type)} {where}"]
    if target.selector:
        lines.append("selector: " + ", ".join(f"{k}={v}" for k, v in target.selector.items()))
    return lines


def _fault_lines(exp: Any) -> list[str]:
    lines = []
    for index, fault in enumerate(getattr(exp, "faults", None) or [], start=1):
        data = fault.model_dump(mode="json", exclude_none=True)
        kind = data.pop("fault_type", "?")
        duration = data.pop("duration", None)
        params = " ".join(f"{k}={json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v}"
                          for k, v in data.items())
        lines.append(f"fault {index}: {kind}" + (f" for {duration}" if duration else "") + (f" {params}" if params else ""))
    return lines


def _experiment_lines(exp: Any, steps: Optional[list[Any]] = None) -> list[str]:
    """What the run was aimed at and which faults it applied, for every step of a parallel stage."""
    if exp is None:
        return []
    steps = steps if steps and steps[0] is exp else [exp]
    if len(steps) == 1:
        lines = _target_line(exp) + _fault_lines(exp)
    else:
        lines = [f"{len(steps)} steps in parallel, one run"]
        for number, step in enumerate(steps, start=1):
            lines.append(f"step {number} {step.name} ({'main' if number == 1 else 'parallel'})")
            lines.extend(f"  {line}" for line in _target_line(step) + _fault_lines(step))
    lines.append(f"automatic rollback: {'on' if getattr(exp, 'rollback', True) else 'off'}")
    return lines


def _verdict_lines(run_id: Optional[str]) -> list[str]:
    """The judged result saved for this run: outcome, effect, cleanup, recovery and every check."""
    if not run_id:
        return []
    try:
        from chaosgen.advisor.report_store import load_verdict_report, run_verdict_path

        report = load_verdict_report(run_verdict_path(run_id))
    except Exception:
        return []
    meta = report.metadata or {}
    lines = [
        f"verdict: {report.verdict.value.upper()}"
        f" | run outcome {meta.get('run_outcome', '-')}"
        f" | hypothesis {meta.get('hypothesis_outcome', '-')}",
        f"claim: {report.claim}",
        f"rationale: {report.rationale}",
    ]
    effect = meta.get("effect") or {}
    if effect:
        lines.append(f"effect: {effect.get('status', '-')} - {effect.get('detail', '')}".rstrip(" -"))
    lines.append(f"cleanup: {meta.get('cleanup_status', '-')} | recovery: {meta.get('recovery_status', '-')}")
    for row in meta.get("peers") or []:
        detail = (row.get("effect") or {}).get("detail")
        lines.append(f"parallel step {row.get('name')} on {row.get('target')}: {row.get('outcome')}"
                     f" | hypothesis {row.get('hypothesis', '-')} | recovery {row.get('recovery', '-')}"
                     + (f" | effect: {detail}" if detail else ""))
    for reason in meta.get("inconclusive_reasons") or []:
        lines.append(f"inconclusive because: {reason}")
    for check in report.checks:
        mark = "INCONCLUSIVE" if check.inconclusive else ("PASS" if check.passed else "FAIL")
        measured = ""
        if check.observed is not None:
            measured = f" observed {check.observed:g}"
            if check.op and check.threshold is not None:
                measured += f" (needs {check.op} {check.threshold:g})"
        optional = "" if check.required else " (optional)"
        lines.append(f"check [{mark}] {check.id}{optional} {check.check_type}{measured}")
        lines.append(f"    {check.message}")
    return lines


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
    exp = getattr(orch, "current_experiment", None)

    # A batch runs one run per stage: show the stages before this one first, so the log covers the batch.
    batch = getattr(orch, "_batch_log", None) or {}
    stage_ids = [row["run_id"] for row in batch.get("stages", [])]
    in_batch = bool(run_id) and (run_id in stage_ids or batch.get("running"))
    earlier = batch["stages"][:stage_ids.index(run_id)] if run_id in stage_ids else batch.get("stages", [])
    if in_batch:
        sources.append("batch")
        for row in earlier:
            steps = row.get("steps") or []
            lines.append(f"=== batch {batch['name']}: stage {row['stage']} of {batch.get('stages_total', '?')}"
                         f" (run {row['run_id'][:8]}) ===")
            lines.extend(_experiment_lines(steps[0] if steps else None, steps))
            lines.extend(_audit_lines_for_run(row["run_id"]))
            lines.extend(_verdict_lines(row["run_id"]))
        current = len(earlier) + 1
        lines.append(f"=== batch {batch['name']}: stage {current} of {batch.get('stages_total', '?')}"
                     f" (run {run_id[:8]}){' - in progress' if state in _ACTIVE_STATES else ''} ===")

    exp_lines = _experiment_lines(exp, getattr(orch, "_run_steps", None))
    if exp_lines:
        sources.append("experiment")
        lines.append("--- experiment ---")
        lines.extend(exp_lines)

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

    verdict_lines = _verdict_lines(run_id)
    if verdict_lines:
        sources.append("verdict")
        lines.append("--- verdict (this run_id) ---")
        lines.extend(verdict_lines)

    if not (stdout or stderr or j_lines or audit_lines or verdict_lines):
        if state in _ACTIVE_STATES:
            lines += [
                f"state={state} run_id={run_id or 'none'}",
                "No CTK stdout/journal yet — inject may still be starting. "
                "SSE carries FSM only; verbose appears when CTK writes output.",
            ]
            sources.append("status")
        else:
            lines += ["No active run verbose (orchestrator idle / pending_approval)."]
            sources.append("empty")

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
