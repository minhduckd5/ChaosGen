"""Read-only collection and bounded public-corpus audit. Never fits an estimator."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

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


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def collect_live(output: Path, hours: int) -> dict:
    from chaosgen.advisor.target_inventory import KubernetesInventory
    from chaosgen.config.infra_id import resolve_infra_id_from_settings
    from chaosgen.config.settings import load_settings
    from chaosgen.evaluation.corpus_contract import CorpusBoundaryPolicy
    from chaosgen.ingestion.telemetry_factory import build_telemetry_collector
    from chaosgen.ml.entity_corpus_features import EntityCorpusTransformer
    from chaosgen.telemetry.guided_discovery import (
        discovered_to_pack_queries,
        probe_guided_catalog,
        resolve_scope_namespace,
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
        "raw_path": str(data_path.resolve()), "raw_sha256": file_sha256(data_path),
        "raw_logs": "excluded diagnostic samples; LogQL metric queries retained",
        "nonfinite_encoding": "null; invalid_samples retained in query provenance",
        "entity_feature_contract": feature_contract,
        "boundary_policy": boundary_policy.as_dict(),
        "source_binding_verified": dataset.source_binding_verified,
        "audit_coverage": "unverified", "baseline_status": "quarantined",
        "baseline_reason": "Historical audit completeness and healthy-window certification are required",
        "training_started": False,
    }
    path = persist_json(output, "live-manifest", manifest)
    return {"manifest": str(path), "queries": len(catalog.queries), "series": len(dataset.metrics),
            "samples": dataset.total_samples, "baseline_status": "quarantined"}


def audit_public(output: Path) -> dict:
    from train_each_dataset import TRAIN_DATASETS

    from chaosgen.evaluation.corpus_audit import stratified_audit_files
    from chaosgen.evaluation.corpus_contract import (
        SourceCertificationPolicy,
        evaluate_source_certification,
        predeclare_source_holdouts,
    )
    from chaosgen.ingestion.export_loader import ExportLoader
    # MODIFIED: Assign holdouts before any source is opened or classified.
    source_assignment = predeclare_source_holdouts(
        list(TRAIN_DATASETS), holdout_count=2,
        policy_id="entity-v2-whole-source-holdout/1",
        selection_salt="runnable-scenario-contract-v3",
    )
    holdout_sources = set(source_assignment["holdout_sources"])
    certification_policy = SourceCertificationPolicy()

    # MODIFIED: Every source, including a missing source, carries the same fail-closed evidence shape.
    def empty_certification_evidence() -> dict:
        return {
            "manual_review_status": "pending",
            "manual_review_evidence_hash": None,
            "v2_transform_verified": False,
            "deterministic_transform_verified": False,
            "timestamp_mapping_verified": False,
            "entity_mapping_verified": False,
            "fault_label_mapping_verified": False,
            "accepted_healthy_rows": 0,
            "accepted_healthy_evaluation_windows": 0,
            "signal_families": [],
            "application_signal_families": [],
            "evaluation_families": [],
            "fault_episodes_by_family": {},
            "log_metric_alignment": None,
        }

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
            selected, scan = stratified_audit_files(root, limit=12)
            row["scan"] = scan
            semantic_counts: dict[str, int] = {}
            telemetry_readable = 0
            for path, classification in selected:
                size = path.stat().st_size
                # MODIFIED: File evidence remains reviewable without relying on host-specific paths.
                item = {
                    "path": str(path),
                    "relative_path": path.relative_to(root).as_posix() if root.is_dir() else path.name,
                    "bytes": size,
                    "reason_code": re.sub(
                        r"[^a-z0-9]+", "_", classification.reason.lower()
                    ).strip("_"),
                    "parser": None,
                    "adapter_version": None,
                    "timestamp_fields": [],
                    "entity_fields": [],
                    "schema_mapping_status": "unverified",
                    **classification.as_dict(),
                }
                semantic_counts[classification.kind] = semantic_counts.get(classification.kind, 0) + 1
                if size > 32 * 1024 * 1024:
                    item.update(status="budget_exceeded",
                                audit_reason="sample exceeds bounded audit byte budget")
                elif classification.sensitive:
                    # MODIFIED: Never hash or parse credential-shaped metadata during audit.
                    item.update(status="classified_non_telemetry", content_hash="suppressed_sensitive")
                else:
                    item["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
                    if classification.kind != "telemetry":
                        item["status"] = "classified_non_telemetry"
                    elif classification.requires_adapter:
                        item["status"] = "adapter_required"
                    else:
                        try:
                            loader = ExportLoader.resolve_bundle(path)
                            loader.max_csv_files = 3
                            loader.max_csv_total_bytes = 32 * 1024 * 1024
                            loader.max_log_lines = 1000
                            dataset = loader.load()
                            item["parser"] = "ExportLoader.resolve_bundle"
                            item.update(series=len(dataset.metrics), samples=dataset.total_samples,
                                        status="readable" if dataset.total_samples else "empty")
                            if dataset.total_samples:
                                telemetry_readable += 1
                        # A malformed third-party export must quarantine this sample while the
                        # bounded audit continues across independent public sources.
                        except Exception as exc:  # noqa: BLE001
                            item.update(status="unsupported", audit_reason=type(exc).__name__)
                item["read_status"] = item["status"]
                row["files"].append(item)
            row["semantic_counts_selected"] = dict(sorted(semantic_counts.items()))
            row["telemetry_files_readable"] = telemetry_readable
            # MODIFIED: Inventory never self-certifies; adapters and human semantic review add proof later.
            evidence = empty_certification_evidence()
            evidence["signal_families"] = sorted({
                item["signal_family"] for item in row["files"]
                if item["kind"] == "telemetry" and item["signal_family"] != "other"
            })
            evidence["application_signal_families"] = sorted({
                item["signal_family"] for item in row["files"]
                if item["kind"] == "telemetry" and item["scope_hint"] == "application"
                and item["signal_family"] != "other"
            })
            row["reason"] = (
                "Semantic bounded audit only; source remains partial until entity mapping, labels, "
                "signal-family coverage and Entity v2 transformation are certified"
            )
        else:
            evidence = empty_certification_evidence()
            row["reason"] = "Pinned public corpus source is missing"
        row["certification_evidence"] = evidence
        row["eligibility"] = evaluate_source_certification(
            evidence, policy=certification_policy,
        )
        results.append(row)
        print(f"{slug}: {row['status']} ({len(row['files'])} files audited)", flush=True)
    payload = {"schema": "entity-public-audit/4", "training_started": False,
               "source_assignment": source_assignment,
               "source_certification_policy": certification_policy.as_dict(), "sources": results}
    path = persist_json(output, "public-audit", payload)
    return {"manifest": str(path), "sources": len(results)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["public-audit", "live-snapshot", "audit-live"])
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--attestations", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "scratch/entity-v2-pretrain")
    parser.add_argument("--hours", type=int, default=168)
    args = parser.parse_args()
    if args.hours < 1 or args.hours > 168:
        parser.error("hours must be between 1 and 168")
    if args.mode == "audit-live":
        if args.manifest is None:
            parser.error("audit-live requires --manifest")
        result = audit_live(args.manifest, args.output, attestations_path=args.attestations)
    elif args.mode == "public-audit":
        result = audit_public(args.output)
    else:
        result = collect_live(args.output, args.hours)
    print(json.dumps(result), flush=True)


def audit_live(manifest_path: Path, output: Path, *, attestations_path: Path | None = None) -> dict:
    from collections import Counter

    from chaosgen.evaluation.corpus_contract import (
        CorpusBoundaryPolicy,
        Window,
        reconcile_baseline_segments,
    )
    from chaosgen.evaluation.baseline_attestation import MUTATING_EVENTS, reconcile_observations
    from chaosgen.storage.audit import default_audit_path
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
    # MODIFIED: Only a sealed, source-matched observation chain supplies intervals.
    attestation = None
    audit_coverage: list[Window] = []
    healthy_windows: list[Window] = []
    mutation_windows: list[Window] = []
    if attestations_path is not None:
        try:
            rows = [json.loads(line) for line in attestations_path.read_text(encoding="utf-8").splitlines()]
            if not rows:
                raise ValueError("Empty attestation journal")
            final_audit = rows[-1].get("audit") or {}
            final_size = final_audit.get("size")
            if (not isinstance(final_size, int) or final_size > len(raw)
                    or hashlib.sha256(raw[:final_size]).hexdigest() != final_audit.get("sha256")):
                raise ValueError("Current audit file does not extend the final attested watermark")
            attestation = reconcile_observations(
                rows, connect_id=manifest["connect_id"],
                cluster_fingerprint=manifest["cluster_fingerprint"],
                source_fingerprint=manifest["source_fingerprint"],
            )
            audit_coverage = [Window(**row) for row in attestation["audit_coverage"]]
            healthy_windows = [Window(**row) for row in attestation["healthy_windows"]]
            mutation_windows = [Window(**row) for row in attestation["mutation_windows"]]
            # Late audit rows cannot silently preserve an earlier accepted segment.
            for event in events:
                if event["event_type"] not in MUTATING_EVENTS:
                    continue
                stamp = datetime.fromisoformat(event["timestamp"]).timestamp()
                mutation_windows.extend(
                    Window(row["start"], row["end"])
                    for row in attestation["intervals"]
                    if row["start"] <= stamp < row["end"]
                )
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
            attestation = {"status": "invalid", "reason": type(exc).__name__}
    # Legacy manifests do not prove source binding, quality or the feature horizon.
    feature_contract = manifest.get("entity_feature_contract") or {}
    raw_path = Path(manifest.get("raw_path", ""))
    raw_hash = manifest.get("raw_sha256")
    raw_verified = (bool(raw_hash) and raw_path.is_file()
                    and file_sha256(raw_path) == raw_hash)
    manifest_proof_ok = (
        manifest.get("source_binding_verified") is True
        and (manifest.get("quality") or {}).get("passed") is True
        and raw_verified
        and boundary_policy_status == "verified_from_source_manifest"
        and feature_contract.get("dependency_horizon_seconds")
        == boundary_policy.dependency_horizon_seconds
    )
    if not manifest_proof_ok:
        audit_coverage = []
        healthy_windows = []
    reconciled = reconcile_baseline_segments(
        Window(start.timestamp(), end.timestamp()),
        audit_coverage=audit_coverage, mutation_windows=mutation_windows,
        healthy_windows=healthy_windows,
        boundary_policy=boundary_policy,
    )
    accepted = reconciled["accepted_seconds"] > 0
    result = {"schema": "entity-live-audit/2", "source_manifest": str(manifest_path.resolve()),
              "source_manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
              "audit_sha256": hashlib.sha256(raw).hexdigest(), "audit_exists": audit_path.exists(),
              "window_event_counts": dict(Counter(event["event_type"] for event in events)),
              "events": events, "malformed_rows": malformed,
              "boundary_policy_status": boundary_policy_status,
              "coverage_status": "verified_segments" if accepted else "unverified",
              "recovery_intervals": "represented_by_quarantined_mutation_intervals",
              "attestation_status": ("verified_segments" if accepted else "missing_or_invalid_proof"),
              "manifest_proof_ok": manifest_proof_ok,
              "raw_verified": raw_verified,
              "attestation": attestation,
              "baseline": reconciled,
              "split_status": "segmented_evidence_only" if accepted else "blocked_no_certified_baseline",
              "training_started": False}
    path = persist_json(output, "live-audit", result)
    return {"manifest": str(path), "event_counts": result["window_event_counts"],
            "split_status": result["split_status"]}


if __name__ == "__main__":
    main()
# --- END MODIFICATION ---
