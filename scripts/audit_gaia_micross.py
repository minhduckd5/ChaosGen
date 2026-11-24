"""Bounded offline MicroSS checkpoint; never replaces the locked Companion input."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import re
import statistics
import subprocess
import zipfile
from datetime import datetime
from itertools import pairwise
from pathlib import Path

# --- START MODIFICATION ---
# Archive metadata bounds stdout; 7-Zip verifies CRC and reads multipart volumes locally.
LIMIT = 8 * 1024 * 1024
SEVEN_ZIP = Path("C:/Program Files/7-Zip/7z.exe")


def sha(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def metric_rows(raw: bytes) -> dict:
    if len(raw) > LIMIT:
        raise ValueError("Metric member budget exceeded")
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    if reader.fieldnames != ["timestamp", "value"]:
        raise ValueError("MicroSS timestamp/value schema required")
    stamps, values, rows = [], {}, 0
    out_of_order, duplicates, conflicts = 0, 0, 0
    for item in reader:
        stamp, value = float(item["timestamp"]), float(item["value"])
        if not math.isfinite(value) or not math.isfinite(stamp) or not 1e12 <= stamp < 1e13:
            raise ValueError("Invalid real epoch milliseconds or nonfinite metric")
        stamp /= 1000
        if stamps and stamp < stamps[-1]:
            out_of_order += 1
        if stamp in values:
            duplicates += 1
            if values[stamp] != value:
                conflicts += 1
        values[stamp] = value
        stamps.append(stamp)
        rows += 1
    ordered_unique = sorted(values)
    return {"rows": rows, "start_epoch_seconds": min(stamps) if stamps else None,
            "end_epoch_seconds": max(stamps) if stamps else None,
            "out_of_order_transitions": out_of_order, "duplicate_timestamp_rows": duplicates,
            "conflicting_duplicate_rows": conflicts, "unique_timestamps": len(values),
            "transform_applied": False,
            "median_cadence_seconds": statistics.median(
                b-a for a, b in pairwise(ordered_unique)) if len(values) > 1 else None}


def category(name: str) -> tuple[str, str]:
    base = Path(name).name
    entity = base.split("_", 1)[0]
    family = next((token for token in ("memory", "network", "diskio", "cpu")
                   if f"_{token}_" in base), "other")
    return entity, family


def select_members(items: list[zipfile.ZipInfo], limit: int = 12) -> list[zipfile.ZipInfo]:
    eligible = [i for i in items if i.filename.endswith(".csv") and i.file_size <= LIMIT
                and not i.flag_bits & 1]
    ranked = sorted(eligible, key=lambda i: (
        category(i.filename)[0] == "system", hashlib.sha256(i.filename.encode()).hexdigest()))
    result, seen = [], set()
    for item in ranked:
        group = category(item.filename)
        if group not in seen:
            result.append(item)
            seen.add(group)
        if len(result) == limit:
            break
    return result


def read_member(path: Path, item: zipfile.ZipInfo) -> bytes:
    if item.file_size > LIMIT or item.compress_size > LIMIT or item.flag_bits & 1:
        raise ValueError("Archive member budget/encryption unsupported")
    result = subprocess.run([str(SEVEN_ZIP), "x", "-so", str(path.resolve()), item.filename],
                            capture_output=True, timeout=90, check=True,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if len(result.stdout) != item.file_size:
        raise ValueError("Archive output length mismatch")
    return result.stdout


def run_events(raw: bytes) -> dict:
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    if not {"datetime", "service", "message"}.issubset(reader.fieldnames or []):
        raise ValueError("Run record schema missing")
    events = []
    row_count, unparsed = 0, 0
    pattern = re.compile(r"\[([^\]]+_anomalies)\].*?start at ([\d-]+ [\d:.]+).*?lasts (\d+) seconds", re.DOTALL)
    for row in reader:
        row_count += 1
        match = pattern.search(row["message"])
        if match:
            family, start, duration = match.groups()
            datetime.fromisoformat(start)  # Preserve source civil time: timezone not established.
            events.append({"service": row["service"], "source_fault_label": family,
                           "start_civil_time": start, "duration_seconds": int(duration),
                           "timezone": None, "entity_v2_fault_family": None})
        elif "_anomalies]" in row["message"]:
            unparsed += 1
    return {"rows": row_count, "parsed_injections": events,
            "unparsed_anomaly_rows": unparsed, "timezone_verified": False}


def audit(root: Path) -> dict:
    metric = root / "metric/metric_split.zip"
    volumes = sorted(metric.parent.glob("metric_split.z[0-9][0-9]")) + [metric]
    expected = [f"metric_split.z{i:02}" for i in range(1, len(volumes))]
    if [p.name for p in volumes[:-1]] != expected:
        raise ValueError("Missing or noncontiguous archive volumes")
    sources = [{"path": str(p.resolve()), "bytes": p.stat().st_size, "sha256": sha(p)}
               for p in volumes + [root / "run/run.zip"]]
    with zipfile.ZipFile(metric) as archive:
        items = archive.infolist()
        if len({i.filename for i in items}) != len(items):
            raise ValueError("Duplicate archive names")
        selected = select_members(items)
    evidence = []
    for item in selected:
        raw = read_member(metric, item)
        row = {"member": item.filename, "member_sha256": hashlib.sha256(raw).hexdigest(),
               "volume": item.volume, "entity_hint": category(item.filename)[0],
               "indicator_category_hint": category(item.filename)[1],
               "entity_unit_mapping_verified": False}
        try:
            parsed = metric_rows(raw)
            needs_review = parsed["out_of_order_transitions"] or parsed["duplicate_timestamp_rows"]
            row.update(parsed, status="numeric_clock_review_required" if needs_review
                       else "timestamped_numeric_metric_readable")
        except ValueError as exc:
            row.update(status="quarantined", reason=str(exc))
        evidence.append(row)
    runs = []
    with zipfile.ZipFile(root / "run/run.zip") as archive:
        for item in archive.infolist():
            if item.filename.endswith(".csv"):
                raw = read_member(root / "run/run.zip", item)
                runs.append({"member": item.filename, "sha256": hashlib.sha256(raw).hexdigest(),
                             **run_events(raw)})
    if any(sha(Path(s["path"])) != s["sha256"] for s in sources):
        raise ValueError("Source changed during inspection")
    return {"schema": "gaia-micross-checkpoint/1", "sources": sources,
            "archive_members": len(items), "metric_evidence": evidence, "run_evidence": runs,
            "locked_companion_input_replaced": False, "full_source_audit": False,
            "fit_eligible": False, "evaluation_eligible": False, "holdout_eligible": False,
            "reason_codes": ["unit_and_entity_mapping_unverified", "fault_taxonomy_join_unverified",
                             "run_timezone_unverified", "healthy_windows_unverified",
                             "manual_review_pending"], "training_started": False}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.source)
    raw = json.dumps(result, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    digest = hashlib.sha256(raw).hexdigest()
    args.output.mkdir(parents=True, exist_ok=True)
    path = args.output / f"gaia-micross-{digest}.json"
    path.write_bytes(raw)
    print(json.dumps({"path": str(path.resolve()), "sha256": digest,
                      "metric_members": len(result["metric_evidence"]),
                      "parsed_injections": sum(len(r["parsed_injections"]) for r in result["run_evidence"])}))


if __name__ == "__main__":
    main()
# --- END MODIFICATION ---
