"""Generated chaos scenario proposals waiting in Pending approvals (Bare Metal profiles and the
Boutique lab, whose proposals carry the Chaos Mesh batch Approve sends to the queue).

A proposal is not an approval and can never be armed: it lives in its own file, apart from the signed fault queue.
Approve checks it again against the saved profile and queues the checked plan; Reject or Add to Catalog close it.
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from chaosgen.storage.atomic_io import replace_with_retry

PATH_ENV = "CHAOSGEN_HOST_PROPOSALS_FILE"
SCHEMA = "chaosgen-host-proposals/1"
STATES = ("proposed", "approved", "rejected", "batched", "templated")
MAX_OPEN = 50          # oldest open proposals are dropped past this, so automatic generation cannot grow the file
LOCK = threading.Lock()


def default_path() -> Path:
    override = os.environ.get(PATH_ENV)
    if override:
        return Path(override)
    from chaosgen.config.paths import CONFIG_DIR

    return CONFIG_DIR / "host_proposals.json"


def load(path: Path | None = None) -> list[dict[str, Any]]:
    path = path or default_path()
    if not path.is_file():
        return []
    body = json.loads(path.read_text(encoding="utf-8"))
    return list(body.get("items", [])) if body.get("schema") == SCHEMA else []


def _write(rows: list[dict[str, Any]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump({"schema": SCHEMA, "items": rows}, handle, indent=1)
        handle.flush()
        os.fsync(handle.fileno())
    replace_with_retry(temporary, path)


def file(profile_id: str, generated: dict[str, Any], window: dict[str, Any], *, created_by: str, trigger: str,
         path: Path | None = None) -> list[dict[str, Any]]:
    """Store every valid scenario of one generation. A scenario already open with the same content is skipped.
    Each keeps the anomalies it explains and the whole incident it was generated for (the lookup's key)."""
    path = path or default_path()
    labels = {a["id"]: a for a in generated.get("anomalies", [])}
    with LOCK:
        rows = load(path)
        open_content = {(r["profile_id"], r["scenario"]["content_id"]) for r in rows if r["state"] == "proposed"}
        added = []
        for scenario in generated.get("scenarios", []):
            if (profile_id, scenario["content_id"]) in open_content:
                continue
            added.append({"id": uuid.uuid4().hex[:16], "profile_id": profile_id, "state": "proposed",
                          "kind": generated.get("kind", "host"),
                          "created_at": int(time.time()), "created_by": created_by, "trigger": trigger,
                          "source": generated.get("source"), "model": generated.get("model"), "window": window,
                          "hints": generated.get("hints"),
                          "scenario": scenario, "anomalies": [labels[e] for e in scenario["explains"] if e in labels],
                          "incident_anomalies": list(labels.values())})
            open_content.add((profile_id, scenario["content_id"]))
        rows += added
        proposed = [r for r in rows if r["state"] == "proposed"]
        if len(proposed) > MAX_OPEN:
            drop = {r["id"] for r in sorted(proposed, key=lambda r: r["created_at"])[:len(proposed) - MAX_OPEN]}
            rows = [r for r in rows if r["id"] not in drop]
        _write(rows, path)
    return added


def get(proposal_id: str, path: Path | None = None) -> dict[str, Any] | None:
    return next((r for r in load(path or default_path()) if r["id"] == proposal_id), None)


def linked(proposal_id: str, kubernetes: bool, path: Path | None = None) -> dict[str, Any]:
    """The proposal a run edited in the Run builder answers. LookupError when it is gone, ValueError when it is
    for the other environment. Any state: an approved proposal whose run gave no answer can be edited and sent again."""
    row = get(proposal_id, path)
    if row is None:
        raise LookupError(f"No proposal {proposal_id}.")
    if (row.get("kind") == "kubernetes") != kubernetes:
        raise ValueError(f"Proposal {proposal_id} is for {'a Bare Metal profile' if kubernetes else 'Kubernetes'}.")
    return row


def close(proposal_id: str, state: str, path: Path | None = None, **changes: Any) -> dict[str, Any] | None:
    """Move an open proposal to approved, rejected, batched or templated. Returns None when it is not open any more."""
    if state not in STATES[1:]:
        raise ValueError(f"unknown state {state}")
    path = path or default_path()
    with LOCK:
        rows = load(path)
        row = next((r for r in rows if r["id"] == proposal_id and r["state"] == "proposed"), None)
        if row is None:
            return None
        row.update(changes, state=state, closed_at=int(time.time()))
        _write(rows, path)
        return row
