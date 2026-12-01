"""Saved queue of Bare Metal fault plans, signed with the run queue's local key (same two gates as the run queue).

Send to queue binds the operator to the plan's hash; Arm runs it only while the hash still matches and the file's
signature is valid. A plan edited by hand or by another tool loses its approval.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from pathlib import Path
from typing import Any, Optional

from chaosgen.storage.atomic_io import replace_with_retry
from chaosgen.storage.run_queue import _queue_key, _signature, default_queue_path

SCHEMA = "chaosgen-host-fault-queue/1"
STATES = ("queued", "running", "done")
LOCK = threading.Lock()


def plan_hash(plan: dict[str, Any]) -> str:
    """Hash of what will run. The run id is excluded, so re-planning the same fault compares equal."""
    body = {k: v for k, v in plan.items() if k != "run_id"}
    body["wrapper_argv"] = body["wrapper_argv"][:-1]
    body["revert_argv"] = body["revert_argv"][:-1]
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def row_hash(row: dict[str, Any]) -> str:
    """The approval hash of a queue row: one fault's plan, or a whole multi-step scenario."""
    if row.get("kind") == "scenario":
        from chaosgen.evaluation.host_scenario import scenario_hash

        return scenario_hash(row["plan"])
    return plan_hash(row["plan"])


def default_path() -> Path:
    return default_queue_path().with_name("host_fault_queue.json")


def load(path: Optional[Path] = None) -> list[dict[str, Any]]:
    path = path or default_path()
    if not path.is_file():
        return []
    body = json.loads(path.read_text(encoding="utf-8"))
    rows = body.get("items", []) if body.get("schema") == SCHEMA else []
    trusted = body.get("signature") == _signature(_queue_key(default_queue_path()), rows)
    for row in rows:
        row["trusted"] = trusted and row.get("approved_hash") == row_hash(row)
    return rows


def save(rows: list[dict[str, Any]], path: Optional[Path] = None) -> None:
    path = path or default_path()
    clean = [{k: v for k, v in row.items() if k != "trusted"} for row in rows]
    body = {"schema": SCHEMA, "items": clean, "signature": _signature(_queue_key(default_queue_path()), clean)}
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(body, handle, indent=1)
        handle.flush()
        os.fsync(handle.fileno())
    replace_with_retry(temporary, path)


def update(run_id: str, path: Optional[Path] = None, **changes: Any) -> Optional[dict[str, Any]]:
    with LOCK:
        rows = load(path)
        row = next((r for r in rows if r["plan"]["run_id"] == run_id), None)
        if row is not None:
            row.update(changes)
            save(rows, path)
        return row
