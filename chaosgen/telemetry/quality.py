"""Versioned quality policies and conservative, query-local evidence decisions."""

from __future__ import annotations

import hashlib
import json
import math

from pydantic import BaseModel, ConfigDict, Field

from chaosgen.schemas.telemetry import TelemetryDataset


# --- START MODIFICATION ---
# Policies are operator input; confidence never bypasses a hard evidence floor.
class TelemetryQualityPolicy(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    policy_id: str = "kubernetes"
    version: str = "1"
    cadence_seconds: float = Field(default=60, gt=0)
    min_coverage: float = Field(default=0.8, ge=0.6, le=1)
    max_gap_cadences: float = Field(default=3, ge=1, le=5)
    max_freshness_cadences: float = Field(default=2, ge=0, le=5)
    max_clock_skew_seconds: float = Field(default=5, ge=0, le=30)

    @property
    def fingerprint(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


def resolve_quality_policy(runtime: str, overrides: dict | None = None) -> TelemetryQualityPolicy:
    presets = {"kubernetes": 60, "docker": 60, "host": 120}
    if runtime not in presets:
        raise ValueError(f"Unsupported telemetry quality runtime: {runtime}")
    values = {"policy_id": runtime, "cadence_seconds": presets[runtime]}
    values.update(overrides or {})
    return TelemetryQualityPolicy.model_validate(values)


def series_continuity(series, start: float, end: float, cadence: float) -> dict:
    """Worst member wins: duplicates or a dense neighbour cannot hide a gap."""
    if cadence <= 0 or not math.isfinite(cadence) or end <= start:
        raise ValueError("Invalid query window or cadence")
    expected = int((end - start) / cadence) + 1
    ratios, gaps, freshness, observed = [], [], [], []
    invalid, skew = 0, 0.0
    for item in series:
        times = set()
        for sample in item.samples:
            if not math.isfinite(sample.timestamp) or not math.isfinite(sample.value):
                invalid += 1
                continue
            if sample.timestamp < start or sample.timestamp > end:
                skew = max(skew, start - sample.timestamp, sample.timestamp - end)
                continue
            times.add(sample.timestamp)
        ordered = sorted(times)
        # Occupied cadence slots prevent oversampling from inflating coverage.
        slots = {int((stamp - start) / cadence) for stamp in ordered}
        ratios.append(min(1.0, len(slots) / expected))
        gaps.append(max([b - a for a, b in zip([start] + ordered, ordered + [end])], default=end - start))
        freshness.append(end - ordered[-1] if ordered else end - start)
        observed.extend(ordered)
    return {
        "expected_samples": expected * max(1, len(series)),
        "coverage_ratio": min(ratios, default=0),
        "max_gap_seconds": max(gaps, default=end - start),
        "freshness_seconds": max(freshness, default=end - start),
        "requested_start": start, "requested_end": end,
        "observed_start": min(observed, default=None),
        "observed_end": max(observed, default=None),
        "cadence_seconds": cadence, "invalid_samples": invalid,
        "clock_skew_seconds": skew,
    }


def causal_quality(dataset: TelemetryDataset, policy: TelemetryQualityPolicy,
                   *, window_kind: str = "analysis") -> dict:
    records = [r for r in dataset.provenance if r.required and r.query_id != "raw_logs"]
    reasons = []
    if not dataset.connect_profile_id or not dataset.source_fingerprint or not dataset.source_binding_verified:
        reasons.append("unbound telemetry source")
    if not records:
        reasons.append("no required query provenance")
    start, end = dataset.collection_start.timestamp(), dataset.collection_end.timestamp()
    for r in records:
        failures = []
        cadence = r.cadence_seconds or policy.cadence_seconds
        if r.status.value in ("failed", "empty") or r.error:
            failures.append("required query unsuccessful")
        if r.coverage_ratio < policy.min_coverage:
            failures.append("coverage below floor")
        if r.truncated or r.invalid_samples:
            failures.append("truncated or invalid samples")
        if r.requested_start != start or r.requested_end != end:
            failures.append("window provenance mismatch")
        if r.max_gap_seconds is None or r.max_gap_seconds > cadence * policy.max_gap_cadences:
            failures.append("continuity unverified or gap too large")
        if r.freshness_seconds is None or r.freshness_seconds > cadence * policy.max_freshness_cadences:
            failures.append("freshness unverified or stale")
        if r.clock_skew_seconds > policy.max_clock_skew_seconds:
            failures.append("source clock outside window")
        reasons.extend(f"{r.query_id}: {failure}" for failure in failures)
    payload = {
        "policy_version": policy.version, "policy_hash": policy.fingerprint,
        "window_kind": window_kind, "window_start": dataset.collection_start,
        "window_end": dataset.collection_end,
        "causal_passed": not reasons, "causal_reasons": reasons,
        "data_quality_confidence": min((r.coverage_ratio for r in records), default=0),
        "resolved_thresholds": {key: float(value) for key, value in policy.model_dump().items()
                                if isinstance(value, (int, float))},
        "expected_samples": sum(r.expected_samples for r in records),
        "observed_samples": sum(r.sample_count for r in records),
        "max_gap_seconds": max((r.max_gap_seconds or 0 for r in records), default=0),
        "freshness_seconds": max((r.freshness_seconds or 0 for r in records), default=0),
    }
    evidence = {"quality": payload, "queries": [r.model_dump() for r in dataset.provenance],
                "source": dataset.source_fingerprint, "connect": dataset.connect_profile_id}
    payload["envelope_id"] = hashlib.sha256(
        json.dumps(evidence, sort_keys=True, default=str).encode()).hexdigest()
    return payload
# --- END MODIFICATION ---
