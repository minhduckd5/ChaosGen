"""Pre-inject evidence gate for target-specific chaos experiments."""

from __future__ import annotations

from typing import Any


# --- START MODIFICATION ---
# A global Prometheus heartbeat cannot establish a target baseline.
def has_target_verification(criteria: dict[str, Any] | None) -> bool:
    if not isinstance(criteria, dict) or not criteria:
        return False
    if criteria.get("http_health"):
        return True
    for expectation in criteria.get("expectations") or []:
        if not isinstance(expectation, dict):
            continue
        if expectation.get("type") == "http_health" and expectation.get("url"):
            return True
        if expectation.get("type") in ("prometheus_threshold", "prometheus_exists", "prometheus"):
            query = str(expectation.get("query") or "").replace(" ", "")
            if query and query != 'up{job=~".+"}':
                return True
    prometheus = criteria.get("prometheus") or {}
    query = str(prometheus.get("query") or "").replace(" ", "")
    return bool(query and query != 'up{job=~".+"}')
# --- END MODIFICATION ---
