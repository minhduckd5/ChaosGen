"""Verify baseline telemetry ownership and optionally pin its Connect source."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from chaosgen.advisor.target_inventory import KubernetesInventory
from chaosgen.config.infra_id import resolve_infra_id_from_settings
from chaosgen.config.settings import (
    SETTINGS_FILE,
    TelemetrySourceBinding,
    load_settings,
    save_settings,
)
from chaosgen.evaluation.baseline_attestation import assess_source_exclusivity
from chaosgen.evaluation.source_boundary import verify_boundary
from chaosgen.ingestion.telemetry_factory import build_telemetry_collector
from scripts.prepare_entity_corpus import persist_json


# --- START MODIFICATION ---
# --apply requires pod ownership, pinned ingress proof, and operator authorization.
def inspect_source() -> tuple[dict, object]:
    settings = load_settings()
    connect_id = resolve_infra_id_from_settings(settings)
    profile = settings.connect.kubernetes
    inventory = KubernetesInventory(kubeconfig=profile.kubeconfig,
                                    context=profile.context, connect_id=connect_id)
    before = inventory.fingerprint()
    cluster_rows = inventory._get(["get", "pods", "--all-namespaces", "-o", "json"])["items"]
    cluster_pods = {
        (row["metadata"]["namespace"], row["metadata"]["name"]): row["metadata"]["uid"]
        for row in cluster_rows
    }
    required = {name for namespace, name in cluster_pods if namespace == "default"
                and name.startswith(("frontend-", "loadgenerator-"))}
    collector = build_telemetry_collector(settings)
    prom_rows = collector.prometheus.query("kube_pod_info")
    prometheus_pods = {
        (row.labels.get("namespace", ""), row.labels.get("pod", "")): row.labels.get("uid", "")
        for row in prom_rows
    }
    loki_names, loki_error = collector.loki.label_values("pod")
    prom_clusters, prom_cluster_error = collector.prometheus.label_values("cluster")
    loki_clusters, loki_cluster_error = collector.loki.label_values("cluster")
    boundary = verify_boundary(settings)
    after = inventory.fingerprint()
    evidence = assess_source_exclusivity(
        cluster_pods, prometheus_pods, set(loki_names), required_pod_names=required,
    )
    probe_status = "passed" if (
        before == after and loki_error is None
        and prom_cluster_error is None and loki_cluster_error is None
        and prom_clusters == ["onprem-vm"] and loki_clusters == ["onprem-vm"]
        and boundary.get("status") == "verified"
    ) else "blocked"
    report = {
        "schema": "entity-baseline-source-binding/2",
        "connect_id": connect_id,
        "cluster_fingerprint": after,
        "source_fingerprint": collector.source_fingerprint,
        # MODIFIED: Record the exact prior formula for an explicit one-time migration.
        "legacy_source_fingerprint": hashlib.sha256("|".join([
            connect_id, collector.prometheus.base_url, collector.loki.base_url,
            ",".join(collector.pack_queries.pack_ids) if collector.pack_queries else "legacy",
        ]).encode("utf-8")).hexdigest(),
        "observed": evidence,
        "observed_cluster_labels": {"prometheus": prom_clusters, "loki": loki_clusters},
        "boundary": boundary,
        "probe_status": probe_status,
        "operator_exclusivity_attestation_required": True,
        "training_started": False,
    }
    return report, settings


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--exclusive-confirmed", action="store_true")
    parser.add_argument("--replace-boundary", action="store_true")
    parser.add_argument("--migrate-source-identity-v2", action="store_true")
    parser.add_argument("--output", type=Path,
                        default=ROOT / "scratch/entity-v2-baseline-attestation")
    args = parser.parse_args()
    if args.apply and not args.exclusive_confirmed:
        parser.error("--apply requires --exclusive-confirmed")
    settings_before = hashlib.sha256(SETTINGS_FILE.read_bytes()).hexdigest()
    report, settings = inspect_source()
    artifact = persist_json(args.output, "source-binding-evidence", report)
    if (report["observed"]["status"] != "observed_pod_scope"
            or report["probe_status"] != "passed"):
        raise ValueError("Prometheus/Loki ownership proof is incomplete")
    status = "verified_read_only"
    if args.apply:
        if hashlib.sha256(SETTINGS_FILE.read_bytes()).hexdigest() != settings_before:
            raise ValueError("Settings changed during the source probe")
        connect_id = report["connect_id"]
        new_binding = TelemetrySourceBinding(
            source_fingerprint=report["source_fingerprint"],
            cluster_fingerprint=report["cluster_fingerprint"],
            boundary_fingerprint=report["boundary"]["boundary_fingerprint"],
            cluster_labels=["onprem-vm"], exclusive=True,
        )
        existing = settings.telemetry.source_bindings.get(connect_id)
        if existing is not None and existing != new_binding:
            same_cluster = existing.cluster_fingerprint == new_binding.cluster_fingerprint
            same_boundary = existing.boundary_fingerprint == new_binding.boundary_fingerprint
            migration = (args.migrate_source_identity_v2 and same_cluster and same_boundary
                         and existing.source_fingerprint == report["legacy_source_fingerprint"])
            boundary_rebind = (args.replace_boundary and same_cluster
                               and existing.source_fingerprint == new_binding.source_fingerprint)
            if not (migration or boundary_rebind):
                raise ValueError("Existing Connect source binding differs; review required")
        if existing is None:
            settings.telemetry.source_bindings[connect_id] = new_binding
            save_settings(settings)
            status = "binding_saved"
        elif existing != new_binding:
            # MODIFIED: A reviewed VM boundary revision keeps the same Connect identity.
            settings.telemetry.source_bindings[connect_id] = new_binding
            save_settings(settings)
            status = "source_identity_migrated" if migration else "boundary_rebound"
        else:
            status = "already_bound"
        verified = build_telemetry_collector(load_settings())
        if not verified.source_binding_verified:
            raise ValueError("Saved source binding did not verify against live cluster")
    print(json.dumps({"status": status, "evidence": str(artifact),
                      "connect_id": report["connect_id"],
                      "cluster_fingerprint": report["cluster_fingerprint"],
                      "source_fingerprint": report["source_fingerprint"]}, sort_keys=True))


if __name__ == "__main__":
    main()
# --- END MODIFICATION ---
