"""Frozen batch scoring of an explicitly admitted new-window bundle; no fitting."""

import math
from pathlib import Path

import numpy as np

from chaosgen.ingestion.lab_domain_bundle import (
    digest,
    file_digest,
    load_bundle,
    mirrored_write,
    safe_folder,
)
from chaosgen.ml.lab_domain_backend import MANIFEST_HASH, load_candidate, score_frame
from chaosgen.ml.lab_domain_window import build_features


def consecutive_events(rows):
    """One event per run; gaps, abstentions, UID or segment changes break a run."""
    events = []
    for (entity, uid, segment), part in rows.groupby(
        ["entity", "entity_uid", "segment_id"], sort=True
    ):
        start, end, confirmed = None, None, None
        for row in part.sort_values("timestamp").itertuples():
            contiguous = end is not None and abs(row.timestamp - end - 60) < 0.001
            if row.status != "positive" or (end is not None and not contiguous):
                if confirmed is not None:
                    events.append(
                        {
                            "entity": entity,
                            "entity_uid": uid,
                            "segment_id": segment,
                            "start": start,
                            "confirmed_at": confirmed,
                            "end": end,
                        }
                    )
                start, end, confirmed = None, None, None
            if row.status == "positive":
                if start is None:
                    start = row.timestamp
                elif confirmed is None:
                    confirmed = row.timestamp
                end = row.timestamp
        if confirmed is not None:
            events.append(
                {
                    "entity": entity,
                    "entity_uid": uid,
                    "segment_id": segment,
                    "start": start,
                    "confirmed_at": confirmed,
                    "end": end,
                }
            )
    return events


def records(frame):
    frame = frame.replace([np.inf, -np.inf], np.nan).astype(object)
    return frame.where(frame.notna(), None).to_dict("records")


def score_bundle(
    primary,
    backup,
    bundle_hash,
    approval,
    approval_hash,
    output,
    mirror,
    *,
    fixture_candidate=None,
):
    """No model is loaded until exact bundle/candidate/scoring approval is verified."""
    if digest(approval) != approval_hash or not approval.get("scoring_approved"):
        raise PermissionError("Separate exact-window scoring approval required")
    if (
        approval["bundle_sha256"] != bundle_hash
        or approval["candidate_manifest_sha256"] != MANIFEST_HASH
    ):
        raise ValueError("Frozen candidate/bundle approval mismatch")
    registration, items = load_bundle(primary, backup, bundle_hash)
    if (
        approval["window_id"] != registration["window_id"]
        or approval["context"] != registration["context"]
    ):
        raise ValueError("Window/context mismatch")
    if registration["context"] == "fixture":
        if fixture_candidate is None:
            raise PermissionError("Fixture must not load real candidate artifacts")
        candidate = fixture_candidate
    else:
        if fixture_candidate is not None:
            raise PermissionError("Live scoring cannot substitute a fixture model")
        expected_code = {
            name: file_digest(Path(__file__).with_name(filename))
            for name, filename in (
                ("scorer", "lab_domain_batch.py"),
                ("transform", "lab_domain_transform.py"),
                ("window_adapter", "lab_domain_window.py"),
            )
        }
        if approval.get("code_sha256") != expected_code:
            raise ValueError("Scoring code differs from exact approved revision")
        candidate = load_candidate()
    frame, quality = build_features(registration, items)
    spec, scalers, thresholds, models = candidate
    for group in thresholds.values():
        if not math.isfinite(group["value"]):
            raise ValueError("Invalid frozen threshold")
    known = {
        entity for group in spec["groups"].values() for entity in group["entities"]
    }
    if set(frame.entity) - known:
        raise ValueError("Unregistered entity would be dropped by group scorer")
    if frame.duplicated(["entity", "entity_uid", "segment_id", "timestamp"]).any():
        raise ValueError("Ambiguous duplicate scoring row")
    rows, _ = score_frame(frame, spec, scalers, thresholds, models)
    if len(rows) != len(frame):
        raise ValueError("Scorer silently dropped evidence rows")
    summary = []
    for (group, entity), part in rows.groupby(["group", "entity"], sort=True):
        valid = int(part.score.notna().sum())
        summary.append(
            {
                "group": group,
                "entity": entity,
                "rows": len(part),
                "scoreable": valid,
                "coverage": valid / len(part),
                "positive": int((part.status == "positive").sum()),
            }
        )
    raw = quality.pop("raw")
    readiness = records(
        raw.loc[
            raw.availability.notna() & (raw.availability < 1),
            ["entity", "entity_uid", "segment_id", "timestamp", "availability"],
        ]
    )
    report = {
        "schema": "lab-domain-batch/1",
        "scope": "lab-domain, not certified",
        "expected_candidate_manifest_sha256": MANIFEST_HASH,
        "candidate_manifest_sha256": MANIFEST_HASH
        if registration["context"] != "fixture"
        else None,
        "candidate_artifacts_verified": registration["context"] != "fixture",
        "bundle_sha256": bundle_hash,
        "approval_sha256": approval_hash,
        "quality": quality,
        "summary": summary,
        "rows": records(rows),
        "two_bin_events": consecutive_events(rows),
        "readiness_rule": readiness,
        "readiness_is_ml": False,
        "performance_acceptance_test": False,
        "fit": False,
        "promotion": False,
    }
    output, mirror = safe_folder(output), safe_folder(mirror)
    if (
        output == mirror
        or output.is_relative_to(mirror)
        or mirror.is_relative_to(output)
    ):
        raise ValueError("Distinct result mirrors required")
    if (
        registration["context"] != "fixture"
        and output.drive.lower() == mirror.drive.lower()
    ):
        raise ValueError("Live reports require two volumes")
    ref = mirrored_write(
        output, mirror, "batch-report-" + digest(report) + ".json", report
    )
    return ref, report
