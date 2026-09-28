"""Pure pretraining audit reconciliation and chronological split boundaries."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass


# --- START MODIFICATION ---
# No estimator, scaler, or imputer is fit during corpus preparation.
@dataclass(frozen=True, order=True)
class Window:
    start: float
    end: float

    def __post_init__(self):
        if not math.isfinite(self.start) or not math.isfinite(self.end) or self.end <= self.start:
            raise ValueError("A window requires finite increasing bounds")

    def overlaps(self, other: Window) -> bool:
        return self.start < other.end and other.start < self.end


# MODIFIED: One immutable policy drives baseline reconciliation and split embargoes.
@dataclass(frozen=True)
class CorpusBoundaryPolicy:
    policy_id: str
    dependency_horizon_seconds: float
    settling_seconds: float

    def __post_init__(self):
        values = (self.dependency_horizon_seconds, self.settling_seconds)
        if not self.policy_id or not all(math.isfinite(value) and value >= 0 for value in values):
            raise ValueError("Boundary policy requires an id and finite non-negative horizons")

    def as_dict(self) -> dict:
        return {
            "policy_id": self.policy_id,
            "dependency_horizon_seconds": self.dependency_horizon_seconds,
            "settling_seconds": self.settling_seconds,
        }


# MODIFIED: Freeze public-source certification thresholds before adapter outcomes exist.
@dataclass(frozen=True)
class SourceCertificationPolicy:
    policy_id: str = "entity-v2-source-certification/1"
    required_signal_families: tuple[str, ...] = (
        "traffic", "errors", "latency", "resource_saturation", "availability", "logs",
    )
    minimum_holdout_application_families: int = 2
    minimum_holdout_fault_episodes: int = 5
    minimum_holdout_episodes_per_family: int = 5
    minimum_holdout_healthy_windows: int = 500
    minimum_log_metric_match_ratio: float = 0.95

    def __post_init__(self):
        if not self.policy_id or len(set(self.required_signal_families)) != len(
            self.required_signal_families
        ):
            raise ValueError("Source certification policy requires a stable id and unique families")
        values = (
            self.minimum_holdout_application_families,
            self.minimum_holdout_fault_episodes,
            self.minimum_holdout_episodes_per_family,
            self.minimum_holdout_healthy_windows,
        )
        if any(not isinstance(value, int) or value < 1 for value in values):
            raise ValueError("Source certification thresholds must be positive integers")
        if not 0 < self.minimum_log_metric_match_ratio <= 1:
            raise ValueError("Log-to-metric match ratio must be in (0, 1]")

    def as_dict(self) -> dict:
        return {
            "policy_id": self.policy_id,
            "required_signal_families": list(self.required_signal_families),
            "minimum_holdout_application_families": self.minimum_holdout_application_families,
            "minimum_holdout_fault_episodes": self.minimum_holdout_fault_episodes,
            "minimum_holdout_episodes_per_family": self.minimum_holdout_episodes_per_family,
            "minimum_holdout_healthy_windows": self.minimum_holdout_healthy_windows,
            "minimum_log_metric_match_ratio": self.minimum_log_metric_match_ratio,
        }


# MODIFIED: Derive fit/evaluation/holdout eligibility from evidence instead of a reviewer label.
def evaluate_source_certification(evidence: dict, *, policy: SourceCertificationPolicy) -> dict:
    families = set(evidence.get("signal_families", []))
    application_families = set(evidence.get("application_signal_families", []))
    alignment = evidence.get("log_metric_alignment") or {}
    log_total = alignment.get("total_log_events", 0)
    log_matched = alignment.get("matched_log_events", 0)
    if any(not isinstance(value, int) or value < 0 for value in (log_total, log_matched)):
        raise ValueError("Log-to-metric alignment counts must be non-negative integers")
    if log_matched > log_total:
        raise ValueError("Matched log events cannot exceed total log events")
    alignment_payload = {key: value for key, value in alignment.items() if key != "content_hash"}
    alignment_hash = hashlib.sha256(
        json.dumps(alignment_payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    log_alignment_verified = (
        log_total > 0 and log_matched / log_total >= policy.minimum_log_metric_match_ratio
        and alignment.get("status") == "accepted"
        and alignment.get("minimum_match_ratio") == policy.minimum_log_metric_match_ratio
        and alignment.get("content_hash") == alignment_hash
    )
    if not log_alignment_verified:
        families.discard("logs")
        application_families.discard("logs")
    required = set(policy.required_signal_families)
    episodes_by_family = evidence.get("fault_episodes_by_family", {})
    if not isinstance(episodes_by_family, dict) or any(
        not isinstance(name, str) or not isinstance(count, int) or count < 0
        for name, count in episodes_by_family.items()
    ):
        raise ValueError("Fault episode support must be a non-negative count by family")
    evaluation_families = set(evidence.get("evaluation_families", episodes_by_family))
    healthy_rows = evidence.get("accepted_healthy_rows", 0)
    healthy_windows = evidence.get("accepted_healthy_evaluation_windows", 0)
    if any(not isinstance(value, int) or value < 0 for value in (healthy_rows, healthy_windows)):
        raise ValueError("Accepted healthy support must use non-negative integer counts")

    fit_checks = {
        "manual_semantic_review_missing": evidence.get("manual_review_status") != "accepted",
        "manual_review_evidence_missing": not bool(evidence.get("manual_review_evidence_hash")),
        "entity_v2_transform_unverified": not bool(evidence.get("v2_transform_verified")),
        "transform_determinism_unverified": not bool(evidence.get("deterministic_transform_verified")),
        "timestamp_mapping_unverified": not bool(evidence.get("timestamp_mapping_verified")),
        "entity_mapping_unverified": not bool(evidence.get("entity_mapping_verified")),
        "healthy_fit_rows_missing": healthy_rows < 1,
        "required_signal_family_missing": not bool(families & required),
    }
    fit_reasons = sorted(reason for reason, failed in fit_checks.items() if failed)
    fit_eligible = not fit_reasons

    evaluation_checks = {
        "fit_not_certified": not fit_eligible,
        "fault_label_mapping_unverified": not bool(evidence.get("fault_label_mapping_verified")),
        "timestamped_fault_episodes_missing": sum(episodes_by_family.values()) < 1,
    }
    evaluation_reasons = sorted(reason for reason, failed in evaluation_checks.items() if failed)
    evaluation_eligible = not evaluation_reasons

    supported_evaluation_families = evaluation_families & required
    holdout_checks = {
        "evaluation_not_certified": not evaluation_eligible,
        "application_family_support_insufficient": len(application_families & required)
        < policy.minimum_holdout_application_families,
        "fault_episode_support_insufficient": sum(episodes_by_family.values())
        < policy.minimum_holdout_fault_episodes,
        "per_family_episode_support_insufficient": not supported_evaluation_families or any(
            episodes_by_family.get(family, 0) < policy.minimum_holdout_episodes_per_family
            for family in supported_evaluation_families
        ),
        "healthy_evaluation_windows_insufficient": healthy_windows
        < policy.minimum_holdout_healthy_windows,
    }
    holdout_reasons = sorted(reason for reason, failed in holdout_checks.items() if failed)
    holdout_eligible = not holdout_reasons
    return {
        "policy_id": policy.policy_id,
        "fit_eligible": fit_eligible,
        "evaluation_eligible": evaluation_eligible,
        "holdout_eligible": holdout_eligible,
        "fit_reason_codes": fit_reasons,
        "evaluation_reason_codes": evaluation_reasons,
        "holdout_reason_codes": holdout_reasons,
        "effective_signal_families": sorted(families & required),
        "log_family_certified": log_alignment_verified,
    }


# MODIFIED: Count matched log events only when canonical entity and metric time overlap.
def assess_log_metric_alignment(
    log_events: list[tuple[str, float]], metric_windows: dict[str, list[Window]],
    *, minimum_match_ratio: float,
) -> dict:
    if not 0 < minimum_match_ratio <= 1:
        raise ValueError("Minimum match ratio must be in (0, 1]")
    matched = 0
    unmapped = 0
    outside_window = 0
    for entity, timestamp in log_events:
        if not entity or entity == "_system" or not math.isfinite(timestamp):
            unmapped += 1
        elif entity not in metric_windows:
            unmapped += 1
        elif any(window.start <= timestamp < window.end for window in metric_windows[entity]):
            matched += 1
        else:
            outside_window += 1
    total = len(log_events)
    ratio = matched / total if total else 0.0
    result = {
        "total_log_events": total,
        "matched_log_events": matched,
        "unmapped_entity_events": unmapped,
        "outside_metric_window_events": outside_window,
        "match_ratio": ratio,
        "minimum_match_ratio": minimum_match_ratio,
        "status": "accepted" if total and ratio >= minimum_match_ratio else "blocked",
    }
    result["content_hash"] = hashlib.sha256(
        json.dumps(result, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return result


# MODIFIED: Holdout membership is fixed by source identity before audit outcomes exist.
def predeclare_source_holdouts(source_ids: list[str], *, holdout_count: int,
                               policy_id: str, selection_salt: str) -> dict:
    normalized = sorted(source_ids)
    if len(normalized) != len(set(normalized)) or not normalized:
        raise ValueError("Source ids must be unique and non-empty")
    if not 0 < holdout_count < len(normalized) or not policy_id or not selection_salt:
        raise ValueError("Invalid whole-source holdout policy")
    ranked = sorted(
        normalized,
        key=lambda source_id: hashlib.sha256(
            f"{policy_id}\0{selection_salt}\0{source_id}".encode()
        ).hexdigest(),
    )
    holdouts = sorted(ranked[:holdout_count])
    payload = {
        "policy_id": policy_id,
        "selection": "sha256(policy_id, selection_salt, source_id)",
        "selection_salt": selection_salt,
        "holdout_count": holdout_count,
        "holdout_priority": ranked,
        "holdout_sources": holdouts,
        "reserve_holdout_sources": ranked[holdout_count:],
        "fit_candidate_sources": sorted(set(normalized) - set(holdouts)),
    }
    payload["content_hash"] = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return payload


# MODIFIED: Resolve only eligible holdouts and preserve the minimum independent fit pool.
def resolve_source_holdouts(assignment: dict, source_eligibility: dict[str, dict]) -> dict:
    hashed_assignment = {key: value for key, value in assignment.items() if key != "content_hash"}
    expected_hash = hashlib.sha256(
        json.dumps(hashed_assignment, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    if assignment.get("content_hash") != expected_hash:
        raise ValueError("Holdout assignment integrity verification failed")
    priority = assignment.get("holdout_priority")
    holdout_count = assignment.get("holdout_count")
    if not isinstance(priority, list) or len(priority) != len(set(priority)):
        raise ValueError("Holdout assignment lacks a valid predeclared priority")
    if not isinstance(holdout_count, int) or not 0 < holdout_count < len(priority):
        raise ValueError("Holdout assignment has an invalid holdout count")
    if not isinstance(source_eligibility, dict) or not set(source_eligibility).issubset(priority):
        raise ValueError("Source eligibility must name members of the assignment")
    for source_id, eligibility in source_eligibility.items():
        if not isinstance(eligibility, dict) or not all(
            isinstance(eligibility.get(key), bool)
            for key in ("fit_eligible", "evaluation_eligible", "holdout_eligible")
        ):
            raise ValueError(f"Source {source_id} has incomplete certification flags")
        if eligibility["holdout_eligible"] and not (
            eligibility["fit_eligible"] and eligibility["evaluation_eligible"]
        ):
            raise ValueError(f"Source {source_id} has inconsistent certification flags")
    holdouts = [source_id for source_id in priority if source_eligibility.get(
        source_id, {}
    ).get("holdout_eligible")][:holdout_count]
    fit_sources = sorted(source_id for source_id in priority
                         if source_id not in holdouts and source_eligibility.get(
                             source_id, {}
                         ).get("fit_eligible"))
    minimum_fit_sources = 6
    if len(holdouts) < holdout_count:
        status = "blocked_insufficient_holdouts"
    elif len(fit_sources) < minimum_fit_sources:
        status = "blocked_insufficient_fit_sources"
    else:
        status = "resolved"
    result = {
        "policy_id": assignment.get("policy_id"),
        "assignment_content_hash": assignment.get("content_hash"),
        "status": status,
        "holdout_sources": sorted(holdouts),
        "fit_sources": fit_sources,
        "minimum_fit_sources": minimum_fit_sources,
        "uncertified_primary_holdouts": sorted(
            source_id for source_id in assignment.get("holdout_sources", [])
            if not source_eligibility.get(source_id, {}).get("holdout_eligible")
        ),
    }
    result["content_hash"] = hashlib.sha256(
        json.dumps(result, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return result


def reconcile_baseline(windows: list[Window], *, audit_coverage: list[Window],
                       mutation_windows: list[Window], healthy_windows: list[Window],
                       boundary_policy: CorpusBoundaryPolicy) -> dict:
    """No audit event is not a health certificate; unknown coverage is quarantined."""
    horizon = boundary_policy.dependency_horizon_seconds
    exclusions = [Window(w.start, w.end + boundary_policy.settling_seconds)
                  for w in mutation_windows]
    accepted, quarantine = [], []
    for w in sorted(set(windows)):
        raw_support = Window(w.start - horizon, w.end)
        covered = any(c.start <= raw_support.start and c.end >= raw_support.end
                      for c in audit_coverage)
        healthy = any(c.start <= raw_support.start and c.end >= raw_support.end
                      for c in healthy_windows)
        contaminated = any(raw_support.overlaps(c) for c in exclusions)
        row = {"start": w.start, "end": w.end}
        if covered and healthy and not contaminated:
            accepted.append(row)
        else:
            row["reasons"] = [reason for condition, reason in (
                (not covered, "audit_coverage_unverified"),
                (not healthy, "health_unverified"),
                (contaminated, "mutation_or_recovery_window"),
            ) if condition]
            quarantine.append(row)
    result = {"accepted": accepted, "quarantined": quarantine,
              "boundary_policy": boundary_policy.as_dict()}
    result["content_hash"] = hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()
    return result


# MODIFIED: Partition a live corpus at proof and mutation boundaries before certification.
def reconcile_baseline_segments(
    requested: Window, *, audit_coverage: list[Window], mutation_windows: list[Window],
    healthy_windows: list[Window], boundary_policy: CorpusBoundaryPolicy,
) -> dict:
    def merge_adjacent(windows: list[Window]) -> list[Window]:
        merged: list[Window] = []
        for current in sorted(set(windows)):
            if merged and current.start <= merged[-1].end:
                previous = merged.pop()
                merged.append(Window(previous.start, max(previous.end, current.end)))
            else:
                merged.append(current)
        return merged

    audit_coverage = merge_adjacent(audit_coverage)
    healthy_windows = merge_adjacent(healthy_windows)
    mutation_windows = merge_adjacent(mutation_windows)
    horizon = boundary_policy.dependency_horizon_seconds
    settling = boundary_policy.settling_seconds
    cut_points = {requested.start, requested.end}
    for window in (*audit_coverage, *healthy_windows):
        cut_points.update((window.start, window.start + horizon, window.end))
    for window in mutation_windows:
        cut_points.update((window.start, window.end + settling,
                           window.end + settling + horizon))
    bounded = sorted(point for point in cut_points if requested.start <= point <= requested.end)
    segments = [Window(start, end) for start, end in zip(bounded, bounded[1:]) if end > start]
    proof = reconcile_baseline(
        segments, audit_coverage=audit_coverage, mutation_windows=mutation_windows,
        healthy_windows=healthy_windows, boundary_policy=boundary_policy,
    )
    accepted = proof["accepted"]
    quarantined = proof["quarantined"]
    result = {
        "schema": "entity-baseline-segments/1",
        "requested": {"start": requested.start, "end": requested.end},
        "accepted": accepted,
        "quarantined": quarantined,
        "accepted_seconds": sum(item["end"] - item["start"] for item in accepted),
        "quarantined_seconds": sum(item["end"] - item["start"] for item in quarantined),
        "boundary_policy": boundary_policy.as_dict(),
    }
    result["content_hash"] = hashlib.sha256(
        json.dumps(result, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return result


def chronological_split(windows: list[Window], *, train_end: float, validation_end: float,
                        episodes: list[Window], boundary_policy: CorpusBoundaryPolicy) -> dict:
    """Quarantine whole crossing episodes and purge feature support around boundaries."""
    horizon = boundary_policy.dependency_horizon_seconds
    if not all(math.isfinite(v) for v in (train_end, validation_end)):
        raise ValueError("Non-finite split policy")
    if train_end >= validation_end:
        raise ValueError("Invalid chronological split policy")
    boundaries = (train_end, validation_end)
    result = {"train": [], "validation": [], "test": [], "quarantined": [],
              "boundary_policy": boundary_policy.as_dict()}
    # Merge correlated/overlapping episodes before grouping, including transitive chains.
    groups: list[Window] = []
    for episode in sorted(episodes):
        if groups and episode.start <= groups[-1].end:
            previous = groups.pop()
            groups.append(Window(previous.start, max(previous.end, episode.end)))
        else:
            groups.append(episode)
    crossing = [e for e in groups if any(e.start < b < e.end for b in boundaries)]
    for w in sorted(set(windows)):
        raw_support = Window(w.start - horizon, w.end)
        # MODIFIED: A zero horizon still purges windows that directly cross a boundary.
        purged = any(
            raw_support.start < boundary < raw_support.end
            if horizon == 0
            else raw_support.overlaps(Window(boundary - horizon, boundary + horizon))
            for boundary in boundaries
        )
        if purged or any(raw_support.overlaps(e) for e in crossing):
            bucket = "quarantined"
        elif w.end <= train_end:
            bucket = "train"
        elif w.start >= validation_end:
            bucket = "test"
        else:
            bucket = "validation"
        result[bucket].append({"start": w.start, "end": w.end})
    result["sufficient_support"] = all(result[key] for key in ("train", "validation", "test"))
    return result
# --- END MODIFICATION ---
