"""Offline native HTTP support assessment; no rolling feature values or partitions."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections import Counter, defaultdict
from itertools import pairwise
from pathlib import Path

from scripts.extract_clean_live import save, sha


# --- START MODIFICATION ---
# Diagnose each retained raw counter identity before aggregation; all failures remain missing.
def identity(labels: dict, *, bucket: bool = False) -> tuple:
    return tuple(sorted((k, v) for k, v in labels.items() if k != "__name__" and not (bucket and k == "le")))


def quantile95(buckets: dict[float, float], count: float) -> float | None:
    if count <= 0 or math.inf not in buckets or not math.isclose(buckets[math.inf], count, abs_tol=1e-7, rel_tol=1e-9):
        return None
    ordered = sorted(buckets.items())
    if len(ordered) < 2 or any(b < a for (_, a), (_, b) in pairwise(ordered)):
        return None
    rank, lower_bound, lower_count = .95 * count, 0.0, 0.0
    for bound, cumulative in ordered:
        if cumulative >= rank:
            if math.isinf(bound):
                return None  # A censored tail is not a supported finite p95 estimate.
            if cumulative <= lower_count:
                return None
            return lower_bound + (bound-lower_bound) * (rank-lower_count) / (cumulative-lower_count)
        lower_bound, lower_count = bound, cumulative
    return None


def delta(previous: tuple | None, current: tuple | None, segment_start: float,
          segment_end: float) -> tuple[float | None, str, float | None]:
    if previous is None or current is None:
        return None, "missing_adjacent_sample", None
    old, old_time = previous
    new, new_time = current
    if not all(math.isfinite(v) for v in (old, new, old_time, new_time)) or min(old, new) < 0:
        return None, "nonfinite_or_negative", None
    if old_time < segment_start or new_time >= segment_end or new_time <= old_time:
        return None, "source_sample_outside_segment_or_nonincreasing", None
    if new < old:
        return None, "counter_reset", new_time-old_time
    return new-old, "accepted", new_time-old_time


def assess(bundle_path: Path, extraction_path: Path, output: Path, *, raw_sink: list | None = None) -> dict:
    if sha(bundle_path) != bundle_path.stem.rsplit("-", 1)[-1] or sha(extraction_path) != extraction_path.stem.rsplit("-", 1)[-1]:
        raise ValueError("Pinned bundle/extraction hash mismatch")
    bundle, extraction = json.loads(bundle_path.read_bytes()), json.loads(extraction_path.read_bytes())
    rules = json.loads(Path(bundle["rules_path"]).read_bytes())
    if sha(Path(bundle["rules_path"])) != bundle["rules_sha256"]:
        raise ValueError("Rule hash mismatch")
    source = rules["source"]
    for path, digest in zip((bundle["before_proof"], bundle["after_proof"]), bundle["proof_hashes"]):
        if sha(Path(path)) != digest:
            raise ValueError("Source proof mismatch")
    http_ref = extraction["inputs"]["http"]
    if sha(Path(http_ref["path"])) != http_ref["sha256"]:
        raise ValueError("Pinned HTTP completeness evidence hash mismatch")
    old = json.loads(Path(http_ref["path"]).read_bytes())
    if old["policy_file_sha256"] != bundle["policy_sha256"]:
        raise ValueError("HTTP policy source mismatch")
    complete = {round(r["timestamp"]*1000): r["value"] == 1 for r in old["resolved"]["complete"]}
    groups = defaultdict(lambda: defaultdict(dict))
    duplicates = 0
    for ref in bundle["responses"]:
        path = Path(ref["path"])
        if sha(path) != ref["sha256"]:
            raise ValueError("Response hash mismatch")
        item = json.loads(path.read_bytes())
        if hashlib.sha256(json.dumps(item["response"], sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest() != item["response_sha256"]:
            raise ValueError("Canonical response mismatch")
        for row in item["response"]["data"]["result"]:
            labels = row["metric"]
            if any(labels.get(k) != v for k, v in source["labels"].items()):
                raise ValueError("Native HTTP response label mismatch")
            key = identity(labels)
            points = groups[(ref["segment_id"], ref["query_id"])][key]
            for stamp, value in row["values"]:
                slot, number = round(stamp*1000), float(value)
                if slot in points:
                    duplicates += 1
                    if points[slot] != number:
                        raise ValueError("Conflicting duplicated chunk point")
                points[slot] = number
    intervals, missing, status_series, elapsed_values, lags = [], Counter(), set(), [], []
    all_valid, all_candidates = 0, 0
    for segment in extraction["segments"]:
        sid = segment["id"]
        counts, count_times = groups[(sid, "count")], groups[(sid, "count_sample_timestamp")]
        buckets, bucket_times = groups[(sid, "buckets")], groups[(sid, "bucket_sample_timestamp")]
        bucket_by_counter = defaultdict(dict)
        for key in buckets:
            labels = dict(key)
            bound = float(labels.pop("le"))
            bucket_by_counter[tuple(sorted(labels.items()))][bound] = key
        valid = {}
        support_start = {}
        slot_count = round(segment["duration_seconds"] / 60)
        for index in range(slot_count):
            t = round((segment["start"] + index * 60)*1000)
            previous = t-60000
            reasons, total, errors, combined, earliest = set(), 0.0, 0.0, defaultdict(float), math.inf
            # MODIFIED: Expose validated native observations to the separately authorized stateless builder.
            counter_intervals = set()
            if not complete.get(t):
                reasons.add("pinned_pipeline_completeness_missing")
            if not counts:
                reasons.add("raw_count_series_missing")
            for key, points in counts.items():
                labels = dict(key)
                status_series.add(labels.get(source["http_status_label"], ""))
                times = count_times.get(key, {})
                old_pair = (points[previous], times[previous]) if previous in points and previous in times else None
                new_pair = (points[t], times[t]) if t in points and t in times else None
                if (new_pair is not None and new_pair[1] > t/1000) or (old_pair is not None and old_pair[1] > previous/1000):
                    reasons.add("source_sample_after_evaluation_time")
                    continue
                value, reason, elapsed = delta(old_pair, new_pair, segment["start"], segment["end"])
                if value is None:
                    reasons.add(reason)
                    continue
                if elapsed is not None:
                    elapsed_values.append(elapsed)
                    lags.append(t/1000-times[t])
                earliest = min(earliest, times[previous])
                counter_intervals.add((times[previous], times[t]))
                total += value
                if labels.get(source["http_status_label"], "").startswith("5"):
                    errors += value
                counter_buckets = bucket_by_counter.get(key, {})
                deltas = {}
                for bound, bucket_key in counter_buckets.items():
                    raw, bt = buckets[bucket_key], bucket_times.get(bucket_key, {})
                    before = (raw[previous], bt[previous]) if previous in raw and previous in bt else None
                    now = (raw[t], bt[t]) if t in raw and t in bt else None
                    diff, b_reason, _ = delta(before, now, segment["start"], segment["end"])
                    if diff is None:
                        reasons.add(b_reason)
                    elif (bt[previous], bt[t]) != (times[previous], times[t]):
                        reasons.add("bucket_count_source_time_mismatch")
                    else:
                        deltas[bound] = diff
                        combined[bound] += diff
                if math.inf not in deltas or not math.isclose(deltas[math.inf], value, abs_tol=1e-7, rel_tol=1e-9):
                    reasons.add("bucket_inf_count_mismatch")
                ordered = sorted(deltas.items())
                if any(b < a for (_, a), (_, b) in pairwise(ordered)):
                    reasons.add("nonmonotonic_bucket_delta")
            if total <= 0:
                reasons.add("no_positive_requests")
            if errors > total:
                reasons.add("error_count_exceeds_total")
            if quantile95(combined, total) is None:
                reasons.add("unsupported_histogram_quantile")
            if len(counter_intervals) != 1:
                reasons.add("counter_source_intervals_disagree")
            valid[t] = not reasons
            if raw_sink is not None:
                interval = next(iter(counter_intervals)) if len(counter_intervals) == 1 else None
                raw_sink.append({"segment_id": sid, "timestamp": t/1000,
                                 "source_support_start": earliest if math.isfinite(earliest) else None,
                                 "request_rate": total/(interval[1]-interval[0]) if not reasons else None,
                                 "errors": errors/total if not reasons else None,
                                 "latency": quantile95(combined, total) if not reasons else None,
                                 "missing_reasons": sorted(reasons)})
            support_start[t] = earliest
            missing.update(reasons)
        candidate = qualified = 0
        for index in range(7, slot_count):
            t = round((segment["start"] + index*60)*1000)
            candidate += 1
            history = [t-j*60000 for j in range(6)]
            # Support check only: no rolling statistical values are computed.
            if all(valid.get(k, False) for k in history) and all(
                support_start[k] >= max(segment["start"], t/1000-420) for k in history):
                qualified += 1
        all_candidates += candidate
        all_valid += qualified
        intervals.append({"id": sid, "candidate_slots_420s": candidate,
                          "http_support_qualified_slots": qualified,
                          "not_qualified_slots": candidate-qualified})
    result = {"schema": "raw-http-support-assessment/1", "bundle_sha256": sha(bundle_path),
              "extraction_sha256": sha(extraction_path), "policy_sha256": bundle["policy_sha256"],
              "candidate_slots_420s": all_candidates, "candidate_hours_420s": all_candidates/60,
              "http_support_qualified_slots": all_valid, "http_support_qualified_hours": all_valid/60,
              "segments": intervals, "raw_slot_reason_counts": dict(missing),
              "agreeing_chunk_duplicates": duplicates, "status_series": sorted(status_series),
              "actual_source_interval_seconds": {"min": min(elapsed_values), "max": max(elapsed_values)},
              "grid_source_lag_seconds": {"min": min(lags), "max": max(lags)},
              "scope": "Native frontend HTTP six-bin source support, not full Entity v2 feature qualification",
              "final_all_feature_qualified_hours": None, "cadence_amendment_applied": False,
              "horizon420_condition": "Qualified native HTTP support exists and no retained300s upstream; failed windows remain masked. Full retained-feature contract not yet applied.",
              "labels_changed": False, "split_applied": False, "features_created": False,
              "training_started": False, "script_sha256": sha(Path(__file__))}
    path = save(output, "http-support-assessment", result)
    return {"path": str(path.resolve()), "sha256": sha(path),
            "http_support_qualified_hours": all_valid/60, "http_support_qualified_slots": all_valid,
            "reasons": dict(missing)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--extraction", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(assess(args.bundle, args.extraction, args.output)))


if __name__ == "__main__":
    main()
# --- END MODIFICATION ---
