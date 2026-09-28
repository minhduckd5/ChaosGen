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


# MODIFIED: Resolve failed primary holdouts only through the priority frozen before audit.
def resolve_source_holdouts(assignment: dict, certified_sources: list[str]) -> dict:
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
    certified = set(certified_sources)
    if len(certified) != len(certified_sources) or not certified.issubset(priority):
        raise ValueError("Certified sources must be unique members of the assignment")
    holdouts = [source_id for source_id in priority if source_id in certified][:holdout_count]
    status = "resolved" if len(holdouts) == holdout_count else "blocked_insufficient_holdouts"
    result = {
        "policy_id": assignment.get("policy_id"),
        "assignment_content_hash": assignment.get("content_hash"),
        "status": status,
        "holdout_sources": sorted(holdouts),
        "fit_sources": sorted(certified - set(holdouts)),
        "uncertified_primary_holdouts": sorted(
            set(assignment.get("holdout_sources", [])) - certified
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
