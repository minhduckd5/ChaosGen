"""Bounded GAIA Companion reader; unlabeled KPI semantics never self-certify."""

from __future__ import annotations

import csv
import hashlib
import io
import math
import statistics
import zipfile
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path


# --- START MODIFICATION ---
# Epoch milliseconds and anomaly labels are documented; entity/unit/fault family are not.
@dataclass(frozen=True)
class GaiaRow:
    timestamp_seconds: float
    value: float
    anomaly_label: int


def parse_rows(raw: bytes, maximum_rows: int = 2000) -> list[GaiaRow]:
    if maximum_rows <= 0 or len(raw) > 4 * 1024 * 1024:
        raise ValueError("GAIA CSV budget exceeded")
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    if reader.fieldnames != ["timestamp", "value", "label"]:
        raise ValueError("GAIA Companion timestamp/value/label schema required")
    result = []
    for number, item in enumerate(reader):
        if number >= maximum_rows:
            break
        timestamp, value, label = (float(item[name]) for name in ("timestamp", "value", "label"))
        if not all(math.isfinite(v) for v in (timestamp, value, label)) or label not in (0, 1):
            raise ValueError("Invalid GAIA telemetry or anomaly label")
        if not 1e12 <= timestamp < 1e13:
            raise ValueError("Documented millisecond epoch required; no synthetic timestamp")
        seconds = timestamp / 1000
        if result and seconds <= result[-1].timestamp_seconds:
            raise ValueError("GAIA timestamps must increase strictly")
        result.append(GaiaRow(seconds, value, int(label)))
    return result


def audit_companion(path: Path, maximum_members: int = 12) -> dict:
    if path.stat().st_size > 32 * 1024 * 1024 or maximum_members <= 0:
        raise ValueError("GAIA archive budget exceeded")
    evidence = []
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise ValueError("Duplicate archive members")
        candidates = [item for item in archive.infolist() if item.filename.endswith(".csv")]
        # Sample categories first, then deterministic member hashes, never alphabetical first files.
        ranked = sorted(candidates, key=lambda i: hashlib.sha256(i.filename.encode()).hexdigest())
        selected, categories = [], set()
        for item in ranked:
            category = item.filename.split("/")[-2]
            if category not in categories:
                selected.append(item)
                categories.add(category)
        selected = (selected + [i for i in ranked if i not in selected])[:maximum_members]
        for item in selected:
            if item.file_size > 4 * 1024 * 1024:
                evidence.append({"member": item.filename, "status": "budget_exceeded"})
                continue
            raw = archive.read(item)
            rows = parse_rows(raw)
            deltas = [b.timestamp_seconds - a.timestamp_seconds for a, b in pairwise(rows)]
            evidence.append({"member": item.filename, "member_sha256": hashlib.sha256(raw).hexdigest(),
                             "status": "numeric_timestamped_anomaly_labels_readable",
                             "inspected_rows": len(rows), "member_bytes": len(raw),
                             "row_budget": 2000, "full_source_audit": False,
                             "median_cadence_seconds": statistics.median(deltas) if deltas else None,
                             "observed_anomaly_rows": sum(r.anomaly_label for r in rows),
                             "entity": None, "unit": None, "signal_family": None,
                             "fault_family": None})
    return {"schema": "gaia-adapter-checkpoint/1", "adapter": "gaia_companion_slice/1",
            "input": str(path.resolve()), "input_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "numeric_csv_members": len(candidates), "files": evidence,
            "fit_eligible": False, "evaluation_eligible": False, "holdout_eligible": False,
            "reason_codes": ["entity_and_unit_semantics_unverified", "application_families_unverified",
                             "anomaly_labels_are_not_timestamped_fault_family_mapping",
                             "manual_review_and_full_transform_missing"],
            "training_started": False}
# --- END MODIFICATION ---
