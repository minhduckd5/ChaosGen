"""Append-only record of each Catalog lookup before generation: the evidence for how many incidents were KNOWN
(reused, no generation) and how many were new. Model tokens are never measured here: a skipped call has none."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Optional

PATH_ENV = "CHAOSGEN_CATALOG_LOOKUPS_FILE"
LOCK = threading.Lock()


def default_path() -> Path:
    override = os.environ.get(PATH_ENV)
    if override:
        return Path(override)
    from chaosgen.config.paths import CONFIG_DIR

    return CONFIG_DIR / "catalog_lookups.jsonl"


def append(*, system: str, environment: str, trigger: str, lookup: dict[str, Any], model_requested: bool,
           forced: bool = False, path: Optional[Path] = None) -> dict[str, Any]:
    row = {"at": int(time.time()), "system": system, "environment": environment, "trigger": trigger,
           "state": lookup["state"], "signals": lookup["signals"], "match": (lookup.get("match") or {}).get("name"),
           "forced_new": forced, "model_requested": model_requested,
           "model_call_skipped": model_requested and lookup["state"] == "known" and not forced}
    path = path or default_path()
    with LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, separators=(",", ":")) + "\n")
    return row


def load(path: Optional[Path] = None) -> list[dict[str, Any]]:
    path = path or default_path()
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
