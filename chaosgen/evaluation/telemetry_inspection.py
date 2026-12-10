"""Inspect approved saved numeric captures through a bounded completion transport."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Annotated, Literal, Protocol, Sequence

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from chaosgen.evaluation import cpu_throttling, pod_lifecycle
from chaosgen.evaluation.telemetry_evidence import _detail_page, _excluded, _impact, _load_windows, _report_from_windows


# MODIFIED: Separate observed historical deviations from uncertainty about their cause or impact.
PROMPT_VERSION = "chaosgen-telemetry-inspection-prompt/7"
MAX_REQUESTS = 24
MAX_DETAIL_REQUESTS = 6
MAX_INPUT_TOKENS = 4096
MAX_OUTPUT_TOKENS = 512
MAX_TOTAL_TOKENS = 32768
MAX_PROMPT_BYTES = 16384
MAX_RESPONSE_BYTES = 8192
TIME_LIMIT_SECONDS = 60

SYSTEM_PROMPT = """Assess one service's numeric pod measurements. Rows are observations only.
Rows are [reference, UTC minute endpoint, value]. Null means unavailable.
Start with the observed peak for each signal with a historical reference.
If a peak lies strictly above its baseline reference_high, return unusual and cite that measurement.
Only increases count. A value below the range is not a deviation. reference_high already lies beyond the p05 to p95 range, so a value between p95 and reference_high is expected.
This reports a measured deviation. Workload matching, impact, and cause can remain unknown.
If the comparable signals stay at or below their reference_high, return expected and cite a measurement.
Use insufficient_evidence only if no measured signal has a historical range for comparison.
Missing unrelated signals do not prevent an assessment. Use a supplied extremum directly when it supports the result.
Return one JSON object with the exact keys for the allowed action.
{"action":"assess","assessment":"insufficient_evidence","citations":[]}
Cite one to six distinct supplied references, or none for insufficient_evidence.
Return no additional fields or prose."""

_OPTIONAL_DETAIL = """
You may request detail once for one signal, up to 60 minutes within the observation.
{"action":"detail","signal":"memory_working_set","start":3960,"end":4020}
Use minute-aligned epoch seconds (exclusive start, inclusive end)."""
_ASSESS_ONLY = "\nReturn an assess action using the supplied measurements."


class InspectionTransport(Protocol):
    def count_input_tokens(self, system: str, data: str) -> int:
        """Reserve input tokens locally with the approved tokenizer and message framing."""

    async def complete(self, system: str, data: str, *, max_output_tokens: int) -> str:
        """Perform one cancellable request with the supplied output cap and zero retries."""


class _DetailRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    action: Literal["detail"]
    signal: str = Field(max_length=32)
    start: int
    end: int


class _Assessment(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    action: Literal["assess"]
    assessment: Literal["expected", "unusual", "insufficient_evidence"]
    citations: list[Annotated[str, Field(max_length=64)]] = Field(max_length=6)


_RESPONSE = TypeAdapter(Annotated[_DetailRequest | _Assessment, Field(discriminator="action")])


def _reference(references: dict, signal: str, unit: str, point: dict) -> list:
    alias = f"{signal}@{point['minute_end']}"
    references[alias] = {"signal": signal, "unit": unit, **point}
    return [alias, point["minute_end"], point["value"]]


def _summary(service: dict, references: dict, flagged_only: bool = False) -> dict:
    signals = {}
    selected = service["signals"]
    if flagged_only:
        # Only the deviating signals. If none deviates (an incomplete comparison), a small fixed context set.
        deviating = {n: s for n, s in selected.items() if s["baseline_comparison"].get("outside_minutes")}
        selected = deviating or {n: selected[n] for n in ("memory_working_set", "cpu_usage_total") if n in selected}
    for name, signal in selected.items():
        unit = signal["unit"]

        def extrema(row: dict) -> dict:
            output = {}
            for key in ("minimum", "peak"):
                point = row[key]
                if point is not None:
                    evidence_id = f"{signal['series_id']}:{point['minute_end']}"
                    output[key] = _reference(references, name, unit, {**point, "evidence_id": evidence_id})
            return output

        comparison = signal["baseline_comparison"]
        signals[name] = {
            "unit": unit,
            "usable_minutes": signal["usable_minutes"],
            "gap_count": signal["gap_count"],
            "median": signal["median"],
            **extrema(signal),
            "baseline": {key: comparison[key] for key in (
                "status", "baseline_samples", "p05", "median", "p95", "reference_low", "reference_high",
                "outside_minutes", "workload_match",
            ) if key in comparison},
            # A single day repeats the overall figures, so only multi-day windows carry a breakdown.
            **({"days": [
                {"day": day["utc_day_start"], "usable_minutes": day["usable_minutes"],
                 "expected_minutes": day["expected_minutes"], "median": day["median"], **extrema(day)}
                for day in signal["daily"]
            ]} if len(signal["daily"]) > 1 else {}),
        }
    return signals


# --- START MODIFICATION ---
# Use the same historical comparison for model citations and independent review evidence.
def _baseline_position(value: float, baseline: dict) -> str:
    if baseline["status"] != "historical_reference":
        return "unavailable"
    low = baseline.get("reference_low", baseline["p05"])    # None: decreases are not deviations
    if low is not None and value < low:
        return "below"
    if value > baseline.get("reference_high", baseline["p95"]):
        return "above"
    return "inside"


def _baseline_deviations(service: dict) -> list[dict]:
    deviations = []
    for name, signal in service["signals"].items():
        baseline = signal["baseline_comparison"]
        for key, direction in (("minimum", "below"), ("peak", "above")):
            point = signal[key]
            if point is not None and _baseline_position(point["value"], baseline) == direction:
                deviations.append({"signal": name, "unit": signal["unit"], **point,
                                   "evidence_id": f"{signal['series_id']}:{point['minute_end']}",
                                   "historical_position": direction,
                                   "baseline_p05": baseline["p05"], "baseline_p95": baseline["p95"],
                                   "reference_low": baseline["reference_low"], "reference_high": baseline["reference_high"],
                                   "workload_match": baseline["workload_match"]})
    return deviations


def _resolve_assessment(response: _Assessment, references: dict, signals: dict) -> dict:
    citations = response.citations
    if (len(set(citations)) != len(citations) or any(ref not in references for ref in citations)
            or (not citations and response.assessment != "insufficient_evidence")):
        raise ValueError("Unknown, repeated, or missing evidence reference")
    cited = [references[ref] for ref in citations]
    baselines = {name: signals[name]["baseline"] for name in sorted({point["signal"] for point in cited})}
    evidence = [
        {**point, "historical_position": _baseline_position(point["value"], baselines[point["signal"]])}
        for point in cited
    ]
    ticks = [point["minute_end"] for point in evidence]
    return {"assessment": response.assessment, "evidence": evidence,
            "baseline_by_signal": baselines,
            "first_cited_minute_end": min(ticks, default=None),
            "last_cited_minute_end": max(ticks, default=None), "impact": "unknown"}


def _assessment_conflict(decision: dict, signals: dict, deviations: list[dict]) -> str | None:
    assessment = decision["assessment"]
    if assessment == "unusual":
        if not any(point["historical_position"] in ("below", "above") for point in decision["evidence"]):
            return "no_cited_historical_deviation"
    elif assessment == "expected":
        if deviations:
            return "observed_historical_deviation"
        if not any(point["historical_position"] == "inside" for point in decision["evidence"]):
            return "no_cited_historical_comparison"
    elif any(signal["baseline"]["status"] == "historical_reference" and "minimum" in signal
             for signal in signals.values()):
        return "historical_comparison_available"
    return None
# --- END MODIFICATION ---


def prepare_saved_captures(observations: Sequence[Path], baseline: Sequence[Path] = (), *,
                           http: dict | None = None, http_baseline: Sequence[dict] = (), lifecycle: dict | None = None,
                           experiments: Sequence[dict] = (), throttling: dict | None = None):
    """Normalize a single snapshot for deterministic and optional model review."""
    windows = _load_windows(observations)
    history = _load_windows(baseline) if baseline else []
    return windows, _report_from_windows(windows, history, _impact(windows, http, http_baseline, experiments),
                                         _excluded(http_baseline),
                                         pod_lifecycle.load(lifecycle) if lifecycle is not None else None,
                                         experiments=experiments,
                                         throttling=cpu_throttling.load(throttling) if throttling is not None else None)


async def inspect_saved_captures(observations: Sequence[Path], transport: InspectionTransport, *,
                                 baseline: Sequence[Path] = ()) -> dict:
    """Inspect caller-approved synthetic or sanitized pod-resource captures."""
    windows, report = await asyncio.to_thread(prepare_saved_captures, observations, baseline)
    return await inspect_prepared_captures(windows, report, transport)


async def inspect_prepared_captures(windows, report: dict, transport: InspectionTransport, *,
                                     flagged_only: bool = False) -> dict:
    """Send only allowlisted metric data from the prepared snapshot under the inspection deadline.

    With flagged_only, services that deterministic triage calls noise are not sent to the provider
    and flagged services send only their deviating signals. This keeps a full seven-signal capture
    inside the per-call and per-run budgets.
    """
    start, end = report["observation_start"], report["observation_end"]
    loop = asyncio.get_running_loop()
    deadline = loop.time() + TIME_LIMIT_SECONDS
    calls = reserved_tokens = detail_requests = 0
    stopped = None

    services = report["services"]
    max_call_cost = MAX_INPUT_TOKENS + MAX_OUTPUT_TOKENS
    # Spend the call budget on flagged services first. Results keep the report order.
    priority = {"chronic": 0, "real": 0, "eligible": 0, "transient": 1, "unknown": 2, "noise": 3}   # eligible: saved before 2026-12-10
    order = sorted(range(len(services)), key=lambda i: (priority.get(services[i].get("triage", {}).get("verdict"), 2), i))
    results: list = [None] * len(services)
    for position, index in enumerate(order):
        service = services[index]
        identity = service["namespace"], service["service"]
        # MODIFIED: Preserve measured deviations when a provider cannot assess the service.
        result = {"namespace": identity[0], "service": identity[1],
                  "baseline_deviations": _baseline_deviations(service)}
        results[index] = result
        if flagged_only and service.get("triage", {}).get("verdict") == "noise":
            result.update(status="not_inspected", reason="no_deviation")
            continue
        if stopped is not None:
            result["status"] = stopped
            continue

        references: dict = {}
        data = {"observation_start": start, "observation_end": end,
                "unavailable_inputs": report["unavailable_inputs"], "signals": _summary(service, references, flagged_only)}
        # MODIFIED: Offer detail only when its follow-up fits alongside all remaining first assessments.
        calls_with_detail = len(services) - position + 1
        allow_detail = (
            detail_requests < MAX_DETAIL_REQUESTS
            and calls + calls_with_detail <= MAX_REQUESTS
            and reserved_tokens + calls_with_detail * max_call_cost <= MAX_TOTAL_TOKENS
        )
        for attempt in range(2):
            system = SYSTEM_PROMPT + (_OPTIONAL_DETAIL if not attempt and allow_detail else _ASSESS_ONLY)
            try:
                body = json.dumps(data, separators=(",", ":"), allow_nan=False)
            except ValueError:
                result["status"] = "invalid_evidence"
                break
            if len(system) + len(body) > MAX_PROMPT_BYTES:
                result["status"] = "page_budget"
                break
            try:
                count = transport.count_input_tokens(system, body)
                if type(count) is not int or count <= 0:
                    raise ValueError("Invalid token count")
            except Exception:
                result["status"] = stopped = "provider_error"
                break
            if count > MAX_INPUT_TOKENS:
                result["status"] = "page_budget"
                break
            cost = count + MAX_OUTPUT_TOKENS
            if calls >= MAX_REQUESTS or reserved_tokens + cost > MAX_TOTAL_TOKENS:
                result["status"] = stopped = "inspection_budget"
                break
            remaining = deadline - loop.time()
            if remaining <= 0:
                result["status"] = stopped = "inspection_timeout"
                break
            calls += 1
            reserved_tokens += cost
            try:
                payload = await asyncio.wait_for(
                    transport.complete(system, body, max_output_tokens=MAX_OUTPUT_TOKENS),
                    timeout=remaining,
                )
            except asyncio.TimeoutError:
                result["status"] = stopped = "inspection_timeout"
                break
            except Exception:
                result["status"] = stopped = "provider_error"
                break
            if loop.time() >= deadline:
                result["status"] = stopped = "inspection_timeout"
                break
            rejection = "response_size"
            try:
                if (not isinstance(payload, str) or len(payload) > MAX_RESPONSE_BYTES
                        or len(payload.encode()) > MAX_RESPONSE_BYTES):
                    raise ValueError("Invalid response size")
                rejection = "response_schema"
                response = _RESPONSE.validate_json(payload)
                if isinstance(response, _Assessment):
                    rejection = "assessment_evidence"
                    decision = _resolve_assessment(response, references, data["signals"])
                    conflict = _assessment_conflict(decision, data["signals"], result["baseline_deviations"])
                    if conflict:
                        result.update(status="invalid_output", reason=rejection, rejected_assessment={
                            **decision, "reason": conflict,
                        })
                    else:
                        result.update(decision, status="assessed")
                    break
                rejection = "detail_contract"
                if "detail" in data:
                    raise ValueError("A service may request detail only once")
                if not allow_detail:
                    result["status"] = "detail_budget"
                    break
                detail = _detail_page(windows, identity, response.signal, response.start, response.end)
            except ValueError:
                result.update(status="invalid_output", reason=rejection)
                break

            detail_requests += 1
            result["detail_request"] = {"signal": detail["signal"], "start": detail["detail_start"],
                                        "end": detail["detail_end"]}
            points = [
                _reference(references, detail["signal"], detail["unit"], point)
                if point["evidence_id"] else [None, point["minute_end"], None]
                for point in detail["points"]
            ]
            data["detail"] = {**result["detail_request"], "points": points}

    return {
        "schema": "chaosgen-telemetry-inspection/1", "prompt_version": PROMPT_VERSION,
        "status": ("complete" if all(service["status"] in ("assessed", "not_inspected") for service in results)
                   else "partial") if results else "no_services",
        "observation_start": start, "observation_end": end,
        "observation_capture_sha256": report["observation_capture_sha256"],
        "baseline_capture_sha256": report["baseline_capture_sha256"],
        "unavailable_inputs": report["unavailable_inputs"], "services": results,
        "usage": {"requests": calls, "reserved_tokens": reserved_tokens, "detail_requests": detail_requests},
    }
