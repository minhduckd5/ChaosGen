"""Offline, fail-closed train/validation golden replay for the lab-domain candidate."""

from __future__ import annotations

# MODIFIED: Replay has no network, fit, test/holdout or serving activation capability.
import os

for variable in (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
):
    os.environ[variable] = "1"
import argparse
import hashlib
import importlib.metadata
import json
import platform
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

from chaosgen.ml.lab_domain_transform import (
    capacities as capacities,  # noqa: PLC0414 - retained public replay helper
)
from chaosgen.ml.lab_domain_transform import frozen_projection

PINNED_MANIFEST = "527b58b50c1d6e603f061c19434b8b7c4e443c87a0ee42a91cddf6d682882c4c"
PINNED_MAPPING = "18c0c50d387c39d92be1bc7ef805a8b3da5a701b1e00d19ec20f321a11a56d13"


def digest(path):
    result = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


class ReplayBoundary:
    """Python audit boundary; not a claim of OS-level process sandboxing."""

    def __init__(self, output):
        self.output = output.resolve()
        self.reads, self.denied = [], []

    def hook(self, event, args):
        if event in (
            "socket.connect",
            "socket.getaddrinfo",
            "subprocess.Popen",
            "os.system",
        ):
            self.denied.append(event)
            raise PermissionError("Replay prohibits network and subprocesses")
        if (
            event != "open"
            or not args
            or not isinstance(args[0], (str, bytes, os.PathLike))
        ):
            return
        path = Path(os.fsdecode(args[0])).resolve()
        name = str(path).replace("\\", "/").lower()
        if "/scratch/" in name and (
            path.name.lower().startswith("test-")
            or "prospective-holdout" in name
            or "entity-v2-baseline-attestation" in name
            or "lab-domain-test-b" in name
        ):
            self.denied.append(name)
            raise PermissionError(
                "Test, prospective holdout and ongoing journal are closed"
            )
        mode, flags = args[1], args[2]
        writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
            isinstance(flags, int)
            and bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT))
        )
        if writing and not path.is_relative_to(self.output):
            self.denied.append(name)
            raise PermissionError("Replay can write only its isolated output")
        if not writing and "/scratch/" in name:
            self.reads.append(name)


class EvidenceReader:
    def __init__(self):
        self.verified = {}

    def load(self, ref):
        path = Path(ref["path"])
        actual = digest(path)
        if actual != ref["sha256"]:
            raise ValueError("Pinned evidence changed: " + str(path))
        self.verified[str(path.resolve())] = actual
        return json.loads(path.read_bytes())

    def verify(self, ref):
        path = Path(ref["path"])
        if digest(path) != ref["sha256"]:
            raise ValueError("Pinned evidence changed: " + str(path))
        self.verified[str(path.resolve())] = ref["sha256"]

    def named(self, folder, pattern, expected=None):
        paths = list((ROOT / folder).glob(pattern))
        if len(paths) != 1:
            raise ValueError("Unambiguous pinned reference required: " + pattern)
        path = paths[0]
        return self.load(
            {"path": str(path), "sha256": expected or path.stem.rsplit("-", 1)[-1]}
        )

    def responses(self, refs):
        results = []
        for ref in refs:
            item = self.load(ref)
            if item["response"].get("status") != "success":
                raise ValueError("Unsuccessful cached query")
            if "response_sha256" in item:
                canonical = json.dumps(
                    item["response"],
                    sort_keys=True,
                    separators=(",", ":"),
                    allow_nan=False,
                ).encode()
                if hashlib.sha256(canonical).hexdigest() != item["response_sha256"]:
                    raise ValueError("Response payload hash mismatch")
            results.append((ref, item))
        return results


def run(output):
    # MODIFIED: pure synthetic contract imports must not require replay-only
    # packages or activate the historical model/data execution path.
    import joblib
    import pandas as pd
    import psutil
    import pyarrow as pa
    from sklearn.cluster import KMeans
    from sklearn.ensemble import IsolationForest
    from threadpoolctl import threadpool_limits

    output.mkdir(parents=True, exist_ok=True)
    boundary = ReplayBoundary(output)
    sys.addaudithook(boundary.hook)
    pa.set_cpu_count(1)
    pa.set_io_thread_count(1)
    completion = output / "completed.json"
    if completion.exists():
        seal = json.loads(completion.read_bytes())
        if digest(output / "report.json") != seal["report_sha256"]:
            raise ValueError("Completed replay report changed")
        report = json.loads((output / "report.json").read_bytes())
        for name, expected_hash in {
            **report["source_files"],
            **report["code_files"],
        }.items():
            if digest(name) != expected_hash:
                raise ValueError("Completed replay lineage changed")
        for ref in report["verified_outputs"]:
            if digest(output / ref["name"]) != ref["sha256"]:
                raise ValueError("Completed replay output changed")
        if (
            digest(output / "validation-scores.parquet")
            != report["validation_scores_sha256"]
        ):
            raise ValueError("Completed replay scores changed")
        print(json.dumps({"status": "pass", "cached": True, "new_score_calls": 0}))
        return
    if any(output.iterdir()):
        raise ValueError(
            "Replay output must be empty; immutable outputs are never overwritten"
        )

    def no_fit(*args, **kwargs):
        raise PermissionError("Replay never fits estimators")

    IsolationForest.fit = no_fit
    KMeans.fit = no_fit
    reader = EvidenceReader()
    started = time.monotonic()
    fitted = reader.named(
        "scratch/lab-domain-fit-A-20261008",
        "fitted-manifest-" + PINNED_MANIFEST + ".json",
    )
    actual_versions = {
        "python": platform.python_version(),
        **{
            k: importlib.metadata.version(k)
            for k in fitted["versions"]
            if k != "python"
        },
    }
    if actual_versions != fitted["versions"]:
        raise ValueError("Pinned numerical environment mismatch")
    from chaosgen.ml.lab_domain_raw import assemble_features

    def emit(name, frame, expected):
        path = output / name
        frame.to_parquet(path, index=False)
        actual = digest(path)
        if actual != expected:
            raise ValueError("Golden byte mismatch: " + name)
        return {"name": name, "sha256": actual}

    frames, checked, segment_count, spec = assemble_features(reader, fitted, ROOT, emit)
    max_rss = psutil.Process().memory_info().rss
    scaler = reader.load(fitted["scalers"])["entries"]
    thresholds = reader.load(fitted["thresholds"])
    predictions = []
    with threadpool_limits(limits=1):
        for group_name, group in spec["groups"].items():
            x, meta = frozen_projection(frames["validation"], group, scaler)
            ref = fitted["models"][group_name]
            if digest(Path(ref["path"])) != ref["sha256"]:
                raise ValueError("Frozen model changed")
            reader.verified[ref["path"]] = ref["sha256"]
            model = joblib.load(ref["path"])
            if (
                model["columns"] != group["ml_columns"]
                or model["scaler_sha256"] != fitted["scalers"]["sha256"]
            ):
                raise ValueError("Model projection/scaler binding mismatch")
            meta["group"] = group_name
            meta["score"] = -model["IsolationForest"].score_samples(x)
            meta["positive"] = meta.score > thresholds["groups"][group_name]["value"]
            meta["context_cluster"] = (
                model["KMeans"].predict(x) if model["KMeans"] is not None else -1
            )
            predictions.append(meta)
    scores = pd.concat(predictions, ignore_index=True)
    saved = ROOT / "scratch/lab-domain-fit-A-20261008/validation-scores.parquet"
    calibration_report = reader.load(fitted["validation_report"])
    score_ref = calibration_report["validation_scores"]
    if digest(saved) != score_ref["sha256"]:
        raise ValueError("Saved validation scores changed")
    pd.testing.assert_frame_equal(scores, pd.read_parquet(saved), check_exact=True)
    score_path = output / saved.name
    scores.to_parquet(score_path, index=False)
    if digest(score_path) != score_ref["sha256"]:
        raise ValueError("Validation score serialization mismatch")
    for ref in (fitted["scalers"], fitted["thresholds"], *fitted["models"].values()):
        if digest(ref["path"]) != ref["sha256"]:
            raise ValueError("Frozen artifact changed after replay")
    report = {
        "schema": "shared-v2-golden-replay/1",
        "status": "pass",
        "versions": actual_versions,
        "platform": platform.platform(),
        "verified_outputs": checked,
        "validation_scores_sha256": digest(score_path),
        "validation_rows": len(scores),
        "segments": segment_count,
        "source_files": reader.verified,
        "source_scope": "train/validation segment responses; shared aggregate readiness/completeness filtered to allowed slots",
        "test_partition_opened": False,
        "holdout_opened": False,
        "fit_calls": 0,
        "runtime_changed": False,
        "network_used": False,
        "serving_activated": False,
        "peak_observed_rss_gib": max_rss / 2**30,
        "code_files": {
            str(p.resolve()): digest(p)
            for p in (
                Path(__file__),
                ROOT / "chaosgen/ml/lab_domain_raw.py",
                ROOT / "chaosgen/ml/lab_domain_transform.py",
                ROOT / "chaosgen/ml/entity_corpus_features.py",
            )
        },
        "elapsed_seconds": time.monotonic() - started,
        "python_audit_denied": boundary.denied,
        "input_access_paths": sorted(set(boundary.reads)),
        "scope": "offline golden validation only; batch scorer not authorized",
    }
    (output / "report.json").write_text(
        json.dumps(report, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )
    completion.write_text(
        json.dumps({"report_sha256": digest(output / "report.json")}, sort_keys=True)
        + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                k: report[k]
                for k in (
                    "status",
                    "segments",
                    "validation_rows",
                    "peak_observed_rss_gib",
                    "elapsed_seconds",
                )
            }
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    run(arguments.output.resolve())
