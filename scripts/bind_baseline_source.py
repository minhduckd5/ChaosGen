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
from chaosgen.ingestion.telemetry_factory import build_telemetry_collector
from scripts.prepare_entity_corpus import persist_json


# --- START MODIFICATION ---
# --apply requires observed source ownership plus an explicit exclusivity attestation.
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
    after = inventory.fingerprint()
    evidence = assess_source_exclusivity(
        cluster_pods, prometheus_pods, set(loki_names), required_pod_names=required,
    )
    probe_status = "passed" if before == after and loki_error is None else "blocked"
    report = {
        "schema": "entity-baseline-source-binding/1",
        "connect_id": connect_id,
        "cluster_fingerprint": after,
        "source_fingerprint": collector.source_fingerprint,
        "observed": evidence,
        "probe_status": probe_status,
        "operator_exclusivity_attestation_required": True,
        "training_started": False,
    }
    return report, settings


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--exclusive-confirmed", action="store_true")
    parser.add_argument("--output", type=Path,
                        default=ROOT / "scratch/entity-v2-baseline-attestation")
    args = parser.parse_args()
    if args.apply and not args.exclusive_confirmed:
        parser.error("--apply requires --exclusive-confirmed")
    settings_before = hashlib.sha256(SETTINGS_FILE.read_bytes()).hexdigest()
    report, settings = inspect_source()
    artifact = persist_json(args.output, "source-binding-evidence", report)
    if (report["observed"]["status"] != "observed_exclusive"
            or report["probe_status"] != "passed"):
        raise ValueError("Prometheus/Loki ownership proof is incomplete")
    status = "verified_read_only"
    if args.apply:
        if hashlib.sha256(SETTINGS_FILE.read_bytes()).hexdigest() != settings_before:
            raise ValueError("Settings changed during the source probe")
        connect_id = report["connect_id"]
        new_binding = TelemetrySourceBinding(
            source_fingerprint=report["source_fingerprint"],
            cluster_fingerprint=report["cluster_fingerprint"], exclusive=True,
        )
        existing = settings.telemetry.source_bindings.get(connect_id)
        if existing is not None and existing != new_binding:
            raise ValueError("Existing Connect source binding differs; review required")
        if existing is None:
            settings.telemetry.source_bindings[connect_id] = new_binding
            save_settings(settings)
            status = "binding_saved"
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
