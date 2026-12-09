"""
Advisor report persistence (P4 — Pipeline CLI Integration).

Writes the latest ``AdvisorReport`` to disk so stateless CLI invocations
(``incidents``, ``promote``) can reference a prior ``generate`` / ``analyze``
run without waiting for P5 SQLite.
"""

from __future__ import annotations

import json
import re
import logging
from pathlib import Path
from typing import Optional

from chaosgen.config.paths import CONFIG_DIR, ensure_config_dir
from chaosgen.schemas.scenarios import AdvisorReport

logger = logging.getLogger(__name__)

LAST_REPORT_FILE = CONFIG_DIR / "last_report.json"
LAST_VERDICT_FILE = CONFIG_DIR / "last_verdict.json"


def default_report_path() -> Path:
    """Return the default on-disk path for the most recent advisor report."""
    return LAST_REPORT_FILE


def default_verdict_path() -> Path:
    return LAST_VERDICT_FILE


def save_report(report: AdvisorReport, path: Optional[Path | str] = None) -> Path:
    """Serialize ``report`` to JSON and return the path written."""
    target = Path(path) if path is not None else LAST_REPORT_FILE
    ensure_config_dir()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = report.model_dump(mode="json")
    target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    logger.info("Advisor report saved to %s", target)
    return target


def save_verdict_report(report, path: Optional[Path | str] = None) -> Path:
    """Persist ExpectationVerdictReport for advisor demo / CLI follow-up."""
    target = Path(path) if path is not None else LAST_VERDICT_FILE
    ensure_config_dir()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = report.model_dump(mode="json")
    target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    run_id = str((payload.get("metadata") or {}).get("run_id") or "")
    if path is None and _RUN_ID.fullmatch(run_id):
        # kept per run as well, so one batch stage does not overwrite the evidence of the last
        per_run = run_verdict_path(run_id)
        per_run.parent.mkdir(parents=True, exist_ok=True)
        per_run.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    logger.info("Expectation verdict saved to %s", target)
    return target


_RUN_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def run_verdict_path(run_id: str) -> Path:
    if not _RUN_ID.fullmatch(run_id):
        raise ValueError("run_id must be a UUID")
    return LAST_VERDICT_FILE.parent / "verdicts" / f"{run_id}.json"


_CONTENT_ID = re.compile(r"[0-9a-f]{64}")


def batch_verdict_path(content_id: Optional[str] = None) -> Path:
    """The verdict of one batch by its checked content_id, or of the last batch armed."""
    folder = LAST_VERDICT_FILE.parent / "batch_verdicts"
    if content_id is None:
        return folder / "last.json"
    if not _CONTENT_ID.fullmatch(content_id):
        raise ValueError("content_id must be 64 lowercase hex characters")
    return folder / f"{content_id}.json"


def save_batch_verdict(verdict: dict) -> Path:
    target = batch_verdict_path(verdict["content_id"])
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(verdict, indent=2)
    target.write_text(text, encoding="utf-8")
    batch_verdict_path().write_text(text, encoding="utf-8")
    if verdict.get("queue_id"):  # one file per run: a second run of the same content must not erase the first
        run = batch_run_path(verdict["queue_id"], "verdict")
        run.parent.mkdir(parents=True, exist_ok=True)
        run.write_text(text, encoding="utf-8")
    return target


_QUEUE_ID = re.compile(r"[0-9a-f]{12}")


def batch_run_path(queue_id: str, part: str) -> Path:
    """One run of a batch, by its queue_id: ``batch`` is what the operator approved, ``verdict`` how it ended."""
    if not _QUEUE_ID.fullmatch(queue_id) or part not in ("batch", "verdict"):
        raise ValueError("queue_id must be 12 lowercase hex characters")
    return LAST_VERDICT_FILE.parent / "batch_runs" / f"{queue_id}.{part}.json"


def save_batch_run_request(queue_id: str, batch: dict) -> Path:
    target = batch_run_path(queue_id, "batch")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(batch, indent=2), encoding="utf-8")
    return target


def load_batch_run(queue_id: str, part: str) -> dict:
    target = batch_run_path(queue_id, part)
    if not target.exists():
        raise FileNotFoundError(f"No batch run {part} saved for queue_id {queue_id}")
    return json.loads(target.read_text(encoding="utf-8"))


def batch_run_verdicts() -> list[dict]:
    """Every saved per-run batch verdict; unreadable files are skipped, never guessed."""
    folder = LAST_VERDICT_FILE.parent / "batch_runs"
    out = []
    for path in sorted(folder.glob("*.verdict.json")) if folder.is_dir() else []:
        try:
            out.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return out


def load_batch_verdict(content_id: Optional[str] = None) -> dict:
    target = batch_verdict_path(content_id)
    if not target.exists():
        raise FileNotFoundError("No batch verdict saved" + (f" for {content_id}" if content_id else ""))
    return json.loads(target.read_text(encoding="utf-8"))


def load_report(path: Optional[Path | str] = None) -> AdvisorReport:
    """Load an ``AdvisorReport`` from JSON. Raises ``FileNotFoundError`` if missing."""
    target = Path(path) if path is not None else LAST_REPORT_FILE
    if not target.exists():
        raise FileNotFoundError(f"No advisor report at {target}")
    data = json.loads(target.read_text(encoding="utf-8"))
    return AdvisorReport.model_validate(data)


def load_verdict_report(path: Optional[Path | str] = None):
    """Load the latest ExpectationVerdictReport (stakeholder / Evaluation UI)."""
    from chaosgen.evaluation.expectation_verdict import ExpectationVerdictReport

    target = Path(path) if path is not None else LAST_VERDICT_FILE
    if not target.exists():
        raise FileNotFoundError(f"No expectation verdict at {target}")
    data = json.loads(target.read_text(encoding="utf-8"))
    return ExpectationVerdictReport.model_validate(data)
