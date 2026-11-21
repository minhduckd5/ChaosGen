"""Train matched CPU candidates from reviewed, pinned numeric inputs."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from chaosgen.ml import lab_local_bundle as lab


def pinned(path, digest, maximum):
    with path.open("rb") as stream:
        content = stream.read(maximum + 1)
    if len(content) > maximum or hashlib.sha256(content).hexdigest() != digest:
        raise ValueError(f"Input size or hash differs: {path.name}")
    return content


def features(points, ticks):
    values = pd.Series([points.get(t, np.nan) for t in ticks],
                       index=pd.to_datetime(ticks, unit="s", utc=True), dtype=float)
    rolling = values.rolling(6)
    return pd.DataFrame(dict(zip(lab.CPU_COLUMNS, (
        rolling.mean(), rolling.std(ddof=0), values.diff(), rolling.quantile(.95),
    )))).dropna()


def boutique_rates(capture, bindings, low, high):
    ticks = list(range(low - 360, high, 60))
    if set(capture) != set(bindings):
        raise ValueError("Capture inventory differs from reviewed bindings")
    result = {}
    for service, rows in capture.items():
        if ([t for t, _ in rows] != ticks
                or any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for _, v in rows)):
            raise ValueError(f"Incomplete or invalid CPU coverage: {service}")
        result[service] = features(dict(rows), ticks).iloc[1:]
    return result


def public_rows(root, audit):
    frames = []
    for suite, cases in sorted(audit["results"].items()):
        if suite not in ("re2", "re3"):
            raise ValueError("Only documented RE2/RE3 TrainTicket CPU data is supported")
        for case in cases:
            name = case["case"]
            if Path(name).name != name or not name.startswith(suite + "tt_"):
                raise ValueError("Unexpected public acquisition")
            directory = root / name
            if not directory.resolve().is_relative_to(root.resolve()):
                raise ValueError("Public acquisition path escaped the dataset")
            raw = pinned(directory / "metrics.json", case["metrics_sha256"], 64 * 2**20)
            onset = float(pinned(directory / "inject_time.txt", case["onset_sha256"], 128))
            if onset != case["onset"]:
                raise ValueError("Public acquisition onset differs")
            case_rows = 0
            for key, rows in sorted(json.loads(raw).items()):
                if not key.endswith("_cpu"):
                    continue
                points = {int(t): v / 100 for t, v in rows if t < onset and t % 60 == 0
                          and type(v) in (int, float) and math.isfinite(v) and v >= 0}
                if points:
                    frame = features(points, list(range(min(points), max(points) + 60, 60)))
                    case_rows += len(frame)
                    if not frame.empty:
                        frames.append(frame.to_numpy())
            if case_rows != case["rows"]:
                raise ValueError("Public CPU support differs from qualification")
    return np.concatenate(frames)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--review", type=Path, required=True)
    parser.add_argument("--review-sha256", required=True)
    parser.add_argument("--public-root", type=Path, required=True)
    parser.add_argument("--public-audit", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    def deny_network(event, _values):
        if event.startswith("socket."):
            raise PermissionError("Saved-data training does not access the network")

    sys.addaudithook(deny_network)
    review = json.loads(pinned(args.review, args.review_sha256, 2**20))
    if review["schema"] != "boutique-cpu-training-review/1" or review["healthy_windows_reviewed"] is not True:
        parser.error("Reviewed Boutique windows required")
    audit = json.loads(pinned(args.public_audit, review["public_audit_sha256"], 2**20))
    fit_start, fit_end = review["fit"]
    cal_start, cal_end = review["calibration"]
    if (fit_end - fit_start != 86400 or cal_end - cal_start != 3600
            or cal_start - fit_end < 420 or any(t % 60 for t in (fit_start, fit_end, cal_start, cal_end))):
        parser.error("24-hour fit and separate one-hour calibration required")
    bindings = review["bindings"]
    if len(bindings) != 12:
        parser.error("Expected 12 reviewed Boutique deployments")
    captures = {}
    for split in ("fit", "calibration"):
        captures[split] = json.loads(pinned(args.review.parent / f"{split}.json",
                                           review[f"{split}_sha256"], 2**20))
    fitting = boutique_rates(captures["fit"], bindings, fit_start, fit_end)
    calibration = boutique_rates(captures["calibration"], bindings, cal_start, cal_end)
    public = public_rows(args.public_root, audit)
    audit_rows = len(public)
    local_count = sum(map(len, fitting.values()))
    # Preserve the same local fit rows and cap the added public contribution at parity.
    if len(public) > local_count:
        indices = np.random.default_rng(42).choice(len(public), local_count, replace=False)
        public = public[np.sort(indices)]
    evidence = {"review_sha256": args.review_sha256, "architecture": "microservices",
                "target_application": "Online Boutique", "fit": review["fit"],
                "calibration": review["calibration"], "event_history": review["event_history"],
                "detection_evaluated": False, "runtime_promotion": False}
    args.output.mkdir(parents=True, exist_ok=False)
    for variant, rows in (("local", None), ("public-assisted", public)):
        provenance = {**evidence, "training_variant": variant,
                      "public_fit_rows": 0 if rows is None else len(rows)}
        if rows is not None:
            provenance.update(public_dataset="RCAEval RE2/RE3 TrainTicket",
                              public_audit_sha256=review["public_audit_sha256"],
                              public_sampling_seed=42, public_population_rows=audit_rows)
        bundle = lab.train(fitting, calibration, bindings, provenance,
                           service_inventory=sorted(bindings), cpu_only=True, public_cpu=rows)
        directory = args.output / f"microservices-cpu-v1-{variant}"
        pin = lab.export(bundle, directory)
        restored = lab.load(directory, manifest_sha256=pin)
        for service, frame in calibration.items():
            kwargs = dict(service=service, binding=bindings[service], domain=bundle["domain"])
            pd.testing.assert_frame_equal(lab.score(bundle, frame, **kwargs),
                                          lab.score(restored, frame, **kwargs), check_exact=True)
        print(variant, pin, "public fit rows", provenance["public_fit_rows"], flush=True)


if __name__ == "__main__":
    main()
