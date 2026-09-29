"""Fail-closed checks for the pinned single-cluster observability VM."""

from copy import deepcopy

from chaosgen.config.settings import TelemetrySourceBinding
from chaosgen.evaluation.source_boundary import (
    CONFIG_NAMES,
    EXPECTED_PORTS,
    EXPECTED_SCRAPE_TARGETS,
    NODE_IPS,
    assess_boundary,
)


# --- START MODIFICATION ---
# A matching pod inventory alone cannot accept an open or drifting source.
def _snapshot() -> dict:
    return {
        "schema": "entity-baseline-vm-boundary/1",
        "config_sha256": {name: "a" * 64 for name in CONFIG_NAMES},
        "guard_sha256": "b" * 64,
        "probe_sha256": "c" * 64,
        "guard_active": True,
        "guard_service_active": True,
        "published_ports": deepcopy(EXPECTED_PORTS),
        "prometheus_scrape_targets": list(EXPECTED_SCRAPE_TARGETS),
        "scrape_ipv4": sorted(NODE_IPS),
        "prometheus_remote_write_receiver": True,
        "otel_cluster_actions": ["insert"],
        "loki_auth_enabled": False,
        "vm_promtail_has_namespace_label": False,
        "tempo_remote_write_urls": ["http://prometheus:9090/api/v1/write"],
    }


def test_pinned_boundary_accepts_only_the_expected_ingress():
    accepted = assess_boundary(_snapshot(), sorted(NODE_IPS))
    assert accepted["status"] == "verified"
    assert len(accepted["boundary_fingerprint"]) == 64


def test_open_ipv6_port_or_missing_guard_blocks_boundary():
    snapshot = _snapshot()
    snapshot["published_ports"]["obs-loki"]["3100/tcp"].append(":::3100")
    snapshot["guard_active"] = False
    result = assess_boundary(snapshot, sorted(NODE_IPS))
    assert result["status"] == "blocked"
    assert "published_port_scope_changed" in result["reasons"]
    assert "ingress_guard_inactive" in result["reasons"]


def test_new_scrape_target_or_cluster_label_overwrite_blocks_boundary():
    snapshot = _snapshot()
    snapshot["prometheus_scrape_targets"].append("10.50.2.9:9100")
    snapshot["otel_cluster_actions"] = ["upsert"]
    result = assess_boundary(snapshot, sorted(NODE_IPS))
    assert "prometheus_scrape_targets_changed" in result["reasons"]
    assert "collector_rewrites_cluster_identity" in result["reasons"]


def test_node_inventory_drift_blocks_even_when_vm_config_is_unchanged():
    result = assess_boundary(_snapshot(), ["10.50.1.210", "10.50.1.211", "10.50.1.99"])
    assert result["status"] == "blocked"
    assert "kubernetes_node_ips_changed" in result["reasons"]


def test_historical_source_binding_loads_without_boundary_pin():
    # MODIFIED: Existing settings remain readable while verification stays fail-closed.
    binding = TelemetrySourceBinding(
        source_fingerprint="a" * 64, cluster_fingerprint="b" * 64,
        exclusive=True,
    )
    assert binding.boundary_fingerprint is None
# --- END MODIFICATION ---
