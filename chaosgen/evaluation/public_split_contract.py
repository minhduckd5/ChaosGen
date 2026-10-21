"""Pure split declarations and history eligibility; does not load or score data."""

from __future__ import annotations

from dataclasses import dataclass
import math

from chaosgen.evaluation.corpus_contract import Window
from chaosgen.evaluation.public_metric_adapters import APPLICATIONS

HELD_OUT_APPLICATIONS = frozenset({"open5gs", "social_network"})


@dataclass(frozen=True)
class AcquisitionAssignment:
    application: str
    source: str
    run: str
    content_sha256: str
    role: str


def validate_application_splits(assignments: tuple[AcquisitionAssignment, ...]) -> dict:
    """All copies of an application/run or identical acquisition share a role."""
    groups, hashes = {}, {}
    for item in assignments:
        if (item.application not in APPLICATIONS or not item.source or not item.run
                or item.role not in {"source_train", "development", "final_target"}
                or len(item.content_sha256) != 64
                or any(c not in "0123456789abcdef" for c in item.content_sha256)):
            raise ValueError("Complete canonical split assignment required")
        if item.application in HELD_OUT_APPLICATIONS and item.role != "final_target":
            raise ValueError("Held-out application cannot enter source training/development")
        if item.application not in HELD_OUT_APPLICATIONS and item.role == "final_target":
            raise ValueError("Final-target application differs from predeclared holdouts")
        role = groups.setdefault((item.application, item.run), item.role)
        hash_group = hashes.setdefault(item.content_sha256, (item.application, item.role))
        if role != item.role or hash_group != (item.application, item.role):
            raise ValueError("Duplicate acquisition or application/run crosses split boundaries")
    by_application = {}
    for item in assignments:
        role = by_application.setdefault(item.application, item.role)
        if role != item.role:
            raise ValueError("An entire application must share a split role")
    return {"schema": "adaptive-application-splits/1",
            "held_out_applications": sorted(HELD_OUT_APPLICATIONS),
            "assigned_acquisition_groups": len(groups), "trained": False}


def plan_target_history(*, healthy: Window | None, evaluation: Window,
                        verified_healthy: bool, evidence: str | None,
                        dependency_horizon_seconds: int = 420,
                        fit_seconds: int = 1800, calibration_seconds: int = 3600) -> dict:
    """Independent threshold-only and local-fit partitions, or explicit unavailable.

    This plans metadata only. Availability also requires actual valid feature rows
    and labels, which a future evaluation runner must verify before fitting.
    """
    times = (dependency_horizon_seconds, fit_seconds, calibration_seconds)
    if any(type(value) is not int or value <= 0 or value % 60 for value in times):
        raise ValueError("Positive aligned support durations required")
    if dependency_horizon_seconds < 420:
        raise ValueError("Purge must cover rolling history plus the longest allowed counter interval")
    result = {"schema": "adaptive-target-history/1", "calibration": {"status": "UNAVAILABLE"},
              "local_fit": {"status": "UNAVAILABLE"}, "fitting_performed": False}
    if healthy is None or not verified_healthy or not evidence:
        reason = "healthy support or provenance unverified"
    elif healthy.start >= evaluation.start:
        reason = "healthy acquisition is not earlier than evaluation"
    else:
        begin = math.ceil(healthy.start / 60) * 60 + dependency_horizon_seconds
        latest = min(healthy.end, evaluation.start - dependency_horizon_seconds)
        calibration = Window(begin, begin + calibration_seconds)
        fit = Window(begin, begin + fit_seconds)
        local_calibration = Window(fit.end + dependency_horizon_seconds,
                                   fit.end + dependency_horizon_seconds + calibration_seconds)
        for name, ending, windows in (
            ("calibration", calibration.end, {"threshold": vars(calibration)}),
            ("local_fit", local_calibration.end, {"fit": vars(fit), "threshold": vars(local_calibration)}),
        ):
            result[name] = {"status": "PLANNED" if ending <= latest else "UNAVAILABLE",
                            "reason": "requires valid-row verification" if ending <= latest
                            else "insufficient disjoint purged healthy support",
                            "windows": windows if ending <= latest else {}, "evidence": evidence}
        return result
    for name in ("calibration", "local_fit"):
        result[name]["reason"] = reason
    return result
