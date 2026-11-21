"""Offline stage-one corpus extraction; never splits features or fits estimators."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import psutil
import pyarrow as pa
import pyarrow.parquet as pq

from chaosgen.evaluation.corpus_contract import resolve_source_holdouts
from chaosgen.ml.entity_corpus_features import FEATURE_COLUMNS, SIGNALS
from scripts.verify_baseline_snapshot import (
    assess,
    digest,
    load_pinned_policy,
    load_verified,
    merge_http_evidence,
    merge_supplement,
)

# --- START MODIFICATION ---
# Stage one retains rejected observations for review without declaring them fit rows.
POLICY_HASH = "c286b4dbddc8efe449debc94303625aaada4e2318cb53504d3794a8973b18507"
PREFIXES = {
    "manifest": "live-manifest-a3b01", "audit": "live-audit-09e9bc",
    "verification": "baseline-verification-57ea3", "http": "baseline-http-evidence-f4c4",
    "supplement": "baseline-supplement-db06", "policy": "baseline-sli-policy-1-c286",
}


def sha(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def sealed(path: Path) -> dict:
    if sha(path) != path.stem.rsplit("-", 1)[-1]:
        raise ValueError(f"Evidence hash mismatch: {path.name}")
    return json.loads(path.read_bytes())


def save(directory: Path, name: str, payload: dict) -> Path:
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False,
                     allow_nan=False, separators=(",", ":")).encode()
    digest = hashlib.sha256(raw).hexdigest()
    target = directory / f"{name}-{digest}.json"
    if target.exists():
        if target.read_bytes() != raw:
            raise ValueError("Output integrity mismatch")
    else:
        target.write_bytes(raw)
    return target


def selected(samples: list[dict], start: float, end: float,
             stamps: list[float] | None = None) -> list[dict]:
    """Half-open segments tolerate only the snapshot's submillisecond precision."""
    if stamps is None:
        stamps = [s["timestamp"] for s in samples]
        if stamps != sorted(stamps) or len(set(stamps)) != len(stamps):
            raise ValueError("Unsorted/duplicate raw timestamps require explicit reconciliation")
    left, right = bisect_left(stamps, start - .001), bisect_left(stamps, end - .001)
    return samples[left:right]


def rule(series: dict, origin: str, queries: dict) -> dict:
    qid = series.get("query_id", "")
    entity = series.get("entity_name") or series.get("labels", {}).get("app")
    result = {"signal": None, "unit": None, "multiplier": 1,
              "status": "missing", "reason": "unverified_semantics_or_entity",
              "sampled": False, "entity": entity, "namespace": None}
    if origin == "http":
        key = series["native_key"]
        signal, unit, multiplier = {
            "requests": ("request_rate", "requests_per_second", 1 / 300),
            "ratio": ("errors", "ratio", 1), "latency": ("latency", "seconds", 1),
        }[key]
        result.update(signal=signal, unit=unit, multiplier=multiplier, status="replace_native",
                      reason="pinned_unsampled_frontend_http", entity="frontend", namespace="default")
    elif qid.startswith(("boutique_", "traces_")):
        result.update(sampled=True, reason="sampled_trace_source; recording_rule_rate_semantics_unfit")
    elif not entity or entity == "_system":
        result["reason"] = "entity_labels_lost; do_not_invent_workload_identity"
    elif origin == "snapshot" and qid in ("log_volume", "log_error_rate"):
        query = queries[qid]["query"]
        if '[60s]' in query and 'namespace="default"' in query:
            result.update(signal=qid, unit="lines_per_second", status="keep_for_review",
                          reason="log_contract_60s; completeness_not_certified", namespace="default")
    elif origin == "snapshot" and qid == "rpc_server_call_duration_seconds_bucket" and entity != "frontend":
        result.update(signal="latency", unit="seconds", status="keep_for_review",
                      reason="native_rpc_server_p95; namespace_and_pipeline_coverage_unverified")
    elif origin == "supplement":
        result["reason"] = "health_corroboration_only; no_automatic_service_identity_join"
    return result


def simulations(public: dict) -> list[dict]:
    assignment = public["source_assignment"]
    priority = assignment["holdout_priority"]
    actual = {s["slug"]: {k: s["eligibility"][k] for k in
              ("fit_eligible", "evaluation_eligible", "holdout_eligible")} for s in public["sources"]}
    result = [{"scenario": "actual_audit_v4", "hypothetical": False,
               "resolution": resolve_source_holdouts(assignment, actual)}]
    for missing in ([], ["gaia"], ["traintickettrace"], ["gaia", "traintickettrace"],
                    ["gaia", "traintickettrace", "loghub"],
                    ["gaia", "traintickettrace", "loghub", "cloud-opsbench", "multidimension"]):
        eligible = {name: {"fit_eligible": name not in missing,
                          "evaluation_eligible": name not in missing,
                          "holdout_eligible": name not in missing} for name in priority}
        result.append({"scenario": "hypothetical_ineligible:" + ",".join(missing),
                       "hypothetical": True, "assumption": "All other sources fully eligible, not certification",
                       "resolution": resolve_source_holdouts(assignment, eligible)})
    return result


def run(source: Path, output: Path, public_path: Path) -> dict:
    paths = {}
    for name, prefix in PREFIXES.items():
        found = list(source.glob(prefix + "*.json"))
        if len(found) != 1:
            raise ValueError(f"Expected exactly one pinned {name}")
        paths[name] = found[0]
    manifest, audit, snapshot = load_verified(paths["manifest"], paths["audit"])
    report = json.loads(paths["verification"].read_bytes())
    if digest(report) != paths["verification"].stem.rsplit("-", 1)[-1]:
        raise ValueError("Verification semantic content hash mismatch")
    policy = load_pinned_policy(paths["policy"], POLICY_HASH)
    supplement = sealed(paths["supplement"])
    http = sealed(paths["http"])
    public = sealed(public_path)
    merged = merge_supplement(paths["manifest"], manifest, snapshot, paths["supplement"])
    merged = merge_http_evidence(paths["manifest"], manifest, merged, paths["http"], policy, POLICY_HASH)
    reproduced = assess(manifest, audit, merged, policy)
    if reproduced["segments"] != report["segments"] or reproduced["hours"] != report["hours"]:
        raise ValueError("Pinned CLEAN segmentation does not reproduce")
    for key, evidence_key in (("manifest", "manifest_sha256"), ("audit", "audit_sha256"),
                              ("supplement", "supplement_sha256"), ("http", "http_evidence_sha256"),
                              ("policy", "policy_file_sha256")):
        if sha(paths[key]) != report["evidence"][evidence_key]:
            raise ValueError("Verification evidence chain mismatch")
    if tuple(manifest["entity_feature_contract"]["columns"]) != FEATURE_COLUMNS:
        raise ValueError("Frozen ordered feature schema mismatch")
    clean = [s for s in report["segments"] if s["status"] == "CLEAN"]
    queries = {q["id"]: q for q in manifest["queries"]}
    series = [(s, "snapshot", manifest["raw_sha256"]) for s in snapshot["metrics"]]
    series += [(s, "supplement", sha(paths["supplement"])) for s in supplement["metrics"]]
    series += [({"query_id": "native_frontend_" + key, "native_key": key,
                 "entity_name": "frontend", "labels": policy["source"]["labels"],
                 "samples": http["resolved"][key]}, "http", sha(paths["http"]))
               for key in ("requests", "ratio", "latency")]
    mappings = [{"series_id": i, "query_id": s.get("query_id"), "labels": s.get("labels", {}),
                 "origin": origin, **rule(s, origin, queries)}
                for i, (s, origin, _) in enumerate(series)]
    # MODIFIED: Validate once, then use bounded binary slices for every CLEAN segment.
    timestamp_indexes = [[sample["timestamp"] for sample in s["samples"]] for s, _, _ in series]
    for stamps in timestamp_indexes:
        if any(not math.isfinite(t) for t in stamps) or stamps != sorted(stamps) or len(set(stamps)) != len(stamps):
            raise ValueError("Raw timestamps must be finite, ordered and unique")
    revision = {"schema": "live-signal-mapping/1", "date": "2026-10-07",
                "ordered_feature_columns": FEATURE_COLUMNS, "signals": SIGNALS,
                "series": mappings, "frozen_feature_contract": manifest["entity_feature_contract"],
                "boundary_policy": manifest["boundary_policy"],
                "masks_are_already_features": True, "schema_change_authorized": False,
                "sampling_excluded_no_zero_imputation": True}
    output.mkdir(parents=True, exist_ok=True)
    mapping_path = save(output, "mapping", revision)
    resolver_path = save(output, "holdout-simulation", {"audit_sha256": sha(public_path),
                        "cases": simulations(public), "training_started": False})
    segment_report, coverage = [], Counter()
    timezone_local = timezone(timedelta(hours=7))
    schema = pa.schema([("segment_id", pa.string()), ("series_id", pa.int32()),
                        ("timestamp", pa.float64()), ("entity", pa.string()),
                        ("namespace", pa.string()), ("query_id", pa.string()),
                        ("signal", pa.string()), ("raw_value", pa.float64()),
                        ("normalized_value", pa.float32()), ("missing", pa.bool_()),
                        ("reason", pa.string()), ("source_artifact_sha256", pa.string())])
    for index, segment in enumerate(clean):
        segment_id = f"clean-{index:03d}"
        path = output / (segment_id + ".parquet")
        rows, times, candidates = 0, set(), defaultdict(set)
        with pq.ParquetWriter(path, schema, compression="zstd") as writer:
            for mapping, (s, _, artifact_hash), stamps in zip(mappings, series, timestamp_indexes):
                records = []
                for sample in selected(s["samples"], segment["start"], segment["end"], stamps):
                    value = sample.get("value")
                    finite = isinstance(value, (float, int)) and math.isfinite(value)
                    usable = finite and mapping["signal"] is not None
                    normalized = value * mapping["multiplier"] if usable else None
                    # Float32 overflow remains missing; it never becomes an infinite feature.
                    if normalized is not None and abs(normalized) > 3.402823466e38:
                        normalized = None
                    record = {"segment_id": segment_id, "series_id": mapping["series_id"],
                              "timestamp": sample["timestamp"], "entity": mapping["entity"],
                              "namespace": mapping["namespace"], "query_id": s.get("query_id"),
                              "signal": mapping["signal"], "raw_value": value if finite else None,
                              "normalized_value": normalized, "missing": normalized is None,
                              "reason": mapping["reason"], "source_artifact_sha256": artifact_hash}
                    records.append(record)
                    grid_slot = math.floor((sample["timestamp"] - report["window"]["start"] + .001) / 60)
                    times.add(grid_slot)
                    if mapping["signal"]:
                        key = (mapping["entity"], mapping["signal"])
                        coverage[(*key, "expected")] += 1
                        coverage[(*key, "present")] += normalized is not None
                        if normalized is not None:
                            candidates[key].add(grid_slot)
                if records:
                    writer.write_table(pa.Table.from_pylist(records, schema=schema))
                    rows += len(records)
        local = datetime.fromtimestamp(segment["start"], timezone_local)
        segment_report.append({"id": segment_id, **segment, "duration_seconds": segment["end"] - segment["start"],
                               "start_local": local.isoformat(), "weekday": local.strftime("%A"),
                               "hour": local.hour, "unique_observation_timestamps": len(times),
                               "long_format_rows": rows, "path": str(path.resolve()), "sha256": sha(path),
                               "gap_from_previous_seconds": None if index == 0 else segment["start"] - clean[index - 1]["end"],
                               "candidate_support": [{"entity": k[0], "signal": k[1], "observations": len(v)}
                                                     for k, v in sorted(candidates.items())]})
    entities = sorted({m["entity"] for m in mappings if m["signal"]})
    grid_observations = round(sum(s["duration_seconds"] for s in segment_report) / 60)
    feature_coverage = [{"entity": entity, "signal": signal,
                         "expected_observations": grid_observations,
                         "stored_observations": coverage[(entity, signal, "expected")],
                         "present_observations": coverage[(entity, signal, "present")],
                         "missing_fraction": (1 - coverage[(entity, signal, "present")] /
                                              grid_observations),
                         "fit_eligible": False}
                        for entity in entities for signal in SIGNALS]
    # Split alternatives are estimates over whole chronological CLEAN segments, not assignments.
    proposals = []
    for train, validation in ((.6, .2), (.7, .15), (.8, .1)):
        total = sum(s["duration_seconds"] for s in segment_report)
        cumulative = [0]
        for segment in segment_report:
            cumulative.append(cumulative[-1] + segment["duration_seconds"])
        train_cut = min(range(1, len(segment_report) - 1), key=lambda i: abs(cumulative[i] - total * train))
        validation_cut = min(range(train_cut + 1, len(segment_report)),
                             key=lambda i: abs(cumulative[i] - total * (train + validation)))
        groups = {"train": segment_report[:train_cut],
                  "validation": segment_report[train_cut:validation_cut],
                  "test": segment_report[validation_cut:]}
        proposals.append({"requested_ratios": [train, validation, round(1-train-validation, 2)],
                          "provisional_before_purge": True,
                          "groups": {key: {"segments": len(values),
                              "hours": sum(s["duration_seconds"] for s in values) / 3600,
                              "observation_timestamps": sum(s["unique_observation_timestamps"] for s in values),
                              "entity_signal_support": dict(Counter({
                                  f"{entity}/{signal}": sum(c["observations"] for s in values for c in s["candidate_support"]
                                                            if c["entity"] == entity and c["signal"] == signal)
                                  for entity in entities for signal in SIGNALS}))}
                                     for key, values in groups.items()},
                          "certified_feature_rows": None})
    memory = psutil.Process().memory_info()
    result = {"schema": "live-clean-raw-extraction/1", "stage": 1,
              "inputs": {name: {"path": str(path.resolve()), "sha256": sha(path)} for name, path in paths.items()},
              "raw_snapshot_sha256": manifest["raw_sha256"], "script_sha256": sha(Path(__file__)),
              "mapping": str(mapping_path.resolve()), "mapping_sha256": sha(mapping_path),
              "resolver_report": str(resolver_path.resolve()), "segments": segment_report,
              "hours": report["hours"], "scope": report["scope"],
              "feature_coverage": feature_coverage, "split_options": proposals,
              "cadence_issue": {"frozen_feature_seconds": manifest["entity_feature_contract"]["cadence_seconds"],
                                 "observed_seconds": manifest["quality"]["resolved_thresholds"]["cadence_seconds"],
                                 "resolved": False},
              "ram": {"extraction_rss_bytes": memory.rss,
                      "extraction_peak_working_set_bytes": getattr(memory, "peak_wset", memory.rss),
                      "fit_matrix_bytes_per_row_float32": len(FEATURE_COLUMNS) * 4,
                      "fit_peak_bytes": None, "row_cap": None,
                      "reason": "Feature rows and preprocessing/estimator allocations not yet measured"},
              "certified_feature_rows": None, "feature_partitions_created": False,
              "training_started": False, "server_contacted": False,
              "questions": ["Choose chronological split after cadence/feature support review",
                            "Resolve frozen 59s feature cadence vs 60s observations without silently changing boundary policy",
                            "Review missingness; do not impute or change existing mask schema at stage one"],
              "unknowns": ["No all-target feature certification", "RPC namespace/pipeline completeness unverified",
                           "Log transport coverage unverified; absent errors not imputed",
                           "CPU/memory/network workload identity lost in discovered aggregation",
                           "Final feature rows, null proportions after rolling and purged split counts deferred to stage two"]}
    report_path = save(output, "extraction", result)
    return {"report": str(report_path.resolve()), "sha256": sha(report_path),
            "segments": len(clean), "raw_rows": sum(s["long_format_rows"] for s in segment_report),
            "peak_working_set_bytes": result["ram"]["extraction_peak_working_set_bytes"],
            "training_started": False}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--public-audit", type=Path, required=True)
    args = parser.parse_args()
    if args.output.resolve() == args.source.resolve():
        raise ValueError("Output must not overwrite the evidence directory")
    print(json.dumps(run(args.source, args.output, args.public_audit)))


if __name__ == "__main__":
    main()
# --- END MODIFICATION ---
