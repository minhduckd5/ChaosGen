"""Read-only collection and bounded public-corpus audit. Never fits an estimator."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime, timezone, timedelta
import hashlib
import json
from itertools import islice
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


# --- START MODIFICATION ---
# Durable pretraining inputs; incomplete audit coverage quarantines the baseline.
def persist_json(directory: Path, name: str, payload: dict) -> Path:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False,
                     separators=(",", ":")).encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{name}-{digest}.json"
    try:
        with path.open("xb") as stream:
            stream.write(raw)
    except FileExistsError:
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("Existing corpus artifact failed integrity verification")
    return path


def collect_live(output: Path, hours: int) -> dict:
    from chaosgen.config.settings import load_settings
    from chaosgen.config.infra_id import resolve_infra_id_from_settings
    from chaosgen.advisor.target_inventory import KubernetesInventory
    from chaosgen.ingestion.telemetry_factory import build_telemetry_collector
    from chaosgen.evaluation.corpus_contract import CorpusBoundaryPolicy
    from chaosgen.ml.entity_corpus_features import EntityCorpusTransformer
    from chaosgen.telemetry.guided_discovery import (
        probe_guided_catalog, discovered_to_pack_queries, resolve_scope_namespace,
    )
    settings = load_settings()
    profile = settings.connect.kubernetes
    inventory = KubernetesInventory(kubeconfig=profile.kubeconfig, context=profile.context,
                                    connect_id=resolve_infra_id_from_settings(settings))
    cluster_before = inventory.fingerprint()
    collector = build_telemetry_collector(settings)
    catalog = probe_guided_catalog(collector.prometheus, collector.loki,
                                   namespace=resolve_scope_namespace(settings))
    if not catalog.queries:
        raise ValueError("No live discovered queries")
    collector.pack_queries = discovered_to_pack_queries(catalog.queries)
    collector.allow_legacy_golden = False
    # Raw log text is a diagnostic sample, not a 168h training baseline.
    collector.include_raw_logs = False
    end = datetime.now(timezone.utc)
    start = end - timedelta(hours=hours)
    print(f"Collecting {len(catalog.queries)} discovered queries for {hours}h", flush=True)
    dataset = collector.collect_range(start, end, step=settings.telemetry.step)
    cluster_after = inventory.fingerprint()
    if cluster_before != cluster_after:
        raise ValueError("Cluster changed while collecting telemetry")
    # MODIFIED: JSON null preserves non-finite Prometheus values as missing, never zero.
    # Per-query invalid_samples records retain the count for quality/audit consumers.
    data_path = persist_json(output, "live-raw", json.loads(dataset.model_dump_json()))
    # MODIFIED: Freeze one dependency horizon for reconciliation and future split embargoes.
    cadence = settings.features.resample_step_seconds
    window_samples = max(2, math.ceil(settings.features.rolling_window_seconds / cadence))
    feature_contract = EntityCorpusTransformer(
        {}, cadence_seconds=cadence, window_samples=window_samples,
        minimum_samples=min(3, window_samples),
    ).contract
    boundary_policy = CorpusBoundaryPolicy(
        policy_id="entity-v2-boundary/1",
        dependency_horizon_seconds=feature_contract["dependency_horizon_seconds"],
        settling_seconds=0,
    )
    manifest = {
        "schema": "entity-corpus-preparation/1", "hours": hours,
        "requested_start": start.isoformat(), "requested_end": end.isoformat(),
        "connect_id": collector.connect_profile_id, "cluster_fingerprint": cluster_before,
        "source_fingerprint": collector.source_fingerprint,
        "queries": [asdict(q) for q in catalog.queries], "discovery_warnings": catalog.warnings,
        "query_count": len(catalog.queries), "series": len(dataset.metrics),
        "samples": dataset.total_samples, "quality": dataset.quality.model_dump(mode="json"),
        "raw_path": str(data_path.resolve()), "raw_sha256": hashlib.sha256(data_path.read_bytes()).hexdigest(),
        "raw_logs": "excluded diagnostic samples; LogQL metric queries retained",
        "nonfinite_encoding": "null; invalid_samples retained in query provenance",
        "entity_feature_contract": feature_contract,
        "boundary_policy": boundary_policy.as_dict(),
        "audit_coverage": "unverified", "baseline_status": "quarantined",
        "baseline_reason": "Historical audit completeness and healthy-window certification are required",
        "training_started": False,
    }
    path = persist_json(output, "live-manifest", manifest)
    return {"manifest": str(path), "queries": len(catalog.queries), "series": len(dataset.metrics),
            "samples": dataset.total_samples, "baseline_status": "quarantined"}


def bounded_files(root: Path, limit: int = 32, depth: int = 6):
    from chaosgen.ingestion.trainable_filter import is_noise_filename, SKIP_DIRS, matches_extension, DEFAULT_TRAINABLE_EXTENSIONS
    if root.is_file():
        return [root]
    found, pending, visited = [], [(root, 0)], 0
    while pending and len(found) < limit and visited < 2000:
        directory, level = pending.pop(0)
        for path in sorted(islice(directory.iterdir(), max(0, 2000 - visited))):
            visited += 1
            if visited > 2000:
                break
            if path.is_symlink():
                continue
            if path.is_dir() and level < depth and path.name.lower() not in SKIP_DIRS:
                pending.append((path, level + 1))
            elif path.is_file() and not is_noise_filename(path.name) and matches_extension(path, DEFAULT_TRAINABLE_EXTENSIONS):
                found.append(path)
                if len(found) == limit:
                    break
    return found


def audit_public(output: Path) -> dict:
    from train_each_dataset import TRAIN_DATASETS
    from chaosgen.evaluation.corpus_contract import predeclare_source_holdouts
    from chaosgen.ingestion.export_loader import ExportLoader
    # MODIFIED: Assign holdouts before any source is opened or classified.
    source_assignment = predeclare_source_holdouts(
        list(TRAIN_DATASETS), holdout_count=2,
        policy_id="entity-v2-whole-source-holdout/1",
        selection_salt="runnable-scenario-contract-v3",
    )
    holdout_sources = set(source_assignment["holdout_sources"])
    results = []
    for slug, (folder, subfolder) in TRAIN_DATASETS.items():
        root = ROOT / "data/public-datasets" / folder
        if subfolder:
            root /= subfolder
        row = {"slug": slug, "input": str(root), "status": "missing", "files": [],
               "v2_transform_verified": False, "training_started": False,
               "corpus_role": "whole_source_holdout" if slug in holdout_sources else "fit_candidate"}
        if root.exists():
            row["status"] = "partial"
            for path in bounded_files(root, limit=3):
                size = path.stat().st_size
                item = {"path": str(path), "bytes": size}
                if size > 32 * 1024 * 1024:
                    item["reason"] = "sample exceeds bounded audit byte budget"
                else:
                    item["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
                    try:
                        loader = ExportLoader.resolve_bundle(path)
                        loader.max_csv_files = 3
                        loader.max_csv_total_bytes = 32 * 1024 * 1024
                        loader.max_log_lines = 1000
                        dataset = loader.load()
                        item.update(series=len(dataset.metrics), samples=dataset.total_samples,
                                    log_entries=sum(len(s.entries) for s in dataset.logs),
                                    status="readable" if dataset.total_samples or dataset.logs else "empty")
                    except Exception as exc:
                        item.update(status="unsupported", reason=type(exc).__name__)
                row["files"].append(item)
            row["reason"] = "Bounded loader audit only; entity mapping, labels and v2 transformation require verification"
        results.append(row)
        print(f"{slug}: {row['status']} ({len(row['files'])} files audited)", flush=True)
    payload = {"schema": "entity-public-audit/2", "training_started": False,
               "source_assignment": source_assignment, "sources": results}
    path = persist_json(output, "public-audit", payload)
    return {"manifest": str(path), "sources": len(results)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["public-audit", "live-snapshot", "audit-live"])
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "scratch/entity-v2-pretrain")
    parser.add_argument("--hours", type=int, default=168)
    args = parser.parse_args()
    if args.hours < 1 or args.hours > 168:
        parser.error("hours must be between 1 and 168")
    if args.mode == "audit-live":
        if args.manifest is None:
            parser.error("audit-live requires --manifest")
        result = audit_live(args.manifest, args.output)
    elif args.mode == "public-audit":
        result = audit_public(args.output)
    else:
        result = collect_live(args.output, args.hours)
    print(json.dumps(result), flush=True)


def audit_live(manifest_path: Path, output: Path) -> dict:
    from collections import Counter
    from chaosgen.storage.audit import default_audit_path
    from chaosgen.evaluation.corpus_contract import CorpusBoundaryPolicy, Window, reconcile_baseline
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    start = datetime.fromisoformat(manifest["requested_start"])
    end = datetime.fromisoformat(manifest["requested_end"])
    audit_path = default_audit_path()
    raw = audit_path.read_bytes() if audit_path.exists() else b""
    events, malformed = [], 0
    for line in raw.decode("utf-8").splitlines():
        try:
            event = json.loads(line)
            stamp = datetime.fromisoformat(event["timestamp"])
            if start <= stamp <= end:
                events.append({key: event.get(key) for key in
                               ("event_id", "timestamp", "event_type", "run_id", "outcome")})
        except (ValueError, KeyError, TypeError):
            malformed += 1
    # MODIFIED: Reuse the exact collection-time policy; legacy manifests remain unverified.
    policy_payload = manifest.get("boundary_policy")
    if isinstance(policy_payload, dict):
        boundary_policy = CorpusBoundaryPolicy(
            policy_id=policy_payload["policy_id"],
            dependency_horizon_seconds=policy_payload["dependency_horizon_seconds"],
            settling_seconds=policy_payload["settling_seconds"],
        )
        boundary_policy_status = "verified_from_source_manifest"
    else:
        boundary_policy = CorpusBoundaryPolicy(
            policy_id="legacy-unverified", dependency_horizon_seconds=0, settling_seconds=0,
        )
        boundary_policy_status = "unverified"
    # Legacy event streams have no completeness or healthy/recovery attestation.
    # Quarantine is mandatory until external/run evidence supplies those intervals.
    reconciled = reconcile_baseline([Window(start.timestamp(), end.timestamp())],
                                    audit_coverage=[], mutation_windows=[], healthy_windows=[],
                                    boundary_policy=boundary_policy)
    result = {"schema": "entity-live-audit/1", "source_manifest": str(manifest_path.resolve()),
              "source_manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
              "audit_sha256": hashlib.sha256(raw).hexdigest(), "audit_exists": audit_path.exists(),
              "window_event_counts": dict(Counter(event["event_type"] for event in events)),
              "events": events, "malformed_rows": malformed,
              "boundary_policy_status": boundary_policy_status,
              "coverage_status": "unverified", "recovery_intervals": "not established by this audit",
              "baseline": reconciled, "split_status": "blocked_no_certified_baseline",
              "training_started": False}
    path = persist_json(output, "live-audit", result)
    return {"manifest": str(path), "event_counts": result["window_event_counts"],
            "split_status": result["split_status"]}


if __name__ == "__main__":
    main()
# --- END MODIFICATION ---
