"""
P0-B — Expectation / operational verdict engine.

Turns post-chaos checks into an advisor-grade verdict:
  claim → measure SLA predicates → PASS/FAIL/INCONCLUSIVE + human rationale

Backward compatible with legacy acceptance criteria keys:
  http_health, prometheus
"""

from __future__ import annotations

import logging
import operator
import re
import time
from datetime import datetime, timezone
from typing import Any, Callable, Optional

import requests
from pydantic import BaseModel, Field

from chaosgen.schemas.scenarios import ExperimentVerdict
from chaosgen.ucal.validation import SteadyStateValidator

logger = logging.getLogger(__name__)

_OPS: dict[str, Callable[[float, float], bool]] = {
    ">=": operator.ge,
    "<=": operator.le,
    ">": operator.gt,
    "<": operator.lt,
    "==": operator.eq,
    "!=": operator.ne,
}


class ExpectationCheckResult(BaseModel):
    id: str
    check_type: str
    passed: bool
    required: bool = True
    observed: float | None = None
    threshold: float | None = None
    op: str | None = None
    message: str
    inconclusive: bool = False


# run outcomes that are not an answer; HALT is recorded as ABORTED
NO_ANSWER = ("INCONCLUSIVE", "ERROR", "ABORTED")


class ExpectationVerdictReport(BaseModel):
    """Structured operational verdict for thesis demo / history."""

    claim: str
    verdict: ExperimentVerdict
    rationale: str
    checks: list[ExpectationCheckResult] = Field(default_factory=list)
    experiment_name: str | None = None
    evaluated_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    metadata: dict[str, Any] = Field(default_factory=dict)

    @property
    def answered(self) -> bool:
        """False when the run gave no answer: verdict INCONCLUSIVE, or a run outcome such as ABORTED in
        metadata.run_outcome. A reader of `verdict` must check this first."""
        return self.verdict != ExperimentVerdict.INCONCLUSIVE and self.metadata.get("run_outcome") not in NO_ANSWER

    def to_prompt_block(self) -> str:
        lines = [
            f"Claim: {self.claim}",
            f"Verdict: {self.verdict.value.upper()}",
            f"Rationale: {self.rationale}",
            "Checks:",
        ]
        for c in self.checks:
            mark = "PASS" if c.passed else "FAIL"
            lines.append(f"  - [{mark}] {c.id}: {c.message}")
        return "\n".join(lines)

    # --- START MODIFICATION ---
    # P0-B UI: plain-language helpers for non-technical stakeholders
    # --- END MODIFICATION ---

    def _passed_but(self) -> Optional[str]:
        """'recovered' or 'collapsed' (shown as "still affected") when every check passed but users felt it, 'untested' when it passed but the
        resilience claim was not tested (a crash nobody saw); the class is set from the run window, after the
        checks. Else None: then a PASS must not read as 'no gaps'."""
        resilience = self.metadata.get("resilience")
        if self.verdict == ExperimentVerdict.PASS and resilience in ("recovered", "collapsed", "untested"):
            return resilience
        return None

    def stakeholder_headline(self) -> str:
        """One-line outcome for business / non-tech readers."""
        if self.metadata.get("run_outcome") == "ABORTED":
            return "Run was aborted, so the claim was not tested"
        if self.metadata.get("run_outcome") == "INCONCLUSIVE":
            return "The checks could not be measured, so the claim was not tested"
        passed_but = self._passed_but()
        if passed_but == "recovered":
            return "Every check passed, but users were affected before the impact ended"
        if passed_but == "collapsed":
            return "Every check passed, but users were still affected when the run window closed"
        if passed_but == "untested":
            return "Every check passed, but the resilience claim was not tested"
        mapping = {
            ExperimentVerdict.PASS: "System met the resilience claim",
            ExperimentVerdict.FAIL: "System did not meet the resilience claim",
        }
        return mapping.get(self.verdict, f"Outcome: {self.verdict.value}")

    def stakeholder_status_label(self) -> str:
        if self.metadata.get("run_outcome") in ("ABORTED", "INCONCLUSIVE"):
            return self.metadata["run_outcome"]
        mapping = {
            ExperimentVerdict.PASS: "PASS",
            ExperimentVerdict.INCONCLUSIVE: "INCONCLUSIVE",
            ExperimentVerdict.FAIL: "FAIL",
        }
        return mapping.get(self.verdict, self.verdict.value.upper())

    def improvement_notes(self) -> list[str]:
        """Actionable, non-PromQL improvement bullets for stakeholders."""
        notes: list[str] = []
        if self.metadata.get("run_outcome") == "ABORTED":
            return ["Find out why the run was aborted, confirm recovery, then run it again."]
        if self.metadata.get("run_outcome") == "INCONCLUSIVE":
            return ["Make the checks measurable (traffic reaches the target, telemetry answers), then run it again."]
        passed_but = self._passed_but()
        if passed_but:
            reason = str(self.metadata.get("resilience_reason") or "").rstrip(".")
            felt = f" ({reason})" if reason else ""
            if passed_but == "untested":
                return [f"Every check passed, but resilience was not tested{felt}. Fix what the run window shows, "
                        "or send enough traffic to see it, then run it again."]
            if passed_but == "recovered":
                return [f"Users were affected although every check passed{felt}. Find what they hit in the run-window "
                        "evidence and fix it, then add a check for it so availability alone cannot pass the next run."]
            return [f"The system did not recover within the run window although every check passed{felt}. "
                    "Fix recovery first, then add a check that would have caught it and run again."]
        if self.verdict == ExperimentVerdict.PASS:
            notes.append(
                "No blocking gaps from this run. Keep monitoring under peak load "
                "and re-test after infrastructure changes."
            )
            return notes

        for check in self.checks:
            if check.passed:
                continue
            cid = check.id.lower()
            if "scale" in cid or "replica" in cid or check.check_type == "prometheus_threshold":
                notes.append(
                    "Capacity / autoscaling did not meet the agreed time or size target. "
                    "Review scale-up triggers, cooldown, and readiness probes with the platform team."
                )
            elif "http" in cid or check.check_type == "http_health":
                notes.append(
                    "Service health check failed during or after the test. "
                    "Confirm the customer-facing endpoint stays available under stress."
                )
            elif "prom" in cid:
                notes.append(
                    "A measured operational signal missed its threshold. "
                    "Ask engineering which SLO this maps to and adjust capacity or timeouts."
                )
            else:
                notes.append(
                    f"Check “{check.id}” did not pass — treat as a hardening item for the next release."
                )

        if not notes:
            notes.append(
                "Review the outcome summary with engineering and capture a concrete fix "
                "before the next chaos cycle."
            )

        # De-dupe while preserving order
        seen: set[str] = set()
        unique: list[str] = []
        for n in notes:
            if n not in seen:
                seen.add(n)
                unique.append(n)
        return unique


class ExpectationVerdictEngine:
    """
    Evaluate operational expectations (SLA-style) against live probes.

    Criteria document shape (YAML/JSON)::

        claim: "Autoscaling restores ready replicas within 45s under CPU stress"
        expectations:
          - id: http_alive
            type: http_health
            url: http://frontend/health
          - id: scale_up_sla
            type: prometheus_threshold
            url: http://127.0.0.1:9090
            query: 'sum(kube_deployment_status_replicas_ready{deployment="frontend"})'
            op: ">="
            threshold: 2
            window_seconds: 45
            sample_interval_seconds: 5

    Legacy keys ``http_health`` / ``prometheus`` are still accepted and mapped
    into expectation checks when ``expectations`` is absent.
    """

    def __init__(
        self,
        *,
        default_prometheus_url: str | None = None,
        http_timeout: int = 5,
        session: requests.Session | None = None,
    ) -> None:
        self.default_prometheus_url = default_prometheus_url
        self.http_timeout = http_timeout
        self._session = session or requests.Session()
        self._legacy = SteadyStateValidator()

    def evaluate(
        self,
        criteria: dict[str, Any] | None,
        *,
        experiment_name: str | None = None,
        poll: bool = True,
        since: float | None = None,
        should_stop: Any = None,
    ) -> ExpectationVerdictReport:
        self._since = since
        self._should_stop = should_stop
        criteria = criteria or {}
        claim = str(criteria.get("claim") or "").strip() or (
            "System meets stated steady-state / acceptance criteria after chaos"
        )
        checks_spec = self._normalize_checks(criteria)
        results: list[ExpectationCheckResult] = []

        for spec in checks_spec:
            results.append(self._run_check(spec, poll=poll))

        # a check that did not hold is FAIL, required or not; one that could not be measured gives no answer
        missed = [r for r in results if not r.passed and not r.inconclusive]
        unmeasured = [r for r in results if not r.passed and r.inconclusive]
        metadata: dict[str, Any] = {}

        if not results:
            verdict = ExperimentVerdict.PASS
            rationale = (
                f"{claim} — no expectations defined; treated as PASS "
                "(configure expectations for an operational verdict)."
            )
        elif missed:
            verdict = ExperimentVerdict.FAIL
            failed_ids = ", ".join(r.id for r in missed)
            rationale = (
                f"{claim} — FAIL. Expectation(s) missed ({failed_ids}). "
                f"Primary gap: {missed[0].message}"
            )
        elif unmeasured:
            verdict = ExperimentVerdict.INCONCLUSIVE
            metadata["run_outcome"] = "INCONCLUSIVE"
            rationale = f"{claim} — INCONCLUSIVE. {unmeasured[0].message}"
        else:
            verdict = ExperimentVerdict.PASS
            rationale = (
                f"{claim} — PASS. All {len(results)} expectation check(s) held "
                "within the configured SLA window."
            )

        return ExpectationVerdictReport(
            claim=claim,
            verdict=verdict,
            rationale=rationale,
            checks=results,
            experiment_name=experiment_name,
            metadata=metadata,
        )

    def _normalize_checks(self, criteria: dict[str, Any]) -> list[dict[str, Any]]:
        raw = criteria.get("expectations")
        if isinstance(raw, list) and raw:
            return [c for c in raw if isinstance(c, dict)]

        # Legacy shape → synthetic expectation list
        checks: list[dict[str, Any]] = []
        if "http_health" in criteria:
            checks.append(
                {
                    "id": "http_health",
                    "type": "http_health",
                    "url": criteria["http_health"],
                    "required": True,
                }
            )
        prom = criteria.get("prometheus")
        if isinstance(prom, dict):
            has_threshold = prom.get("threshold") is not None and "op" in prom
            if has_threshold:
                checks.append(
                    {
                        "id": "prometheus",
                        "type": "prometheus_threshold",
                        "url": prom.get("url") or self.default_prometheus_url,
                        "query": prom.get("query"),
                        "op": prom.get("op", ">="),
                        "threshold": prom["threshold"],
                        "window_seconds": prom.get("window_seconds", 0),
                        "sample_interval_seconds": prom.get("sample_interval_seconds", 5),
                        "required": True,
                    }
                )
            else:
                checks.append(
                    {
                        "id": "prometheus",
                        "type": "prometheus_exists",
                        "url": prom.get("url") or self.default_prometheus_url,
                        "query": prom.get("query"),
                        "required": True,
                    }
                )
        return checks

    def _run_check(self, spec: dict[str, Any], *, poll: bool) -> ExpectationCheckResult:
        check_type = str(spec.get("type") or "http_health").lower()
        check_id = str(spec.get("id") or check_type)
        required = bool(spec.get("required", True))

        if check_type == "http_health":
            url = str(spec.get("url") or "")
            ok = self._legacy._check_http(url, timeout=self.http_timeout) if url else False
            return ExpectationCheckResult(
                id=check_id,
                check_type=check_type,
                passed=ok,
                required=required,
                message=(
                    f"HTTP health {url} returned success"
                    if ok
                    else f"HTTP health {url} failed or unreachable"
                ),
            )

        if check_type in ("prometheus_exists", "prometheus"):
            if check_type == "prometheus" and not spec.get("exists_only"):
                pass  # fall through to threshold if threshold present
            else:
                return self._prom_exists(check_id, spec, required)

        if check_type == "prometheus_threshold" or (
            check_type == "prometheus" and not spec.get("exists_only")
        ):
            return self._prom_threshold(check_id, spec, required, poll=poll)

        return ExpectationCheckResult(
            id=check_id,
            check_type=check_type,
            passed=False,
            required=required,
            message=f"Unknown expectation type {check_type!r}",
        )

    def _prom_exists(
        self, check_id: str, spec: dict[str, Any], required: bool
    ) -> ExpectationCheckResult:
        url = spec.get("url") or self.default_prometheus_url
        query = spec.get("query")
        if not url or not query:
            return ExpectationCheckResult(
                id=check_id,
                check_type="prometheus_exists",
                passed=False,
                required=required,
                message="prometheus url/query missing",
            )
        ok = self._legacy._check_prometheus({"url": url, "query": query})
        return ExpectationCheckResult(
            id=check_id,
            check_type="prometheus_exists",
            passed=ok,
            required=required,
            message=(
                f"Prometheus query returned series: {query}"
                if ok
                else f"Prometheus query returned no series: {query}"
            ),
        )

    def _prom_threshold(
        self,
        check_id: str,
        spec: dict[str, Any],
        required: bool,
        *,
        poll: bool,
    ) -> ExpectationCheckResult:
        url = spec.get("url") or self.default_prometheus_url
        query = spec.get("query")
        op_s = str(spec.get("op") or ">=")
        threshold = float(spec.get("threshold", 0))
        window = int(spec.get("window_seconds") or 0)
        interval = float(spec.get("sample_interval_seconds") or 5)
        # Default 1 s: only the instants really scraped. A query with an absence floor ("or 0 * count(up)")
        # needs the normal lookback instead, or it reads 0 wherever another target was scraped and this one not.
        lookback = str(spec.get("lookback_delta") or "1s")
        if not re.fullmatch(r"[1-9][0-9]{0,3}[smh]", lookback):
            lookback = "1s"

        if not url or not query:
            return ExpectationCheckResult(
                id=check_id,
                check_type="prometheus_threshold",
                passed=False,
                required=required,
                threshold=threshold,
                op=op_s,
                message="prometheus url/query missing",
            )
        if op_s not in _OPS:
            return ExpectationCheckResult(
                id=check_id,
                check_type="prometheus_threshold",
                passed=False,
                required=required,
                threshold=threshold,
                op=op_s,
                message=f"unsupported op {op_s!r}",
            )

        from chaosgen.evaluation.recovery_timing import measure, pause

        stop = getattr(self, "_should_stop", None)
        since = getattr(self, "_since", None)
        if since is not None and poll and window > 0:
            result = measure(
                lambda start, end: self._query_prometheus_samples(str(url), str(query), start, end, lookback),
                lambda value: _OPS[op_s](value, threshold),
                since, window, interval, stop=stop,
            )
            return ExpectationCheckResult(
                id=check_id,
                check_type="prometheus_threshold",
                passed=result.status == "pass",
                inconclusive=result.status == "inconclusive",
                required=required,
                observed=result.observed,
                threshold=threshold,
                op=op_s,
                message=f"{result.detail} (query={query})",
            )

        deadline = time.monotonic() + max(window, 0)
        last_val: float | None = None
        passed = False

        while True:
            last_val = self._query_prometheus_scalar(str(url), str(query))
            if last_val is not None and _OPS[op_s](last_val, threshold):
                passed = True
                break
            if not poll or window <= 0 or time.monotonic() >= deadline or (stop is not None and stop()):
                break
            pause(max(interval, 0.5), stop)

        if passed:
            msg = (
                f"Observed {last_val} {op_s} {threshold} within "
                f"{window or 0}s SLA window (query={query})"
            )
        elif last_val is None:
            msg = (
                f"No numeric Prometheus result for query within "
                f"{window or 0}s (query={query}); threshold {op_s} {threshold} unmet"
            )
        else:
            msg = (
                f"Observed {last_val} did not satisfy {op_s} {threshold} "
                f"within {window or 0}s SLA window (query={query}) — "
                f"capacity/recovery claim not met in time"
            )

        return ExpectationCheckResult(
            id=check_id,
            check_type="prometheus_threshold",
            passed=passed,
            inconclusive=last_val is None,  # no number at all: not measured, so not a miss
            required=required,
            observed=last_val,
            threshold=threshold,
            op=op_s,
            message=msg,
        )

    def _query_prometheus_samples(
        self, base_url: str, query: str, start: float, end: float, lookback: str = "1s"
    ) -> list[tuple[float, float]]:
        try:
            resp = self._session.get(
                f"{base_url.rstrip('/')}/api/v1/query_range",
                # a 1 s lookback returns only the instants that were really scraped
                params={"query": query, "start": start, "end": end, "step": 1, "lookback_delta": lookback},
                timeout=self.http_timeout,
            )
            resp.raise_for_status()
            series = resp.json()["data"]["result"]
            return [(float(t), float(v)) for t, v in series[0]["values"]] if series else []
        except Exception as exc:
            logger.debug("Prometheus range query failed: %s", exc)
            return []

    def _query_prometheus_scalar(self, base_url: str, query: str) -> float | None:
        try:
            resp = self._session.get(
                f"{base_url.rstrip('/')}/api/v1/query",
                params={"query": query},
                timeout=self.http_timeout,
            )
            resp.raise_for_status()
            payload = resp.json()
            if payload.get("status") != "success":
                return None
            results = payload.get("data", {}).get("result") or []
            if not results:
                return None
            # vector: value = [ts, "number"]; scalar-like first series
            value = results[0].get("value")
            if not value or len(value) < 2:
                return None
            return float(value[1])
        except Exception as exc:
            logger.debug("Prometheus scalar query failed: %s", exc)
            return None


def criteria_has_expectations(criteria: dict[str, Any] | None) -> bool:
    if not criteria:
        return False
    if isinstance(criteria.get("expectations"), list) and criteria["expectations"]:
        return True
    return "http_health" in criteria or "prometheus" in criteria
