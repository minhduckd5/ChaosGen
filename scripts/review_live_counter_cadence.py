"""Offline counter-pattern diagnostics; never infer scrape timestamps or alter labels."""
from __future__ import annotations

import argparse
import math
from collections import Counter, defaultdict
from datetime import datetime, timezone
from itertools import pairwise
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq

from scripts.extract_clean_live import save, sealed, sha

# --- START MODIFICATION ---
# Fixed diagnostic definitions precede reading observations; these are not quality gates.
METRICS = {
    "container_cpu_usage_seconds_total": "cpu",
    "container_fs_reads_bytes_total": "disk_read",
    "container_fs_writes_bytes_total": "disk_write",
    "container_network_receive_bytes_total": "network_rx",
    "container_network_transmit_bytes_total": "network_tx",
}


def patterns(stamps: list[float], values: list[float]) -> dict:
    if len(stamps) != len(values) or any(b <= a for a, b in pairwise(stamps)):
        raise ValueError("Unique chronological observations required")
    stats = Counter()
    positive = []
    for i, value in enumerate(values):
        if not math.isfinite(value) or value < 0:
            stats["missing_or_invalid"] += 1
            continue
        stats["finite_bins"] += 1
        stats["zero_bins"] += value == 0
        if value > 0:
            positive.append(value)
        if i == 0 or not math.isfinite(values[i-1]) or values[i-1] < 0:
            continue
        if not math.isclose(stamps[i]-stamps[i-1], 60, rel_tol=0, abs_tol=.001):
            stats["nonadjacent_pairs_excluded"] += 1
            continue
        stats["finite_adjacent_pairs"] += 1
        if values[i-1] != 0 or value <= 0:
            continue
        stats["zero_then_positive_pairs"] += 1
        # Local positive reference excludes the candidate pair; never bridge any missing bin/gap.
        left, right = i-1, i
        for _ in range(5):
            if left == 0 or not math.isclose(stamps[left]-stamps[left-1], 60, abs_tol=.001, rel_tol=0):
                break
            if not math.isfinite(values[left-1]) or values[left-1] < 0:
                break
            left -= 1
        for _ in range(5):
            if right == len(values)-1 or not math.isclose(stamps[right+1]-stamps[right], 60, abs_tol=.001, rel_tol=0):
                break
            if not math.isfinite(values[right+1]) or values[right+1] < 0:
                break
            right += 1
        reference = [values[j] for j in range(left, right+1) if j not in (i-1, i) and values[j] > 0]
        if len(reference) < 4:
            stats["local_reference_insufficient"] += 1
            continue
        stats["zero_positive_pairs_with_reference"] += 1
        ratio = value/float(np.median(reference))
        if 1.8 <= ratio <= 2.2:
            stats["approximately_double_after_zero"] += 1
    return {**{name: stats[name] for name in (
        "finite_bins", "missing_or_invalid", "zero_bins", "finite_adjacent_pairs",
        "nonadjacent_pairs_excluded", "zero_then_positive_pairs",
        "local_reference_insufficient", "zero_positive_pairs_with_reference",
        "approximately_double_after_zero")},
        "median_positive_rate": float(np.median(positive)) if positive else None}


def review(normalization_path: Path, output: Path) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    normalization = sealed(normalization_path)
    rules = {
        "schema": "resource-cadence-diagnostic-rules/1", "script_sha256": sha(Path(__file__)),
        "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
        "normalization_path": str(normalization_path.resolve()), "normalization_sha256": sha(normalization_path),
        "counter_types": METRICS, "excluded_entity": "loadgenerator",
        "memory": "gauge, not a counter delta; excluded from zero/double counter diagnostic",
        "adjacency": "same CLEAN segment and full runtime identity; finite nonnegative bins60s apart within1ms",
        "zero": "exactly0 in pinned normalized rate; no threshold based on measured distribution",
        "double_motif": "zero then positive; positive/reference median between1.8and2.2inclusive; reference up to5adjacent bins each side excluding pair, at least4positive bins; do not bridge gaps/missing",
        "meaning": "Descriptive motif only: legitimate idle/bursts, quantization and workload changes can produce it. Cannot establish jitter or its absence without true scrape timestamps.",
        "changes_quality_policy": False, "training_started": False,
    }
    frozen = save(output, "counter-diagnostic-rules", rules)
    groups = defaultdict(Counter)
    runtime_groups, observed_rows = 0, 0
    for ref in normalization["files"]:
        path = Path(ref["path"])
        if sha(path) != ref["sha256"]:
            raise ValueError("Normalized parquet integrity mismatch")
        frame = pq.read_table(path).to_pandas()
        frame = frame[(frame.entity != "loadgenerator") & frame.metric.isin(METRICS)]
        observed_rows += len(frame)
        for (segment, entity, metric, _runtime), part in frame.groupby(
                ["segment_id", "entity", "metric", "runtime_identity"], sort=True):
            part = part.sort_values("timestamp")
            counted = patterns(part.timestamp.tolist(), part.value.astype(float).tolist())
            groups[(entity, METRICS[metric])].update({k: v for k, v in counted.items() if k != "median_positive_rate"})
            runtime_groups += 1
    rows = []
    for (entity, kind), counts in sorted(groups.items()):
        rows.append({"entity": entity, "kind": kind, **dict(counts),
                     "zero_fraction": counts["zero_bins"]/counts["finite_bins"] if counts["finite_bins"] else None,
                     "motif_fraction_of_adjacent_pairs": counts["approximately_double_after_zero"]/counts["finite_adjacent_pairs"] if counts["finite_adjacent_pairs"] else None})
    totals = sum(groups.values(), Counter())
    result = {"schema": "resource-cadence-diagnostic/1", "rules_path": str(frozen.resolve()),
              "rules_sha256": sha(frozen), "normalization_sha256": sha(normalization_path),
              "rows_read": observed_rows, "runtime_segment_groups": runtime_groups,
              "by_entity_counter_type": rows, "totals": dict(totals),
              "scrape_jitter_causally_established": False,
              "true_source_timestamps_available": False, "labels_changed": False,
              "features_changed": False, "training_started": False,
              "interpretation": rules["meaning"]}
    path = save(output, "counter-cadence-review", result)
    return {"path": str(path.resolve()), "sha256": sha(path), "totals": dict(totals)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--normalization", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("scratch/live-dataset-review-20261008"))
    args = parser.parse_args()
    print(review(args.normalization, args.output))
# --- END MODIFICATION ---
