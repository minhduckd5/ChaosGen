"""Multi-stage scenario templates in the Catalog, for host (Bare Metal) systems.

A template holds stages of faults; a single fault is a one-stage template. Like batch templates it is reusable
knowledge, not an approval: loading one fills the Run builder, and Check runs again before anything is queued.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

from chaosgen.storage.atomic_io import replace_with_retry

PATH_ENV = "CHAOSGEN_SCENARIO_TEMPLATES_FILE"
SCHEMA = "chaosgen-scenario-templates/1"
_LOCK = threading.Lock()


def default_path() -> Path:
    override = os.environ.get(PATH_ENV)
    if override:
        return Path(override)
    from chaosgen.config.paths import CONFIG_DIR

    return CONFIG_DIR / "scenario_templates.json"


def load(path: Path | None = None) -> list[dict[str, Any]]:
    path = path or default_path()
    if not path.is_file():
        return []
    body = json.loads(path.read_text(encoding="utf-8"))
    return list(body.get("templates", [])) if body.get("schema") == SCHEMA else []


def _write(templates: list[dict[str, Any]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump({"schema": SCHEMA, "templates": templates}, handle, indent=1)
        handle.flush()
        os.fsync(handle.fileno())
    replace_with_retry(temporary, path)


def save(scenario: dict[str, Any], *, environment: str, architecture: str, saved_by: str, content_id: str,
         description: str | None = None, source_profile: str | None = None, path: Path | None = None) -> dict[str, Any]:
    """Insert or replace the template with this scenario name."""
    path = path or default_path()
    record = {"name": scenario["name"], "environment": environment, "architecture": architecture,
              "description": description, "saved_by": saved_by,
              "saved_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "checked_content_id": content_id,
              "source_profile": source_profile, "scenario": scenario}
    with _LOCK:
        templates = [t for t in load(path) if t["name"] != record["name"]]
        _write(templates + [record], path)
    return record


def delete(name: str, path: Path | None = None) -> bool:
    path = path or default_path()
    with _LOCK:
        templates = load(path)
        kept = [t for t in templates if t["name"] != name]
        if len(kept) == len(templates):
            return False
        _write(kept, path)
    return True
