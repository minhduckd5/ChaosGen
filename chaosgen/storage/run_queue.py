"""The two operator gates and their saved queue.

Approve binds a script's content and never injects. Arm runs an approved script.
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Iterable

from chaosgen.schemas.faults import ChaosExperiment, scenario_content_id
from chaosgen.storage.atomic_io import replace_with_retry

logger = logging.getLogger(__name__)

APPROVAL = "approval"
QUEUED = "queued"
QUEUE_PATH_ENV = "CHAOSGEN_QUEUE_FILE"
SCHEMA = "chaosgen-run-queue/1"


def queue_info(exp: Any) -> dict[str, Any]:
    info = getattr(exp, "_queue", None)
    return info if isinstance(info, dict) else {}


def queue_stage(exp: Any) -> str:
    """Queued only while the content is still exactly what was approved."""
    approved = queue_info(exp).get("approved_id")
    return QUEUED if approved and approved == scenario_content_id(exp) else APPROVAL


def merge_key(exp: ChaosExperiment, base_name: str) -> str:
    """The same script staged again refreshes its entry. Its success check and readiness may differ."""
    body = exp.model_dump(mode="json", exclude={
        "name", "steady_state_check", "readiness_state", "readiness_reasons", "target_snapshot", "compile_revision",
    })
    body["base_name"] = base_name
    return json.dumps(body, sort_keys=True)


def unique_name(name: str, taken: set[str]) -> str:
    candidate, number = name, 1
    while candidate in taken:
        number += 1
        suffix = f"-{number}"
        # the manifest writer keeps the first 40 characters, so the suffix must land inside them
        candidate = name[:40 - len(suffix)] + suffix
    return candidate


def default_queue_path() -> Path:
    override = os.environ.get(QUEUE_PATH_ENV)
    if override:
        return Path(override)
    from chaosgen.config.paths import CONFIG_DIR

    return CONFIG_DIR / "run_queue.json"


def save_queue(path: Path, items: Iterable[ChaosExperiment]) -> None:
    body = {"schema": SCHEMA, "items": [
        {"experiment": exp.model_dump(mode="json"), "info": queue_info(exp)} for exp in items
    ]}
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(body, handle, indent=1)
        handle.flush()
        os.fsync(handle.fileno())
    replace_with_retry(temporary, path)


def load_queue(path: Path) -> list[ChaosExperiment]:
    if not path.is_file():
        return []
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
        if body.get("schema") != SCHEMA:
            raise ValueError("unknown queue schema")
        items = []
        for row in body["items"]:
            exp = ChaosExperiment.model_validate(row["experiment"])
            exp._queue = dict(row["info"])
            items.append(exp)
        return items
    except Exception as exc:
        kept = path.with_name(f"{path.name}.unreadable-{int(time.time())}")
        logger.error("Saved queue is unreadable, kept as %s and starting empty: %s", kept, exc)
        replace_with_retry(path, kept)
        return []
