"""Pure pretraining audit reconciliation and chronological split boundaries."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math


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
        "holdout_sources": holdouts,
        "fit_candidate_sources": sorted(set(normalized) - set(holdouts)),
    }
    payload["content_hash"] = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return payload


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
