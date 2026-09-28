"""Versioned line-rate semantics shared by Loki queries and public corpus adapters."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable


# --- START MODIFICATION ---
# One event-count policy defines both public features and live LogQL metric queries.
LOG_SIGNAL_POLICY_ID = "entity-v2-log-lines/1"
LOG_RATE_WINDOW_SECONDS = 60
LOG_ERROR_REGEX = r"(?i)error|fatal|panic|critical"
_ERROR_PATTERN = re.compile(LOG_ERROR_REGEX)


def log_signal_contract() -> dict:
    payload = {
        "policy_id": LOG_SIGNAL_POLICY_ID,
        "window_seconds": LOG_RATE_WINDOW_SECONDS,
        "window_bounds": "(evaluation_time - window_seconds, evaluation_time]",
        "log_volume_unit": "lines_per_second",
        "log_error_rate_unit": "error_lines_per_second",
        "error_regex": LOG_ERROR_REGEX,
        "entity_scope": "source + namespace + canonical application identity",
        "missing_coverage": "missing; never healthy zero",
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {**payload, "hash": hashlib.sha256(encoded).hexdigest()}


def build_loki_line_rate_query(selector: str, *, errors_only: bool) -> str:
    filter_clause = f' |~ "{LOG_ERROR_REGEX}"' if errors_only else ""
    window_prefix = " " if errors_only else ""
    return (
        f"sum by (app) (rate({selector}{filter_clause}"
        f"{window_prefix}[{LOG_RATE_WINDOW_SECONDS}s]))"
    )


def count_log_rates(
    entries: Iterable[tuple[float, str]], *, evaluation_time: float, coverage_verified: bool,
) -> tuple[float, float] | None:
    """Compute the LogQL-equivalent line rates after an adapter resolves one entity."""
    if not coverage_verified:
        return None
    lower = evaluation_time - LOG_RATE_WINDOW_SECONDS
    volume = errors = 0
    for timestamp, message in entries:
        if lower < timestamp <= evaluation_time:
            volume += 1
            errors += bool(_ERROR_PATTERN.search(message))
    return volume / LOG_RATE_WINDOW_SECONDS, errors / LOG_RATE_WINDOW_SECONDS
# --- END MODIFICATION ---
