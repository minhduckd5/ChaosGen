"""Shared source assembly for the immutable historical train/validation replay."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

import pandas as pd
import psutil

from chaosgen.ml import lab_domain_transform as transform
from chaosgen.ml.lab_domain_transform import capacities, readiness

PINNED_MAPPING = "18c0c50d387c39d92be1bc7ef805a8b3da5a701b1e00d19ec20f321a11a56d13"


def assemble_features(reader, fitted, root: Path, emit):
    """Read admitted source responses; emit bytes and derive features, never fit."""
    reader.load(
        {
            "path": str(
                root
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
                root / "scratch/cadvisor-clock-full-20261008/clock-report.json"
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
                root / "scratch/live-clock-features-v2-20261008/comparison-report.json"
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
            name = f"{split}-{sid}-{entity}-raw.parquet"
            ref = reference_raw[name]
            reader.verify(ref)
            emitted = emit(name, base.reset_index(drop=True), ref["sha256"])
            checked.append(emitted)
            frames[split].append(
                transform.segment_features(base, support, segment["start"])
            )
        if psutil.Process().memory_info().rss > 32 * 2**30:
            raise MemoryError("Replay exceeds 32 GiB budget")
    for split in ("train", "validation"):
        name = split + "-features.parquet"
        frames[split] = pd.concat(frames[split], ignore_index=True)
        ref = next(
            r for r in reference["feature_files"] if Path(r["path"]).name == name
        )
        reader.verify(ref)
        checked.append(emit(name, frames[split], ref["sha256"]))
    return frames, checked, len(segments), spec
