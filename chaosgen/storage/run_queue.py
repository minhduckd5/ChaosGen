"""The two operator gates and their saved queue.

Approve binds a script's content and never injects. Arm runs an approved script.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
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
KEY_BYTES = 32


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


def _key_path(path: Path) -> Path:
    return path.with_name(path.stem + ".key")


def _queue_key(path: Path) -> bytes:
    """A local random key, so an approval written into the file by hand or by another tool is not trusted."""
    key_path = _key_path(path)
    try:
        key = key_path.read_bytes()
        if len(key) == KEY_BYTES:
            return key
        logger.error("Queue key %s is malformed; making a new one, saved approvals must be given again", key_path)
    except FileNotFoundError:
        pass
    key_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = key_path.with_name(key_path.name + ".tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(secrets.token_bytes(KEY_BYTES))
        handle.flush()
        os.fsync(handle.fileno())
    replace_with_retry(temporary, key_path)
    return key_path.read_bytes()


def _signature(key: bytes, items: list[dict[str, Any]]) -> str:
    canonical = json.dumps(items, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hmac.new(key, canonical.encode("utf-8"), hashlib.sha256).hexdigest()


def save_queue(path: Path, items: Iterable[ChaosExperiment]) -> None:
    rows = [{"experiment": exp.model_dump(mode="json"), "info": queue_info(exp)} for exp in items]
    body = {"schema": SCHEMA, "items": rows, "signature": _signature(_queue_key(path), rows)}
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
        rows = body["items"]
        signature = body.get("signature")
        trusted = isinstance(signature, str) and hmac.compare_digest(signature, _signature(_queue_key(path), rows))
        if not trusted:
            logger.warning("Saved queue %s is unsigned or its signature does not match; "
                           "its items are kept but every approval must be given again", path)
        items = []
        for row in rows:
            exp = ChaosExperiment.model_validate(row["experiment"])
            exp._queue = dict(row["info"])
            if not trusted:
                exp._queue["approved_id"] = None
            items.append(exp)
        return items
    except Exception as exc:
        kept = path.with_name(f"{path.name}.unreadable-{int(time.time())}")
        logger.error("Saved queue is unreadable, kept as %s and starting empty: %s", kept, exc)
        replace_with_retry(path, kept)
        return []
