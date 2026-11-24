"""Offline interval-only alternatives; does not partition raw data or create features."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path

from chaosgen.evaluation.corpus_contract import (
    CorpusBoundaryPolicy,
    Window,
    chronological_split,
)


# --- START MODIFICATION ---
# Reuse stage-one chronological segment cuts to isolate the effect of dependency support.
def alternatives(extraction: dict, horizon: int) -> dict:
    segments = extraction["segments"]
    if horizon % 60 or horizon < 0:
        raise ValueError("Support must use complete 60-second bins")
    windows = []
    segment_by_start = {}
    for segment in segments:
        count = round((segment["end"] - segment["start"]) / 60)
        for slot in range(horizon // 60, count):
            start = segment["start"] + slot * 60
            windows.append(Window(start, start + 60))
            segment_by_start[start] = segment["id"]
    proposals = []
    for prior in extraction["split_options"]:
        cut1 = prior["groups"]["train"]["segments"]
        cut2 = cut1 + prior["groups"]["validation"]["segments"]
        bounds = [(segments[i-1]["end"] + segments[i]["start"]) / 2 for i in (cut1, cut2)]
        result = chronological_split(windows, train_end=bounds[0], validation_end=bounds[1],
                                     episodes=[], boundary_policy=CorpusBoundaryPolicy(
                                         f"proposal-only/{horizon}s", horizon, 0))
        groups = {}
        for name in ("train", "validation", "test", "quarantined"):
            rows = result[name]
            groups[name] = {"candidate_slots": len(rows), "candidate_hours": len(rows) / 60,
                            "positive_support_segments": len({segment_by_start[w["start"]] for w in rows})}
        proposals.append({"requested_ratios": prior["requested_ratios"],
                          "segment_cuts": [cut1, cut2], "boundary_timestamps": bounds,
                          "groups": groups,
                          "post_purge_candidate_slots": sum(groups[k]["candidate_slots"]
                                                            for k in ("train", "validation", "test")),
                          "final_quality_qualified_slots": None})
    return {"horizon_seconds": horizon, "pre_split_candidate_hours": len(windows) / 60,
            "pre_split_candidate_slots": len(windows),
            "positive_support_segments": len(set(segment_by_start.values())),
            "split_alternatives": proposals}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--extraction", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    raw = args.extraction.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != args.extraction.stem.rsplit("-", 1)[-1]:
        raise ValueError("Extraction pin mismatch")
    extraction = json.loads(raw)
    result = {"schema": "clean-horizon-alternatives/1", "input_sha256": digest,
              "horizons": [alternatives(extraction, h) for h in (660, 420, 360)],
              "method": "Original whole-segment cuts; boundary at mid-gap; existing chronological_split purge semantics",
              "classification_changed": False, "prefix_reused": False, "split_applied": False,
              "features_created": False, "training_started": False,
              "unknowns": ["Actual masks and full feature coverage remain uncomputed",
                           "420s requires approved raw HTTP pull and qualified offline 60s deltas",
                           "No unresolved 300s upstream feature may be retained in a 420s global contract"]}
    # Reject non-finite provenance before committing an immutable review artifact.
    assert all(math.isfinite(h["pre_split_candidate_hours"]) for h in result["horizons"])
    payload = json.dumps(result, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    sha = hashlib.sha256(payload).hexdigest()
    args.output.mkdir(parents=True, exist_ok=True)
    path = args.output / f"horizon-split-review-{sha}.json"
    path.write_bytes(payload)
    print(json.dumps({"path": str(path.resolve()), "sha256": sha,
                      "horizons": [{k: h[k] for k in ("horizon_seconds", "pre_split_candidate_hours",
                                                     "pre_split_candidate_slots", "positive_support_segments")}
                                   for h in result["horizons"]]}))


if __name__ == "__main__":
    main()
# --- END MODIFICATION ---
