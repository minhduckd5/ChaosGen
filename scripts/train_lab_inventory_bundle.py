"""Train an inventory-scoped candidate from a reviewed saved numeric capture."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--review", type=Path, required=True)
    parser.add_argument("--review-sha256", required=True)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--calibration-capture", type=Path)
    parser.add_argument("--exclusions", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    def deny_network(event, _values):
        if event.startswith("socket."):
            raise PermissionError("Saved-data training does not access the network")

    sys.addaudithook(deny_network)
    from chaosgen.ml import frozen_capture as capture
    from chaosgen.ml import lab_local_bundle as lab
    from scripts.review_lab_calm_export import exclusion_intervals

    review_bytes = args.review.read_bytes()
    if hashlib.sha256(review_bytes).hexdigest() != args.review_sha256:
        parser.error("Review hash differs")
    review = json.loads(review_bytes)
    if (review["schema"] != "lab-inventory-training-review/1"
            or review["healthy_windows_reviewed"] is not True):
        parser.error("Reviewed healthy windows required")
    exclusions = args.exclusions.read_bytes()
    if hashlib.sha256(exclusions).hexdigest() != review["exclusions_sha256"]:
        parser.error("Fault exclusion ledger differs from the reviewed hash")
    excluded = exclusion_intervals(exclusions)
    def read_capture(path, expected_sha):
        with path.open("rb") as stream:
            payload = stream.read(capture.MAX_BYTES + 1)
        if len(payload) > capture.MAX_BYTES or hashlib.sha256(payload).hexdigest() != expected_sha:
            parser.error("Capture exceeds size limit or differs from review hash")
        data = json.loads(payload)
        if data["schema"] != capture.SCHEMA or data["bindings"] != review["bindings"]:
            parser.error("Capture inventory differs from the review")
        return data

    capture_sha = review["capture_sha256"]
    data = read_capture(args.capture, capture_sha)
    calibration_sha = review.get("calibration_capture_sha256", capture_sha)
    cal_data = read_capture(args.calibration_capture, calibration_sha) if args.calibration_capture else data
    if (not args.calibration_capture and calibration_sha != capture_sha
            or cal_data["source_provenance"] != data["source_provenance"]):
        parser.error("Calibration capture differs from the review or fitting source")
    if args.output.exists():
        parser.error("Output exists; immutable bundle cannot be replaced")

    fit_start, fit_end = review["fit"]
    cal_start, cal_end = review["calibration"]
    if (any(type(t) is not int or t % 60 for t in (fit_start, fit_end, cal_start, cal_end))
            or not data["analysis_start"] <= fit_start < fit_end <= cal_start - 420 < cal_start < cal_end
            or not cal_data["analysis_start"] <= cal_start < cal_end <= cal_data["analysis_end"]
            or fit_end > data["analysis_end"]
            or fit_end - fit_start < 1800 or cal_end - cal_start < 3600):
        parser.error("Need separate 30-minute fit and 60-minute calibration splits with seven-minute purge")

    matrices = capture.capture_matrices(data)
    fitting, calibration = {}, {}
    for low, high in ((fit_start, fit_end), (cal_start, cal_end)):
        if any(low - 360 - 150 <= stop and high >= begin for begin, stop in excluded):
            parser.error("Training split or its sample support overlaps a fault exclusion")
    for source, inputs, low, high, target in (
        (data, matrices, fit_start, fit_end, fitting),
        (cal_data, matrices if cal_data is data else capture.capture_matrices(cal_data),
         cal_start, cal_end, calibration),
    ):
        for service, binding in source["bindings"].items():
            raw = capture.physical_channels(inputs, binding, source["support_start"], source["analysis_end"])
            support = raw.loc[pd.to_datetime(low - 360, unit="s", utc=True):
                              pd.to_datetime(high - 60, unit="s", utc=True)]
            if len(support) != (high - low) // 60 + 6 or not np.isfinite(support.to_numpy()).all():
                parser.error(f"Incomplete numeric feature support for {service}")
            target[service] = lab.features(support).iloc[6:].loc[:, list(lab.COLUMNS)]

    evidence = {
        "capture_sha256": capture_sha, "review_sha256": args.review_sha256,
        "calibration_capture_sha256": calibration_sha,
        "exclusions_sha256": review["exclusions_sha256"],
        "window_qualification": review.get("window_qualification", "reviewed"),
        "event_history": review.get("event_history", "unspecified"),
        "source_provenance": data["source_provenance"],
        "fit": review["fit"], "calibration": review["calibration"],
        "detection_evaluated": False, "runtime_promotion": False,
    }
    bundle = lab.train(fitting, calibration, data["bindings"], evidence,
                       service_inventory=sorted(review["bindings"]))
    pin = lab.export(bundle, args.output)
    restored = lab.load(args.output, manifest_sha256=pin)
    for service, frame in calibration.items():
        binding = data["bindings"][service]
        pd.testing.assert_frame_equal(lab.score(bundle, frame, service=service, binding=binding),
                                      lab.score(restored, frame, service=service, binding=binding),
                                      check_exact=True)
    print(json.dumps({"manifest_sha256": pin, "support": restored["support"]}))


if __name__ == "__main__":
    main()
