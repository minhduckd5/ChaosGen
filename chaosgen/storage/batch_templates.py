"""Batches saved to the Catalog from the Run builder after a passing Check: multi-stage faults with the form filled in.

A batch saved before any run is DESCRIBED; it becomes KNOWN when an operator confirms a finished run of it that gave an
answer (chaosgen/api/routes/catalog_runs.py). Saving it again under the same name replaces it, and the new
configuration is DESCRIBED again: the knowledge belonged to the one it replaced. ``source_template`` names the Catalog
template the batch was filled from, which the same confirmation also makes KNOWN.

A Kubernetes batch holds targets and fault specs; a Bare Metal (host) batch holds units, faults, doses and seconds, with
environment "host" and the profile it was checked on.

A template is reusable knowledge, not an approval: it carries no profile pin and no success check
(the gate fills those from the target's setup), and it is checked again every time it is used.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

from chaosgen.storage.atomic_io import replace_with_retry

logger = logging.getLogger(__name__)

PATH_ENV = "CHAOSGEN_BATCH_TEMPLATES_FILE"
SCHEMA = "chaosgen-batch-templates/1"
_LOCK = threading.Lock()
_SERVER_OWNED = ("pinned_infra_id", "steady_state_check", "readiness_state", "readiness_reasons",
                 "target_snapshot", "compile_revision")


def default_path() -> Path:
    override = os.environ.get(PATH_ENV)
    if override:
        return Path(override)
    from chaosgen.config.paths import CONFIG_DIR

    return CONFIG_DIR / "batch_templates.json"


def as_template(batch: dict[str, Any]) -> dict[str, Any]:
    """Drop what belongs to one run on one profile, so the template stays reusable."""
    return {**batch, "stages": [
        {**stage, "steps": [{k: v for k, v in step.items() if k not in _SERVER_OWNED} for step in stage["steps"]]}
        for stage in batch["stages"]]}


def load(path: Path | None = None) -> list[dict[str, Any]]:
    path = path or default_path()
    if not path.is_file():
        return []
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
        if body.get("schema") != SCHEMA:
            raise ValueError("unknown schema")
        return list(body["templates"])
    except Exception as exc:  # an unreadable file must not take the Catalog down
        logger.error("Batch templates at %s are unreadable: %s", path, exc)
        return []


def _write(path: Path, templates: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump({"schema": SCHEMA, "templates": templates}, handle, indent=1)
        handle.flush()
        os.fsync(handle.fileno())
    replace_with_retry(temporary, path)


def save(batch: dict[str, Any], *, saved_by: str, content_id: str, architecture: str = "unknown",
         tags: list[str] | None = None, hypothesis: str | None = None, environment: str = "kubernetes",
         source_profile: str | None = None, source_template: str | None = None,
         path: Path | None = None) -> dict[str, Any]:
    """Insert or replace the template with this batch name. Architecture and tags file it in the Catalog
    next to the built-in templates; the hypothesis says what a run of it should show."""
    path = path or default_path()
    record = {"name": batch["name"], "description": batch.get("description"), "saved_by": saved_by,
              "saved_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "checked_content_id": content_id,
              "architecture": architecture, "tags": sorted(set(tags or [])), "hypothesis": hypothesis,
              "environment": environment, "source_profile": source_profile, "batch": as_template(batch)}
    if source_template:
        record["source_template"] = source_template
    with _LOCK:
        templates = [t for t in load(path) if t["name"] != record["name"]]
        _write(path, templates + [record])
    return record


def set_knowledge(name: str, knowledge: dict[str, Any], path: Path | None = None) -> dict[str, Any] | None:
    """Make the batch with this name KNOWN. None when there is none."""
    path = path or default_path()
    with _LOCK:
        templates = load(path)
        row = next((t for t in templates if t["name"] == name), None)
        if row is None:
            return None
        row["knowledge"] = knowledge
        _write(path, templates)
    return row


def delete(name: str, path: Path | None = None) -> bool:
    path = path or default_path()
    with _LOCK:
        templates = load(path)
        kept = [t for t in templates if t["name"] != name]
        if len(kept) == len(templates):
            return False
        _write(path, kept)
    return True
