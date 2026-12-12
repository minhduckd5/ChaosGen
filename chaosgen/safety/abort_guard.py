"""The abort_if condition watched while a fault runs. Separate from the recovery check."""

from __future__ import annotations

import math
import operator
import re
import time
from typing import Any, Callable, Optional

OPS = {">=": operator.ge, "<=": operator.le, ">": operator.gt, "<": operator.lt, "==": operator.eq, "!=": operator.ne}


def abort_if_errors(spec: Any) -> list[str]:
    if not isinstance(spec, dict):
        return ["abort_if must be an object"]
    errors = []
    if not str(spec.get("url") or "").startswith(("http://", "https://")):
        errors.append("abort_if.url must be http(s)")
    if not isinstance(spec.get("query"), str) or not spec["query"].strip():
        errors.append("abort_if.query required")
    if not isinstance(spec.get("op"), str) or spec["op"] not in OPS:
        errors.append("abort_if.op invalid")
    threshold = spec.get("threshold")
    if type(threshold) not in (int, float) or not math.isfinite(threshold):
        errors.append("abort_if.threshold must be a finite number")
    seconds = spec.get("for_seconds")
    if type(seconds) is not int or not 5 <= seconds <= 120:
        errors.append("abort_if.for_seconds must be 5..120")
    return errors


_OWN_TARGET = re.compile(r'deployment!="([a-z0-9.-]+)"')
_OTHER_PODS = re.compile(r'pod!~"[^"]*"')


def excluding_stage_targets(spec: dict[str, Any], targets: list[str]) -> dict[str, Any]:
    """In a parallel stage every target is expected to dip, so none of them counts as "another deployment"."""
    found = _OWN_TARGET.findall(str(spec.get("query") or ""))
    if not found:
        return spec  # a hand-written query: left exactly as the operator wrote it
    names = list(dict.fromkeys([*found, *targets]))
    pattern = "|".join(name.replace(".", "\\\\.") for name in names)
    # Repeated identical matchers are valid PromQL, so every excluded name becomes the same one.
    query = _OWN_TARGET.sub(lambda _: f'deployment!~"{pattern}"', spec["query"])
    # Without kube-state-metrics the scrape branch counts failing pods: leave out the stage's pods there too.
    pods = "|".join(f"{name}-([a-z0-9]+-[a-z0-9]{{5}}|[0-9]+)" for name in names)
    query = _OTHER_PODS.sub(lambda _: f'pod!~"{pods}"', query)
    return {**spec, "query": query}


def _prometheus_value(url: str, query: str) -> Optional[float]:
    from chaosgen.evaluation.expectation_verdict import ExpectationVerdictEngine

    return ExpectationVerdictEngine()._query_prometheus_scalar(url, query)


class AbortGuard:
    def __init__(self, spec: dict[str, Any], read: Callable[[str, str], Optional[float]] = _prometheus_value,
                 clock: Callable[[], float] = time.monotonic):
        self.spec, self._read, self._clock = spec, read, clock
        self._since: Optional[float] = None
        self.reason = ""

    def breached(self) -> bool:
        """Breached now. No data counts as breached, because a blind guard protects nothing."""
        value = self._read(self.spec["url"], self.spec["query"])
        if value is None or not math.isfinite(value):
            self.reason = "abort_if has no data"
            return True
        self.reason = f"abort_if: observed {value} {self.spec['op']} {self.spec['threshold']}"
        return OPS[self.spec["op"]](value, self.spec["threshold"])

    def tripped(self) -> bool:
        """Breached continuously for for_seconds."""
        if not self.breached():
            self._since = None
            return False
        now = self._clock()
        if self._since is None:
            self._since = now
        return now - self._since >= self.spec["for_seconds"]
