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


def reconcile_baseline(windows: list[Window], *, audit_coverage: list[Window],
                       mutation_windows: list[Window], healthy_windows: list[Window],
                       lookback_seconds: float, settling_seconds: float) -> dict:
    """No audit event is not a health certificate; unknown coverage is quarantined."""
    if not all(math.isfinite(v) and v >= 0 for v in (lookback_seconds, settling_seconds)):
        raise ValueError("Invalid exclusion horizon")
    exclusions = [Window(w.start - lookback_seconds, w.end + settling_seconds)
                  for w in mutation_windows]
    accepted, quarantine = [], []
    for w in sorted(set(windows)):
        covered = any(c.start <= w.start - lookback_seconds and c.end >= w.end
                      for c in audit_coverage)
        healthy = any(c.start <= w.start and c.end >= w.end for c in healthy_windows)
        contaminated = any(w.overlaps(c) for c in exclusions)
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
    result = {"accepted": accepted, "quarantined": quarantine}
    result["content_hash"] = hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()
    return result


def chronological_split(windows: list[Window], *, train_end: float, validation_end: float,
                        episodes: list[Window], dependency_horizon: float) -> dict:
    """Quarantine whole crossing episodes and purge feature support around boundaries."""
    if not all(math.isfinite(v) for v in (train_end, validation_end, dependency_horizon)):
        raise ValueError("Non-finite split policy")
    if train_end >= validation_end or dependency_horizon < 0:
        raise ValueError("Invalid chronological split policy")
    boundaries = (train_end, validation_end)
    crossing = [e for e in episodes if any(e.start < b < e.end for b in boundaries)]
    result = {"train": [], "validation": [], "test": [], "quarantined": []}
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
        raw_support = Window(w.start - dependency_horizon, w.end)
        purged = any(raw_support.start <= b + dependency_horizon and raw_support.end >= b - dependency_horizon
                     for b in boundaries)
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
