"""Pinned read-only proof for the single-cluster baseline telemetry boundary."""

from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from chaosgen.advisor.target_inventory import KubernetesInventory
from chaosgen.config.infra_id import resolve_infra_id_from_settings
from chaosgen.config.settings import ChaosGenSettings
from chaosgen.storage.atomic_io import replace_with_retry


# --- START MODIFICATION ---
# The VM proof pins effective ingress, local producers, and configuration hashes.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
MANIFEST_PATH = (
    PROJECT_ROOT / "scratch/entity-v2-baseline-attestation/vm-boundary-manifest.json"
)
VM_HOST = "vagrant@10.50.1.220"
VM_PROBE = "/usr/local/sbin/chaosgen-baseline-vm-probe"
NODE_IPS = frozenset({"10.50.1.210", "10.50.1.211", "10.50.1.212"})
EXPECTED_PORTS = {
    "obs-prometheus": {"9090/tcp": ["10.50.1.220:9090"]},
    "obs-loki": {"3100/tcp": ["10.50.1.220:3100"]},
    "obs-otel-collector": {
        "4317/tcp": ["10.50.1.220:4317"],
        "4318/tcp": ["10.50.1.220:4318"],
    },
    "obs-tempo": {"4317/tcp": ["10.50.1.220:4319"]},
}
CONFIG_NAMES = frozenset({
    "compose", "collector", "prometheus", "recording_rules",
    "loki", "promtail", "tempo",
})
EXPECTED_SCRAPE_TARGETS = [
    "10.50.1.210:30081", "10.50.1.210:6443", "10.50.1.210:9100",
    "10.50.1.211:9100", "10.50.1.212:9100", "alertmanager:9093",
    "http://10.50.1.210:30080/", "http://10.50.1.211:30080/",
    "http://10.50.1.212:30080/", "localhost:9090",
    "node-exporter:9100", "otel-collector:8888", "otel-collector:8889",
]


def _digest(value: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")).hexdigest()


def _node_ips(settings: ChaosGenSettings) -> list[str]:
    profile = settings.connect.kubernetes
    inventory = KubernetesInventory(
        kubeconfig=profile.kubeconfig,
        context=profile.context,
        connect_id=resolve_infra_id_from_settings(settings),
    )
    nodes = inventory._get(["get", "nodes", "-o", "json"]).get("items", [])
    if not nodes:
        raise ValueError("Kubernetes node inventory is empty")
    addresses = [
        address.get("address")
        for node in nodes
        for address in node.get("status", {}).get("addresses", [])
        if address.get("type") == "InternalIP"
    ]
    if len(addresses) != len(nodes) or any(not value for value in addresses):
        raise ValueError("Every Kubernetes node must have one InternalIP")
    return sorted(addresses)


def _remote_snapshot() -> dict[str, Any]:
    result = subprocess.run(
        [
            "ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
            "-o", "ConnectTimeout=6", VM_HOST, "python3", VM_PROBE,
        ],
        capture_output=True, text=True, timeout=22, check=True,
    )
    report = json.loads(result.stdout)
    if not isinstance(report, dict) or report.get("schema") != "entity-baseline-vm-boundary/1":
        raise ValueError("VM boundary probe returned an invalid schema")
    return report


def assess_boundary(snapshot: dict[str, Any], node_ips: list[str]) -> dict[str, Any]:
    reasons: list[str] = []
    if set(node_ips) != NODE_IPS or len(node_ips) != len(NODE_IPS):
        reasons.append("kubernetes_node_ips_changed")
    if snapshot.get("scrape_ipv4") != sorted(NODE_IPS):
        reasons.append("prometheus_scrape_scope_changed")
    if snapshot.get("prometheus_scrape_targets") != EXPECTED_SCRAPE_TARGETS:
        reasons.append("prometheus_scrape_targets_changed")
    if snapshot.get("published_ports") != EXPECTED_PORTS:
        reasons.append("published_port_scope_changed")
    if snapshot.get("guard_active") is not True or snapshot.get("guard_service_active") is not True:
        reasons.append("ingress_guard_inactive")
    if snapshot.get("otel_cluster_actions") != ["insert"]:
        reasons.append("collector_rewrites_cluster_identity")
    if snapshot.get("loki_auth_enabled") is not False:
        reasons.append("loki_auth_policy_changed")
    if snapshot.get("vm_promtail_has_namespace_label") is not False:
        reasons.append("vm_logs_overlap_kubernetes_namespace")
    if snapshot.get("tempo_remote_write_urls") != [
        "http://prometheus:9090/api/v1/write"
    ] or snapshot.get("prometheus_remote_write_receiver") is not True:
        reasons.append("tempo_remote_write_scope_changed")
    config_hashes = snapshot.get("config_sha256")
    if (not isinstance(config_hashes, dict) or set(config_hashes) != CONFIG_NAMES
            or any(not isinstance(value, str) or len(value) != 64
                   for value in config_hashes.values())):
        reasons.append("config_hashes_incomplete")
    if any(not isinstance(snapshot.get(key), str) or len(snapshot[key]) != 64
           for key in ("guard_sha256", "probe_sha256")):
        reasons.append("boundary_program_hashes_incomplete")
    stable = {
        "schema": snapshot.get("schema"),
        "config_sha256": config_hashes,
        "guard_sha256": snapshot.get("guard_sha256"),
        "probe_sha256": snapshot.get("probe_sha256"),
        "published_ports": snapshot.get("published_ports"),
        "prometheus_scrape_targets": snapshot.get("prometheus_scrape_targets"),
        "scrape_ipv4": snapshot.get("scrape_ipv4"),
        "otel_cluster_actions": snapshot.get("otel_cluster_actions"),
        "loki_auth_enabled": snapshot.get("loki_auth_enabled"),
        "vm_promtail_has_namespace_label": snapshot.get("vm_promtail_has_namespace_label"),
        "tempo_remote_write_urls": snapshot.get("tempo_remote_write_urls"),
        "prometheus_remote_write_receiver": snapshot.get("prometheus_remote_write_receiver"),
        "node_ips": node_ips,
    }
    return {
        "status": "verified" if not reasons else "blocked",
        "reasons": reasons,
        "boundary_fingerprint": _digest(stable),
        "guard_active": snapshot.get("guard_active") is True,
        "guard_service_active": snapshot.get("guard_service_active") is True,
        "node_ips": node_ips,
        "config_sha256": config_hashes,
    }


def probe_boundary(settings: ChaosGenSettings) -> dict[str, Any]:
    try:
        return assess_boundary(_remote_snapshot(), _node_ips(settings))
    except (OSError, ValueError, json.JSONDecodeError, subprocess.SubprocessError) as exc:
        return {"status": "blocked", "reasons": [type(exc).__name__],
                "boundary_fingerprint": None}


def _manifest_body(settings: ChaosGenSettings, report: dict[str, Any]) -> dict[str, Any]:
    profile = settings.connect.kubernetes
    inventory = KubernetesInventory(
        kubeconfig=profile.kubeconfig,
        context=profile.context,
        connect_id=resolve_infra_id_from_settings(settings),
    )
    return {
        "schema": "entity-baseline-vm-boundary-manifest/1",
        "connect_id": resolve_infra_id_from_settings(settings),
        "cluster_fingerprint": inventory.fingerprint(),
        "boundary_fingerprint": report["boundary_fingerprint"],
        "config_sha256": report["config_sha256"],
        "node_ips": report["node_ips"],
    }


def freeze_boundary(settings: ChaosGenSettings, path: Path = MANIFEST_PATH) -> dict[str, Any]:
    report = probe_boundary(settings)
    if report["status"] != "verified":
        raise ValueError(f"VM boundary cannot be pinned: {report['reasons']}")
    body = _manifest_body(settings, report)
    manifest = {**body, "content_hash": _digest(body)}
    if path.exists():
        existing = json.loads(path.read_text(encoding="utf-8"))
        if existing != manifest:
            raise ValueError("Existing VM boundary manifest differs; manual review required")
        return existing
    _write_manifest(path, manifest)
    return manifest


def _write_manifest(path: Path, manifest: dict[str, Any]) -> None:
    # MODIFIED: Atomic replace prevents a torn manifest from certifying a segment.
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent,
        prefix=path.name + ".", suffix=".tmp", delete=False,
    ) as handle:
        json.dump(manifest, handle, sort_keys=True, separators=(",", ":"))
        pending = Path(handle.name)
    replace_with_retry(pending, path)


def repin_boundary(
    settings: ChaosGenSettings, expected_previous_hash: str,
    path: Path = MANIFEST_PATH,
) -> dict[str, Any]:
    """Archive one reviewed boundary revision before pinning its successor."""
    previous = json.loads(path.read_text(encoding="utf-8"))
    previous_body = {key: value for key, value in previous.items() if key != "content_hash"}
    if (previous.get("content_hash") != expected_previous_hash
            or _digest(previous_body) != expected_previous_hash):
        raise ValueError("Previous boundary manifest changed or is corrupt")
    report = probe_boundary(settings)
    if report["status"] != "verified":
        raise ValueError(f"New VM boundary cannot be pinned: {report['reasons']}")
    body = _manifest_body(settings, report)
    successor = {**body, "content_hash": _digest(body)}
    if successor == previous:
        return previous
    archive = path.with_name(f"{path.stem}-{expected_previous_hash}.json")
    if archive.exists():
        if json.loads(archive.read_text(encoding="utf-8")) != previous:
            raise ValueError("Archived boundary revision differs")
    else:
        _write_manifest(archive, previous)
    _write_manifest(path, successor)
    return successor


def verify_boundary(
    settings: ChaosGenSettings, path: Path = MANIFEST_PATH,
) -> dict[str, Any]:
    report = probe_boundary(settings)
    if report["status"] != "verified":
        return report
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
        body = {key: value for key, value in manifest.items() if key != "content_hash"}
        if manifest.get("content_hash") != _digest(body):
            raise ValueError("Boundary manifest content hash changed")
        expected = _manifest_body(settings, report)
        if body != expected:
            raise ValueError("Live VM or cluster boundary differs from pinned manifest")
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        return {**report, "status": "blocked", "reasons": [type(exc).__name__]}
    return {**report, "manifest_hash": manifest["content_hash"]}
# --- END MODIFICATION ---
