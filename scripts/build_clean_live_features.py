"""Approved offline raw partitions and stateless Entity v2 live features; never fit."""
from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import psutil
import pyarrow as pa
import pyarrow.parquet as pq

from chaosgen.ml.entity_corpus_features import FEATURE_COLUMNS, SIGNALS, VALUE_COLUMNS
from scripts.assess_clean_http_raw import assess
from scripts.extract_clean_live import save, sealed, sha
from scripts.review_clean_horizons import alternatives

# --- START MODIFICATION ---
# Keep source-grid phase and split/segment isolation explicit; no resampling or learned state.
UNITS = dict(zip(SIGNALS, ("cores", "bytes", "bytes_per_second", "bytes_per_second",
                          "seconds", "ratio", "requests_per_second", "ratio", "ratio",
                          "lines_per_second", "lines_per_second")))
RESOURCE = {
    "cpu": ("container_cpu_usage_seconds_total",),
    "memory": ("container_memory_working_set_bytes",),
    "disk": ("container_fs_reads_bytes_total", "container_fs_writes_bytes_total"),
    "network": ("container_network_receive_bytes_total", "container_network_transmit_bytes_total"),
}


def strict_sum(values: list[float]) -> float:
    """A missing runtime member cannot disappear into a partial deployment sum."""
    return float(sum(values)) if values and all(math.isfinite(v) for v in values) else math.nan


def rolling_features(raw: pd.DataFrame) -> pd.DataFrame:
    if not raw.index.is_unique or not raw.index.is_monotonic_increasing:
        raise ValueError("Unique chronological raw bins required")
    if len(raw) > 1 and not np.allclose(np.diff(raw.index), 60, rtol=0, atol=.001):
        raise ValueError("Rolling history cannot bridge a gap")
    columns = {}
    for signal in SIGNALS:
        values = raw[signal].astype(float)
        roll = values.rolling(6, min_periods=3)
        columns.update({f"{signal}__mean": roll.mean(), f"{signal}__std": roll.std(ddof=0),
                        f"{signal}__roc": values.diff().where(roll.count() >= 3),
                        f"{signal}__p95": roll.quantile(.95)})
    frame = pd.DataFrame(columns).reindex(columns=VALUE_COLUMNS)
    mask = frame.isna().astype(float)
    mask.columns = [f"{c}__missing" for c in mask]
    return pd.concat([frame, mask], axis=1).reindex(columns=FEATURE_COLUMNS)


def verified_response(ref: dict) -> dict:
    path = Path(ref["path"])
    if sha(path) != ref["sha256"]:
        raise ValueError("Native response hash mismatch")
    item = json.loads(path.read_bytes())
    import hashlib
    canonical = json.dumps(item["response"], sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    if hashlib.sha256(canonical).hexdigest() != item["response_sha256"]:
        raise ValueError("Canonical native response hash mismatch")
    return item["response"]["data"]["result"]


def capacity_points(bundle: dict, ownership: dict) -> dict:
    points = defaultdict(dict)
    for ref in bundle["responses"]:
        if ref["request"]["query_id"] != "capacity_raw":
            continue
        sid = ref["request"]["segment_id"]
        for row in verified_response(ref):
            labels = row["metric"]
            if labels.get("__name__") != "kube_pod_container_resource_limits":
                continue
            pod = labels.get("pod")
            if pod not in ownership or labels.get("namespace") != "default":
                continue
            binding = ownership[pod]["binding"]
            if labels.get("uid") != binding["pod_uid"]:
                raise ValueError("Capacity UID mismatch")
            resource = labels["resource"]
            if labels.get("unit") != {"cpu": "core", "memory": "byte"}.get(resource):
                raise ValueError("Capacity unit mismatch")
            identity = (pod, labels["container"], resource)
            for stamp, value in row["values"]:
                key = (sid, round(stamp*1000), ownership[pod]["deployment"])
                numeric = float(value)
                if identity in points[key] and points[key][identity] != numeric:
                    raise ValueError("Conflicting capacity duplicate")
                points[key][identity] = numeric
    return points


def ready_points(supplement: dict, ownership: dict) -> dict:
    points = defaultdict(dict)
    for row in supplement["metrics"]:
        if row["query_id"] != "baseline_workload_ready":
            continue
        labels = row["labels"]
        pod = labels.get("pod")
        if pod not in ownership:
            continue
        if labels.get("uid") != ownership[pod]["binding"]["pod_uid"]:
            raise ValueError("Historical readiness UID mismatch")
        for sample in row["samples"]:
            key = (round(sample["timestamp"]*1000), ownership[pod]["deployment"])
            value = float(sample["value"])
            if value not in (0, 1):
                raise ValueError("Readiness is not a binary gauge")
            if pod in points[key] and points[key][pod] != value:
                raise ValueError("Readiness duplicate conflict")
            points[key][pod] = value
    return points


def pooled_segment(frame: pd.DataFrame, segment: dict, entities: list[str], capacities: dict,
                   readiness: dict, ownership: dict, http: dict) -> dict[str, pd.DataFrame]:
    times = [round((segment["start"]+i*60)*1000)/1000 for i in range(round(segment["duration_seconds"]/60))]
    result = {}
    for entity in entities:
        member = frame[frame.entity == entity]
        raw = pd.DataFrame(np.nan, index=times, columns=SIGNALS)
        expected_pods = {p for p, o in ownership.items() if o["deployment"] == entity}
        usage_containers = set()
        for identity in member[member.metric == RESOURCE["cpu"][0]].runtime_identity.unique():
            labels = json.loads(identity)
            if labels.get("container") in (None, "", "POD"):
                raise ValueError("Unnamed container in named-container CPU mapping")
            usage_containers.add((labels["pod"], labels["container"]))
        for signal, metrics in RESOURCE.items():
            grouped = member[member.metric.isin(metrics)]
            expected = set(zip(grouped.metric, grouped.runtime_identity))
            for stamp, slot in grouped.groupby("timestamp"):
                actual = set(zip(slot.metric, slot.runtime_identity))
                if actual == expected and set(slot.metric) == set(metrics) and not slot.duplicated(["metric", "runtime_identity"]).any():
                    raw.loc[stamp, signal] = strict_sum(slot.value.tolist())
        for signal in ("log_volume", "log_error_rate"):
            # MODIFIED: Loki aligns evaluation bins to whole minutes; join only an observed
            # completed bin ending <= the source grid, never future values or interpolation.
            observations = {}
            for stamp, slot in member[member.metric == signal].groupby("timestamp"):
                if len(slot) != 1:
                    raise ValueError("Ambiguous entity log aggregation")
                observations[stamp] = float(slot.value.iloc[0])
            log_stamps = np.array(sorted(observations))
            for stamp in times:
                before = np.searchsorted(log_stamps, stamp, side="right")-1
                if before >= 0:
                    source_time = log_stamps[before]
                    if stamp-source_time < 60 and source_time-60 >= segment["start"]:
                        raw.loc[stamp, signal] = observations[source_time]
        for stamp in times:
            key = (segment["id"], round(stamp*1000), entity)
            limits = capacities.get(key, {})
            cpu_keys = {(p, c, "cpu") for p, c in usage_containers}
            mem_keys = {(p, c, "memory") for p, c in usage_containers}
            if cpu_keys and cpu_keys.issubset(limits) and mem_keys.issubset(limits):
                cpu_limit = strict_sum([limits[k] for k in cpu_keys])
                mem_limit = strict_sum([limits[k] for k in mem_keys])
                cpu, mem = raw.loc[stamp, ["cpu", "memory"]]
                if cpu_limit > 0 and mem_limit > 0 and math.isfinite(cpu) and math.isfinite(mem):
                    raw.loc[stamp, "saturation"] = max(cpu/cpu_limit, mem/mem_limit)
            ready = readiness.get((round(stamp*1000), entity), {})
            if set(ready) == expected_pods and ready:
                raw.loc[stamp, "availability"] = sum(ready.values())/len(ready)
            if entity == "frontend":
                observation = http.get((segment["id"], round(stamp*1000)))
                if observation:
                    for signal in ("latency", "errors", "request_rate"):
                        raw.loc[stamp, signal] = observation[signal]
        result[entity] = raw
    return result


def write_table(path: Path, frame: pd.DataFrame) -> dict:
    table = pa.Table.from_pandas(frame, preserve_index=False)
    pq.write_table(table, path, compression="zstd")
    return {"path": str(path.resolve()), "sha256": sha(path), "rows": len(frame)}


def build(root: Path, output: Path) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    approval_path = output / "cadence-approval.json"
    approval = json.loads(approval_path.read_bytes())
    if sha(Path(approval["amendment_path"])) != approval["amendment_sha256"]:
        raise ValueError("Approved amendment hash mismatch")
    if any(approval[k] for k in ("training_authorized", "promotion_authorized", "imputer_fit", "scaler_fit", "estimator_fit")):
        raise ValueError("Unexpected authorization scope")
    paths = {
        "extraction": next((root / "live-clean-stage1-20261007").glob("extraction-*.json")),
        "http": next((root / "live-clean-http-raw-20261008").glob("http-raw-supplement-*.json")),
        "native": next((root / "live-clean-native-20261007").glob("native-supplement-*.json")),
        "ownership": next((root / "live-clean-native-20261007").glob("native-review-*.json")),
        "normalization": next((root / "live-clean-native-20261007/normalized").glob("normalization-*.json")),
        "health": next((root / "baseline-check-20261007").glob("baseline-supplement-*.json")),
    }
    data = {k: sealed(p) for k, p in paths.items()}
    # MODIFIED: Replay of unchanged input/code validates and returns the same completed artifacts.
    complete_path = output / "completed.json"
    if complete_path.exists():
        pointer = json.loads(complete_path.read_bytes())
        cached = sealed(Path(pointer["path"]))
        if pointer["script_sha256"] == sha(Path(__file__)) and cached["approval_sha256"] == sha(approval_path):
            for ref in (*cached["raw_files"], *cached["feature_files"]):
                if sha(Path(ref["path"])) != ref["sha256"]:
                    raise ValueError("Completed live partition integrity mismatch")
            return {"path": pointer["path"], "sha256": pointer["sha256"], **{k: cached[k] for k in
                    ("post_purge_candidate_hours", "all_retained_features_entities_qualified_hours",
                     "live48h_feature_support_gate", "peak_observed_rss_gib")}}
    extraction, native, review, normalized = (data[k] for k in ("extraction", "native", "ownership", "normalization"))
    if review["supplement_sha256"] != sha(paths["native"]) or normalized["supplement_sha256"] != sha(paths["native"]):
        raise ValueError("Native lineage mismatch")
    if native["extraction_sha256"] != sha(paths["extraction"]) or data["http"]["extraction_sha256"] != sha(paths["extraction"]):
        raise ValueError("Extraction lineage mismatch")
    if sha(Path(native["rules_path"])) != native["rules_sha256"]:
        raise ValueError("Native rules mismatch")
    for key, digest in zip(("source_before_proof", "source_after_proof"), native["source_proof_hashes"]):
        if sha(Path(native[key])) != digest:
            raise ValueError("Native source proof mismatch")
    ownership = review["ownership"]
    entities = sorted({o["deployment"] for o in ownership.values()} - {"loadgenerator"})
    source_ref = extraction["inputs"]["manifest"]
    if sha(Path(source_ref["path"])) != source_ref["sha256"]:
        raise ValueError("Source manifest mismatch")
    source_manifest = sealed(Path(source_ref["path"]))
    identity_meta = {}
    for entity in entities:
        uids = {o["binding"]["deployment_uid"] for o in ownership.values() if o["deployment"] == entity}
        if len(uids) != 1:
            raise ValueError("Ambiguous deployment UID")
        scope = {"cluster": source_manifest["cluster_fingerprint"], "namespace": "default",
                 "kind": "deployment", "name": entity, "uid": next(iter(uids))}
        identity_meta[entity] = {"entity_key": json.dumps(scope, sort_keys=True, separators=(",", ":")),
                                 "namespace": "default", "kind": "deployment", "entity_uid": scope["uid"],
                                 "cluster_fingerprint": scope["cluster"],
                                 "source_fingerprint": source_manifest["source_fingerprint"]}
    contract = {
        "schema": "live-entity-feature-mapping/1", "approval_sha256": sha(approval_path),
        "cadence_seconds": 60, "window_samples": 6, "minimum_samples": 3,
        "dependency_horizon_seconds": 420, "columns": FEATURE_COLUMNS, "units": UNITS,
        "resource_pooling": "sum distinct verified runtime identities; any missing member masks sum",
        "saturation": "max(cpu cores / summed CPU limits, memory bytes / summed memory limits); both required; UID and container matched",
        "availability": "fraction of verified historical owned pods ready; all owned pods required; no synthetic Deployment SLI",
        "http": "unsampled same-source native counter deltas and finite histogram p95, exact source timestamps, complete pipeline",
        "logs": "same-app60s lines/s; (?i)error|fatal|panic|critical; error absence zero only positive observed volume",
        "rolling": "trailing six source-grid bins; ddof0; per-signal minimum3 inherited from existing contract; no filling",
        "structural_missing": {e: ["latency", "errors", "request_rate"] for e in entities if e != "frontend"},
        "excluded_entities": ["loadgenerator"], "retained_entities": entities,
        "identity_metadata": identity_meta,
        "other_missing": {"productcatalogservice": ["log_volume", "log_error_rate"]},
        "masked_inputs": ["sampled trace spanmetrics", "unverified checkout mixed RPC300s", "anonymous system resource rows"],
        "grid_anchor": "original per-segment snapshot grid, round milliseconds only; never epoch-resample",
        "log_clock_join": "latest observed completed Loki60s bin <= grid timestamp, lag<60s, within same CLEAN segment; no interpolation or future reuse; earliest of six bins >= grid-420s",
        "qualification": "strict all four statistics present for every declared retained signal per entity; structural missing reported separately, not healthy zero",
        "certification_scope": "frontend SLI and supplied workload health; other entities are extraction-qualified, not automatically fit-certified",
        "inputs": {k: {"path": str(p.resolve()), "sha256": sha(p)} for k, p in paths.items()},
        "script_sha256": sha(Path(__file__)), "training_started": False,
    }
    mapping_path = save(output, "mapping", contract)
    # MODIFIED: Version data paths by mapping hash so prior sealed manifests remain valid.
    data_output = output / f"dataset-{sha(mapping_path)}"
    data_output.mkdir(parents=True, exist_ok=True)
    choice = alternatives(extraction, 420)["split_alternatives"][0]
    if choice["segment_cuts"] != [40, 60] or choice["requested_ratios"] != [0.6, 0.2, 0.2]:
        raise ValueError("Approved whole-segment60/20/20 choice mismatch")
    allowed = {}
    for split in ("train", "validation", "test"):
        allowed[split] = set()
    # Reuse authoritative boundary/purge windows, not a second warmup subtraction.
    from chaosgen.evaluation.corpus_contract import (
        CorpusBoundaryPolicy,
        Window,
        chronological_split,
    )
    windows = [Window(s["start"]+i*60, s["start"]+(i+1)*60) for s in extraction["segments"]
               for i in range(7, round(s["duration_seconds"]/60))]
    partition = chronological_split(windows, train_end=choice["boundary_timestamps"][0],
                                    validation_end=choice["boundary_timestamps"][1], episodes=[],
                                    boundary_policy=CorpusBoundaryPolicy("approved-live60x6/1", 420, 0))
    for split in allowed:
        allowed[split] = {round(w["start"]*1000) for w in partition[split]}
    segment_assignment = {s["id"]: "train" if i < 40 else "validation" if i < 60 else "test"
                          for i, s in enumerate(extraction["segments"])}
    partition_path = save(output, "raw-partition-plan", {
        "mapping_sha256": sha(mapping_path), "approval_sha256": sha(approval_path),
        "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
        "segment_assignment": segment_assignment, "cuts": [40, 60],
        "boundary_timestamps": choice["boundary_timestamps"], "partition": partition,
        "raw_split_before_features": True, "cross_split_raw_sharing": False})
    http_rows = []
    assess(paths["http"], paths["extraction"], output, raw_sink=http_rows)
    http = {(r["segment_id"], round(r["timestamp"]*1000)): r for r in http_rows}
    capacities = capacity_points(native, ownership)
    readiness = ready_points(data["health"], ownership)
    norm_files = {Path(f["path"]).name.split("-native-rates")[0]: f for f in normalized["files"]}
    raw_files, feature_files, reports = [], [], []
    frames_by_split = defaultdict(list)
    peak_rss = psutil.Process().memory_info().rss
    for segment in extraction["segments"]:
        sid, split = segment["id"], segment_assignment[segment["id"]]
        ref = norm_files[sid]
        if sha(Path(ref["path"])) != ref["sha256"]:
            raise ValueError("Normalized data hash mismatch")
        source = pq.read_table(ref["path"]).to_pandas()
        pooled = pooled_segment(source, segment, entities, capacities, readiness, ownership, http)
        raw_frames = []
        for entity, raw in pooled.items():
            raw_frames.append(raw.assign(timestamp=raw.index, entity=entity, segment_id=sid, split=split,
                                         candidate=[round(t*1000) in allowed[split] for t in raw.index],
                                         **identity_meta[entity]))
        raw_frame = pd.concat(raw_frames, ignore_index=True)
        raw_path = data_output / f"{split}-{sid}-raw.parquet"
        raw_files.append(write_table(raw_path, raw_frame))
        # The raw file and immutable assignment exist before deriving this segment's features.
        for entity, raw in pooled.items():
            features = rolling_features(raw)
            features = features.loc[[round(t*1000) in allowed[split] for t in features.index]].copy()
            retained = [s for s in SIGNALS if s not in contract["structural_missing"].get(entity, [])
                        and s not in contract["other_missing"].get(entity, [])]
            required = [f"{s}__{stat}" for s in retained for stat in ("mean", "std", "roc", "p95")]
            qualified = features[required].notna().all(axis=1)
            features["timestamp"] = features.index
            features["entity"], features["segment_id"], features["split"] = entity, sid, split
            for field, value in identity_meta[entity].items():
                features[field] = value
            features["retained_features_qualified"] = qualified
            features["fit_certified"] = False
            frames_by_split[split].append(features.reset_index(drop=True))
        peak_rss = max(peak_rss, psutil.Process().memory_info().rss)
    report_entity = defaultdict(list)
    wall_slots = defaultdict(set)
    all_entity_slots = defaultdict(lambda: defaultdict(set))
    for split, allowed_slots in allowed.items():
        frame = pd.concat(frames_by_split[split], ignore_index=True)
        feature_files.append(write_table(data_output / f"{split}-features.parquet", frame))
        for entity, part in frame.groupby("entity"):
            good = part[part.retained_features_qualified]
            report_entity[entity].append({"split": split, "rows": len(part), "qualified_rows": len(good),
                                         "qualified_hours": len(good)/60,
                                         "segments": int(good.segment_id.nunique()),
                                         "missing_ratio": {c: float(part[c].isna().mean()) for c in VALUE_COLUMNS}})
            for r in good.itertuples():
                slot = round(r.timestamp*1000)
                all_entity_slots[split][slot].add(entity)
                wall_slots[split].add(slot)
        reports.append({"split": split, "rows": len(frame), "candidate_slots": len(allowed_slots),
                        "candidate_hours": len(allowed_slots)/60,
                        "qualified_all_entities_slots": sum(set(v) == set(entities) for v in all_entity_slots[split].values())})
    full_slots = sum(r["qualified_all_entities_slots"] for r in reports)
    report = {"schema": "live-feature-partitions/1", "mapping_sha256": sha(mapping_path),
              "raw_partition_plan_sha256": sha(partition_path), "approval_sha256": sha(approval_path),
              "created_at_utc": datetime.now(timezone.utc).isoformat(), "raw_files": raw_files,
              "feature_files": feature_files, "splits": reports, "entities": dict(report_entity),
              "post_purge_candidate_slots": sum(len(v) for v in allowed.values()),
              "post_purge_candidate_hours": sum(len(v) for v in allowed.values())/60,
              "all_retained_features_entities_qualified_slots": full_slots,
              "all_retained_features_entities_qualified_hours": full_slots/60,
              "all_entities_intersection_above48h_diagnostic": full_slots >= 48*60,
              "live48h_feature_support_gate": None,
              "frontend_retained_feature_support_hours": sum(r["qualified_rows"] for r in report_entity["frontend"])/60,
              "strict_all_entity_intersection_is_extra_diagnostic_not_new_gate": True,
              "live_fit_certified": False, "public_certified_sources": 0, "T4_open": False,
              "peak_observed_rss_gib": peak_rss/2**30, "ram_budget_gib": 32,
              "fit_ram_projection": {"train_dense_float64_bytes": len(pd.concat(frames_by_split["train"]))*88*8,
                                     "four_train_matrix_copies_bytes": len(pd.concat(frames_by_split["train"]))*88*8*4,
                                     "estimator_overhead_bytes": None,
                                     "scope": "Preprocessing matrix budget only; estimator and missing-feature policy not selected/fitted"},
              "feature_bytes_float64": sum(len(pd.concat(v))*88*8 for v in frames_by_split.values()),
              "labels_changed": False, "prefix_reused": False, "training_started": False,
              "unknowns": ["Per-entity SLI certification beyond frontend remains incomplete",
                           "Actual cAdvisor scrape timestamps were not separately pinned; source-grid deltas alone are not full temporal-completeness certification",
                           "Public adapters are not yet uniformly certified60s-six-bin",
                           "Structural missingness retained; no imputation, scaling or model fitted"]}
    result = save(output, "feature-partitions", report)
    complete_path.write_text(json.dumps({"path": str(result.resolve()), "sha256": sha(result),
                                        "script_sha256": sha(Path(__file__))}, sort_keys=True), encoding="utf-8")
    return {"path": str(result.resolve()), "sha256": sha(result), **{k: report[k] for k in
            ("post_purge_candidate_hours", "all_retained_features_entities_qualified_hours", "live48h_feature_support_gate", "peak_observed_rss_gib")}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("scratch"))
    parser.add_argument("--output", type=Path, default=Path("scratch/live-features-20261008"))
    args = parser.parse_args()
    print(json.dumps(build(args.root, args.output)))
# --- END MODIFICATION ---
