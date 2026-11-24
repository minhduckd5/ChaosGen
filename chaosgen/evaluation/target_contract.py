"""Pre-inject evidence gate for target-specific chaos experiments."""

from __future__ import annotations

import re
from typing import Any

_HEARTBEAT = 'up{job=~".+"}'
_PROMETHEUS_TYPES = ("prometheus_threshold", "prometheus")


def _vacuous(op: str, threshold: Any) -> bool:
    """Comparisons a ready count, rate or latency always satisfies, so they can never fail."""
    try:
        value = float(threshold)
    except (TypeError, ValueError):
        return True
    return (op == ">=" and value <= 0) or (op == ">" and value < 0)


def _names_target(query: str, name: str | None) -> bool:
    if not name:
        return True
    return re.search(rf'["\'][^"\']*\b{re.escape(name)}\b[^"\']*["\']', query) is not None


def _threshold_problem(query: Any, op: Any, threshold: Any, name: str | None) -> str | None:
    q = str(query or "").replace(" ", "")
    if not q or q == _HEARTBEAT:
        return "the query is empty or a global heartbeat"
    if "{" not in q:
        return f"the query {q!r} has no label selector, so it does not measure the target"
    if not _names_target(q, name):
        return f"the query does not select the target {name!r}"
    if _vacuous(str(op or ">="), threshold):
        return f"'{op or '>='} {threshold}' is always true, so the check can never fail"
    return None


def target_verification_problem(criteria: dict[str, Any] | None, target_name: str | None = None) -> str | None:
    """None when at least one check can fail for this target, otherwise why none can.

    A series that merely exists, a query without a label selector, one that does not name the
    target, or a comparison like ``>= 0`` passes whatever the target does.
    """
    if not isinstance(criteria, dict) or not criteria:
        return "no success check is set"
    if criteria.get("http_health"):
        return None
    problems: list[str] = []
    for expectation in criteria.get("expectations") or []:
        if not isinstance(expectation, dict):
            continue
        kind = expectation.get("type")
        if kind == "http_health" and expectation.get("url"):
            return None
        if kind in _PROMETHEUS_TYPES:
            problem = _threshold_problem(expectation.get("query"), expectation.get("op"),
                                         expectation.get("threshold"), target_name)
            if problem is None:
                return None
            problems.append(problem)
        elif kind == "prometheus_exists":
            problems.append("an existence check passes while the target is down")
    prometheus = criteria.get("prometheus") or {}
    if isinstance(prometheus, dict) and prometheus.get("query"):
        if prometheus.get("threshold") is None:
            problems.append("an existence check passes while the target is down")
        else:
            problem = _threshold_problem(prometheus.get("query"), prometheus.get("op"),
                                         prometheus.get("threshold"), target_name)
            if problem is None:
                return None
            problems.append(problem)
    return "; ".join(problems) or "no check that can fail is set"


def has_target_verification(criteria: dict[str, Any] | None, target_name: str | None = None) -> bool:
    return target_verification_problem(criteria, target_name) is None
