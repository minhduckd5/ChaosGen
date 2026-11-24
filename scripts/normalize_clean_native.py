"""Offline per-runtime counter deltas and observed-stream log rates; no rolling features."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.extract_clean_live import save, sha
from scripts.pull_clean_native import canonical, counter_delta, resolve_log_error


# --- START MODIFICATION ---
# Preserve series identities and missing support instead of flattening container counters.
def normalize(bundle_path: Path, review_path: Path, output: Path) -> dict:
    for path in (bundle_path, review_path):
        if sha(path) != path.stem.rsplit("-", 1)[-1]:
            raise ValueError("Content-addressed input mismatch")
    bundle, review = (json.loads(path.read_bytes()) for path in (bundle_path, review_path))
    if review["supplement_sha256"] != sha(bundle_path):
        raise ValueError("Ownership review does not match supplement")
    rules_path = Path(bundle["rules_path"])
    if sha(rules_path) != bundle["rules_sha256"]:
        raise ValueError("Frozen normalization rules mismatch")
    rows_by_segment = defaultdict(dict)
    labels_by_key = {}
    observations = defaultdict(dict)
    log_points = defaultdict(dict)
    duplicate_conflicts = set()
    for ref in bundle["responses"]:
        path = Path(ref["path"])
        if sha(path) != ref["sha256"]:
            raise ValueError("Response hash mismatch")
        item = json.loads(path.read_bytes())
        if hashlib.sha256(canonical(item["response"])).hexdigest() != item["response_sha256"]:
            raise ValueError("Response payload mismatch")
        kind, segment = ref["request"]["query_id"], ref["request"]["segment_id"]
        for series in item["response"]["data"]["result"]:
            labels = series["metric"]
            if kind.startswith("log_"):
                key = (segment, kind, labels["app"])
                for stamp, raw in series["values"]:
                    value, stamp = float(raw), round(float(stamp), 3)
                    value = value if math.isfinite(value) else None
                    if stamp in log_points[key] and log_points[key][stamp] != value:
                        raise ValueError("Conflicting cached log observation")
                    log_points[key][stamp] = value
                continue
            if kind not in ("container_raw", "network_raw"):
                continue
            metric = labels["__name__"]
            if metric == "container_cpu_usage_seconds_total" and labels.get("cpu") != "total":
                continue
            pod = labels.get("pod")
            if pod not in review["ownership"]:
                continue
            if review["ownership"][pod]["matched_owner_slots"] != 3694:
                continue
            identity = {k: labels.get(k) for k in
                        ("__name__", "namespace", "pod", "node", "container", "id", "interface", "device", "cpu")}
            key = (segment, json.dumps(identity, sort_keys=True))
            labels_by_key[key] = identity
            for stamp, raw in series["values"]:
                value, stamp = float(raw), round(float(stamp), 3)
                value = value if math.isfinite(value) else None
                if stamp in observations[key] and observations[key][stamp] != value:
                    duplicate_conflicts.add((key, stamp))
                observations[key][stamp] = value
    reasons, delta_rows = Counter(), 0
    for key, points in observations.items():
        labels = labels_by_key[key]
        previous_stamp, previous_value = None, None
        metric = labels["__name__"]
        counter = metric != "container_memory_working_set_bytes"
        for stamp, raw in sorted(points.items()):
            current = None if (key, stamp) in duplicate_conflicts else raw
            value = (counter_delta(previous_value, current, stamp - previous_stamp)
                     if counter and previous_stamp is not None else None if counter else current)
            reason = "present"
            if value is None:
                reason = "counter_initial_gap_reset_or_ambiguous" if counter else "invalid_gauge"
            if counter and previous_value is not None and current is not None and current < previous_value:
                reasons["counter_reset"] += 1
            if value is not None and abs(value) > 3.402823466e38:
                value, reason = None, "float32_overflow"
            reasons[reason] += 1
            entity = review["ownership"][labels["pod"]]["deployment"]
            rows_by_segment[key[0]][(key[1], stamp)] = {
                "segment_id": key[0], "timestamp": stamp, "entity": entity,
                "namespace": labels["namespace"], "metric": metric,
                "runtime_identity": key[1], "value": value, "missing": value is None,
                "reason": reason, "unit": "bytes" if not counter else "cores" if "cpu" in metric else "bytes_per_second"}
            delta_rows += 1
            previous_stamp, previous_value = stamp, current
    log_zeros = 0
    for key, volume_points in log_points.items():
        segment, kind, entity = key
        if kind != "log_volume":
            continue
        error_points = log_points.get((segment, "log_error_rate", entity), {})
        for stamp, volume in volume_points.items():
            error = error_points.get(stamp)
            resolved = resolve_log_error(error, volume, True)
            log_zeros += error is None and resolved == 0
            for signal, value in (("log_volume", volume), ("log_error_rate", resolved)):
                rows_by_segment[segment][(signal + "/" + entity, stamp)] = {
                    "segment_id": segment, "timestamp": stamp, "entity": entity,
                    "namespace": "default", "metric": signal,
                    "runtime_identity": entity, "value": value,
                    "missing": value is None, "reason": "observed_stream_only" if value is not None else "log_support_missing",
                    "unit": "lines_per_second"}
    output.mkdir(parents=True, exist_ok=True)
    files, coverage = [], Counter()
    schema = pa.schema([("segment_id", pa.string()), ("timestamp", pa.float64()),
                        ("entity", pa.string()), ("namespace", pa.string()), ("metric", pa.string()),
                        ("runtime_identity", pa.string()), ("value", pa.float32()),
                        ("missing", pa.bool_()), ("reason", pa.string()), ("unit", pa.string())])
    for segment, rows in sorted(rows_by_segment.items()):
        records = [row for _, row in sorted(rows.items())]
        path = output / (segment + "-native-rates.parquet")
        pq.write_table(pa.Table.from_pylist(records, schema=schema), path, compression="zstd")
        files.append({"path": str(path.resolve()), "sha256": sha(path), "rows": len(records)})
        for row in records:
            coverage[(row["entity"], row["metric"], "total")] += 1
            coverage[(row["entity"], row["metric"], "present")] += not row["missing"]
    report = {"schema": "clean-native-normalization/1", "supplement_sha256": sha(bundle_path),
              "rules_sha256": bundle["rules_sha256"], "script_sha256": sha(Path(__file__)),
              "files": files, "runtime_rows": delta_rows, "reasons": dict(reasons),
              "duplicate_conflict_points": len(duplicate_conflicts), "log_absence_zero_rows": log_zeros,
              "coverage": [{"entity": entity, "metric": metric, "stored_rows": coverage[(entity, metric, "total")],
                            "present_rows": coverage[(entity, metric, "present")]}
                           for entity, metric in sorted({(k[0], k[1]) for k in coverage})],
              "window_labels_changed": False, "rolling_features_created": False,
              "training_started": False, "certified_for_fit": False,
              "scope": "per-runtime deltas/gauges and observed-stream log rates; not pooled Entity v2 features",
              "limits": "ownership support reviewed for pinned 3694 slots; first counter/log upstream support and future rolling eligibility remain missing where unsupported"}
    result = save(output, "normalization", report)
    return {"report": str(result.resolve()), "sha256": sha(result), "runtime_rows": delta_rows,
            "counter_resets": reasons["counter_reset"], "log_zero_rows": log_zeros}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--ownership-review", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(normalize(args.bundle, args.ownership_review, args.output)))
# --- END MODIFICATION ---
