"""Pure split declarations and history eligibility; does not load or score data."""

from __future__ import annotations

from dataclasses import dataclass
import math

from chaosgen.evaluation.corpus_contract import Window
from chaosgen.evaluation.public_metric_adapters import APPLICATIONS

HELD_OUT_APPLICATIONS = frozenset({"train_ticket", "open5gs", "social_network"})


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
    return {"schema": "adaptive-application-splits/2",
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


@dataclass(frozen=True)
class HealthyAcquisition:
    """Reviewed acquisition identity, not a claim inferred from its filename."""

    run: str
    content_sha256: str
    window: Window
    evidence: str


def plan_separate_acquisitions(*, application: str, healthy: tuple[HealthyAcquisition, ...],
                               evaluation_run: str, evaluation: Window,
                               independence_verified: bool,
                               mode: str = "earlier_history") -> dict:
    """Predeclare bounded B/C portions without reading or scoring any payload.

    Separate healthy recordings may be later only in explicit retrospective
    mode. SocialNetwork uses different acquisitions for fit and calibration.
    """
    if application not in HELD_OUT_APPLICATIONS or mode not in {"earlier_history", "retrospective"}:
        raise ValueError("Explicit supported target and chronology mode required")
    result = {"schema": "adaptive-separate-history/2", "mode": mode,
              "calibration": {"status": "UNAVAILABLE"},
              "local_fit": {"status": "UNAVAILABLE"}, "fitting_performed": False}
    if application == "open5gs":
        reason = "predeclared transfer-only target"
    elif not independence_verified:
        reason = "independent acquisition provenance unverified"
    else:
        hashes, runs, eligible = set(), set(), []
        for item in sorted(healthy, key=lambda item: item.run):
            if (not item.run or item.run == evaluation_run or item.run in runs
                    or item.content_sha256 in hashes or len(item.content_sha256) != 64
                    or any(c not in "0123456789abcdef" for c in item.content_sha256)
                    or not item.evidence):
                raise ValueError("Unique reviewed independent acquisition identity required")
            hashes.add(item.content_sha256)
            runs.add(item.run)
            if mode == "earlier_history" and item.window.end > evaluation.start:
                continue
            begin = math.ceil(item.window.start / 60) * 60 + 420
            label = ("separate healthy acquisition, not earlier history"
                     if item.window.end > evaluation.start else "separate earlier healthy acquisition")
            eligible.append((item, begin, label))
        if application == "social_network":
            usable = [(item, begin, label) for item, begin, label in eligible
                      if begin + 900 <= item.window.end]
            if usable:
                # With two acquisitions use the first for fitting, second for
                # both B/C calibration. Never choose using detector outcomes.
                fit, cal = usable[0], usable[1] if len(usable) > 1 else usable[0]
                item, begin, label = cal
                result["calibration"] = {"status": "PLANNED", "threshold_run": item.run,
                    "windows": {"threshold": vars(Window(begin, begin + 900))}, "chronology": label}
                if len(usable) > 1:
                    item, begin, label = fit
                    result["local_fit"] = {**result["calibration"], "fit_run": item.run,
                        "windows": {**result["calibration"]["windows"],
                                    "fit": vars(Window(begin, begin + 900))},
                        "fit_chronology": label}
        else:
            for item, begin, label in eligible:
                fit = Window(begin, begin + 1800)
                cal = Window(fit.end + 420, fit.end + 420 + 3600)
                if cal.end <= item.window.end:
                    result["calibration"] = {"status": "PLANNED", "threshold_run": item.run,
                        "windows": {"threshold": vars(cal)}, "chronology": label}
                    result["local_fit"] = {**result["calibration"], "fit_run": item.run,
                        "windows": {"fit": vars(fit), "threshold": vars(cal)}}
                    break
        for name in ("calibration", "local_fit"):
            if result[name]["status"] == "UNAVAILABLE":
                result[name]["reason"] = "insufficient verified independent healthy support"
        return result
    for name in ("calibration", "local_fit"):
        result[name]["reason"] = reason
    return result
