"""In-memory analyze progress for web OUTPUT debug (lock-free read)."""

from __future__ import annotations

import threading
import time
from typing import Any

_lock = threading.Lock()
_state: dict[str, Any] = {
    "phase": "idle",
    "message": "",
    "seq": 0,
    "updated_at": 0.0,
}


def clear_progress() -> None:
    with _lock:
        _state.update(
            {
                "phase": "idle",
                "message": "",
                "seq": 0,
                "updated_at": time.time(),
            }
        )


def set_progress(message: str, *, phase: str = "running") -> None:
    text = (message or "").strip()
    if not text:
        return
    with _lock:
        _state["phase"] = phase
        _state["message"] = text
        _state["seq"] = int(_state.get("seq") or 0) + 1
        _state["updated_at"] = time.time()


def get_progress() -> dict[str, Any]:
    with _lock:
        return {
            "phase": _state["phase"],
            "message": _state["message"],
            "seq": _state["seq"],
            "updated_at": _state["updated_at"],
        }
