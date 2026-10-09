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
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
import joblib
import pandas as pd
import psutil
import pyarrow as pa
from sklearn.cluster import KMeans
from sklearn.ensemble import IsolationForest
from threadpoolctl import threadpool_limits

from chaosgen.ml import lab_domain_transform as transform
from chaosgen.ml.lab_domain_transform import capacities, frozen_projection, readiness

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
    reader.load(
        {
            "path": str(
                ROOT
                / "scratch/live-clock-features-v2-20261008/rules-before-v2-features.json"
            ),
            "sha256": PINNED_MAPPING,
        }
    )
    spec = reader.load(fitted["prefit_spec"])
    v1 = reader.named(
        "scratch/live-features-20261008", "feature-partitions-719cee*.json"
    )
    mapping = reader.named(
        "scratch/live-features-20261008", "mapping-" + v1["mapping_sha256"] + ".json"
    )
    partition = reader.named(
        "scratch/live-features-20261008",
        "raw-partition-plan-" + v1["raw_partition_plan_sha256"] + ".json",
    )
    extraction = reader.named(
        "scratch/live-clean-stage1-20261007", "extraction-1d5219*.json"
    )
    segments = {
        s["id"]: s
        for s in extraction["segments"]
        if partition["segment_assignment"][s["id"]] in ("train", "validation")
    }
    slots = {
        round((s["start"] + i * 60) * 1000)
        for s in segments.values()
        for i in range(round(s["duration_seconds"] / 60))
    }
    native = reader.named(
        "scratch/live-clean-native-20261007", "native-supplement-40351*.json"
    )
    review = reader.named(
        "scratch/live-clean-native-20261007", "native-review-20ec*.json"
    )
    ownership = review["ownership"]
    if review["supplement_sha256"] != mapping["inputs"]["native"]["sha256"]:
        raise ValueError("Ownership lineage mismatch")
    if native["source_manifest_sha256"] != extraction["inputs"]["manifest"]["sha256"]:
        raise ValueError("Source manifest lineage mismatch")
    reader.load(extraction["inputs"]["manifest"])
    reader.load(extraction["inputs"]["policy"])
    reader.load({"path": native["rules_path"], "sha256": native["rules_sha256"]})
    for name, expected_hash in zip(
        ("source_before_proof", "source_after_proof"), native["source_proof_hashes"]
    ):
        reader.load({"path": native[name], "sha256": expected_hash})
    native_responses = reader.responses(
        [r for r in native["responses"] if r["request"]["segment_id"] in segments]
    )
    normalized = transform.normalize_responses(native_responses, ownership)
    cap = capacities(native_responses, ownership)
    # Shared aggregate source evidence is hash-bound. Only registered train/validation
    # slots enter the adapter; no test partition or prospective capture is opened.
    ready = readiness(reader.load(extraction["inputs"]["supplement"]), ownership, slots)
    http_bundle = reader.named(
        "scratch/live-clean-http-raw-20261008", "http-raw-supplement-423*.json"
    )
    for name, expected_hash in zip(
        ("before_proof", "after_proof"), http_bundle["proof_hashes"]
    ):
        reader.load({"path": http_bundle[name], "sha256": expected_hash})
    source = reader.load(
        {"path": http_bundle["rules_path"], "sha256": http_bundle["rules_sha256"]}
    )["source"]
    completeness = reader.load(extraction["inputs"]["http"])
    complete = {
        round(r["timestamp"] * 1000): r["value"] == 1
        for r in completeness["resolved"]["complete"]
        if round(r["timestamp"] * 1000) in slots
    }
    http = transform.http_observations(
        reader.responses(
            [r for r in http_bundle["responses"] if r["segment_id"] in segments]
        ),
        list(segments.values()),
        source,
        complete,
    )
    clock = reader.load(
        {
            "path": str(
                ROOT / "scratch/cadvisor-clock-full-20261008/clock-report.json"
            ),
            "sha256": "343459cb1811939dbfb902f2b4b737f7fdfc1a64470d6320a00145c202c1fbff",
        }
    )
    resource, expected = transform.resource_observations(
        reader.responses([r for r in clock["responses"] if r["segment"] in segments]),
        segments,
        ownership,
    )
    reference = reader.load(
        {
            "path": str(
                ROOT / "scratch/live-clock-features-v2-20261008/comparison-report.json"
            ),
            "sha256": "93fbd7b4781bc5ecdc745ddca7a4935e525bdd8c9d521223f5aaf94b7d0d2d8b",
        }
    )
    reference_raw = {
        Path(r["path"]).name: r
        for r in reference["raw_files"]
        if Path(r["path"]).name.startswith(("train-", "validation-"))
    }
    frames, checked = defaultdict(list), []
    max_rss = psutil.Process().memory_info().rss
    for sid, segment in segments.items():
        split = partition["segment_assignment"][sid]
        allowed = {round(w["start"] * 1000) for w in partition["partition"][split]}
        pooled = transform.pooled_segment(
            normalized[sid],
            segment,
            mapping["retained_entities"],
            cap,
            ready,
            ownership,
            http,
        )
        for entity, raw in pooled.items():
            # Preserve the exact metadata ordering of the pinned raw builder.
            meta_order = (
                "entity_key",
                "namespace",
                "kind",
                "entity_uid",
                "cluster_fingerprint",
                "source_fingerprint",
            )
            identity_meta = {
                key: mapping["identity_metadata"][entity][key] for key in meta_order
            }
            base = raw.assign(
                timestamp=raw.index,
                entity=entity,
                segment_id=sid,
                split=split,
                candidate=[round(t * 1000) in allowed for t in raw.index],
                **identity_meta,
            )
            base, support = transform.correct_resource_frame(
                base, sid, entity, resource, expected, cap
            )
            path = output / f"{split}-{sid}-{entity}-raw.parquet"
            base.reset_index(drop=True).to_parquet(path, index=False)
            ref = reference_raw[path.name]
            if (
                digest(Path(ref["path"])) != ref["sha256"]
                or digest(path) != ref["sha256"]
            ):
                raise ValueError("Raw golden byte mismatch: " + path.name)
            checked.append({"name": path.name, "sha256": digest(path)})
            frames[split].append(
                transform.segment_features(base, support, segment["start"])
            )
        max_rss = max(max_rss, psutil.Process().memory_info().rss)
        if max_rss > 32 * 2**30:
            raise MemoryError("Replay exceeds 32 GiB budget")
    for split in ("train", "validation"):
        path = output / (split + "-features.parquet")
        frames[split] = pd.concat(frames[split], ignore_index=True)
        frames[split].to_parquet(path, index=False)
        ref = next(
            r for r in reference["feature_files"] if Path(r["path"]).name == path.name
        )
        if digest(Path(ref["path"])) != ref["sha256"] or digest(path) != ref["sha256"]:
            raise ValueError("Feature golden byte mismatch: " + split)
        checked.append({"name": path.name, "sha256": digest(path)})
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
        "segments": len(segments),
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
