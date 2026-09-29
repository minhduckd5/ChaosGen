"""Safety gates for read-only baseline attestation windows."""

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json

import pytest

from chaosgen.evaluation.baseline_attestation import (
    assess_kernel_network_rules,
    assess_source_exclusivity,
    reconcile_observations,
    seal_observation,
)
from scripts.prepare_entity_corpus import audit_live
from scripts.baseline_attest import _chaos_state
from scripts.baseline_attest import _traffic_proxy
from chaosgen.schemas.telemetry import MetricSample, TimeSeries


CONNECT = "connect-kubernetes:baseline"
CLUSTER = "a" * 64
SOURCE = "b" * 64
BOUNDARY = "c" * 64
BOUNDARY_PROOF = {"status": "verified", "boundary_fingerprint": BOUNDARY,
                  "manifest_hash": "d" * 64}


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _pair(*, second_time=160, audit_after=b"first\n", binding=True,
          health="healthy", inventory_hash="inventory-1", mutation_count=0):
    first = seal_observation({
        "timestamp": 100, "previous_hash": None, "connect_id": CONNECT,
        "cluster_fingerprint": CLUSTER, "source_fingerprint": SOURCE,
        "source_binding_verified": True, "health": "healthy",
        "source_boundary": BOUNDARY_PROOF,
        "inventory_hash": "inventory-1", "mutation_event_count": 0,
        "audit": {"exists": True, "size": 6, "sha256": _sha(b"first\n"),
                  "prefix_sha256": None, "malformed_delta": 0},
    })
    second = seal_observation({
        "timestamp": second_time, "previous_hash": first["content_hash"],
        "connect_id": CONNECT, "cluster_fingerprint": CLUSTER,
        "source_fingerprint": SOURCE, "source_binding_verified": binding,
        "source_boundary": BOUNDARY_PROOF,
        "health": health, "inventory_hash": inventory_hash,
        "mutation_event_count": mutation_count,
        "audit": {"exists": True, "size": len(audit_after), "sha256": _sha(audit_after),
                  "prefix_sha256": _sha(audit_after[:6]), "malformed_delta": 0},
    })
    return [first, second]


def _reconcile(rows):
    return reconcile_observations(rows, connect_id=CONNECT,
                                  cluster_fingerprint=CLUSTER,
                                  source_fingerprint=SOURCE)


def test_clean_contiguous_observations_certify_only_the_observed_interval():
    result = _reconcile(_pair())
    assert result["audit_coverage"] == [{"start": 100, "end": 160}]
    assert result["healthy_windows"] == [{"start": 100, "end": 160}]
    assert result["mutation_windows"] == []


def test_source_exclusivity_requires_uid_and_log_pod_matches():
    cluster = {("default", "frontend-1"): "uid-1", ("default", "loadgenerator-1"): "uid-2"}
    prometheus = dict(cluster)
    loki = {"frontend-1", "loadgenerator-1"}
    accepted = assess_source_exclusivity(
        cluster, prometheus, loki, required_pod_names=set(loki),
    )
    assert accepted["status"] == "observed_pod_scope"
    assert assess_source_exclusivity(
        cluster, {**prometheus, ("other", "pod"): "uid-3"}, loki,
        required_pod_names=set(loki),
    )["status"] == "blocked"
    assert assess_source_exclusivity(
        cluster, prometheus, {"frontend-1"}, required_pod_names=set(loki),
    )["status"] == "blocked"


def test_chaos_resource_probe_allows_only_empty_reconciled_pod_object():
    empty = {"kind": "PodNetworkChaos", "metadata": {
        "namespace": "default", "name": "cartservice-1", "uid": "cr-1", "generation": 3,
        "ownerReferences": [{"kind": "Pod", "name": "cartservice-1", "uid": "pod-1"}],
    }, "spec": {}, "status": {"observedGeneration": 3}}
    assert _chaos_state([empty], {"cartservice-1": "pod-1"})[0] == "clear"
    active = deepcopy(empty)
    active["spec"] = {"tcs": [{"source": "networkchaos/default/fault"}]}
    assert _chaos_state([active], {"cartservice-1": "pod-1"})[0] == "active_or_unverified_chaos_resource"


def test_kernel_namespace_probe_blocks_residual_rules():
    base = "*filter\n:CHAOS-INPUT - [0:0]\n-A INPUT -j CHAOS-INPUT\nCOMMIT\n"
    assert assess_kernel_network_rules(base, "", "qdisc noqueue 0: dev eth0 root\n")["status"] == "clear"
    assert assess_kernel_network_rules(
        base + "-A CHAOS-INPUT -j DROP\n", "", "qdisc noqueue 0: dev eth0 root\n",
    )["status"] == "unverified_or_active"
    assert assess_kernel_network_rules(
        base, "chaos-ipset\n", "qdisc noqueue 0: dev eth0 root\n",
    )["status"] == "unverified_or_active"
    assert assess_kernel_network_rules(
        base, "", "qdisc netem 1: dev eth0 root delay 100ms\n",
    )["status"] == "unverified_or_active"


def test_traffic_proxy_requires_recent_nonzero_frontend_completions():
    series = [TimeSeries(metric_name="frontend_completion_logs", samples=[
        MetricSample(timestamp=100, value=1.2),
    ])]
    assert _traffic_proxy(series, 160)["verified"] is True
    series[0].samples.append(MetricSample(timestamp=180, value=0))
    assert _traffic_proxy(series, 160)["verified"] is True
    assert _traffic_proxy(series, 90)["verified"] is False
    assert _traffic_proxy(series, 60)["verified"] is False
    assert _traffic_proxy(series, 240)["verified"] is False
    assert _traffic_proxy([], 160)["verified"] is False
    series[0].samples[0].value = 0
    assert _traffic_proxy(series, 160)["verified"] is False


@pytest.mark.parametrize("change,reason", [
    ({"second_time": 500}, "observation_gap"),
    ({"audit_after": b"other\n"}, "audit_watermark_unverified"),
    ({"binding": False}, "source_binding_unverified"),
    ({"health": "unhealthy"}, "workload_health_or_rollout_changed"),
    ({"inventory_hash": "deployed-again"}, "workload_health_or_rollout_changed"),
    ({"mutation_count": 1}, "chaos_or_operator_event"),
])
def test_missing_proof_or_mutation_quarantines_interval(change, reason):
    result = _reconcile(_pair(**change))
    assert reason in result["intervals"][0]["reasons"]
    assert result["healthy_windows"] == []


def test_tampered_observation_fails_the_entire_journal():
    rows = _pair()
    rows[1] = deepcopy(rows[1])
    rows[1]["source_binding_verified"] = False
    with pytest.raises(ValueError, match="invalid content hash"):
        _reconcile(rows)


def test_live_audit_accepts_only_source_bound_quality_checked_attested_segment(
    tmp_path, monkeypatch,
):
    audit_path = tmp_path / "audit.jsonl"
    audit_path.write_bytes(b"first\n")
    monkeypatch.setattr("chaosgen.storage.audit.default_audit_path", lambda: audit_path)
    journal = tmp_path / "attestations.jsonl"
    journal.write_text("".join(json.dumps(row) + "\n" for row in _pair()), encoding="utf-8")
    manifest = {
        "requested_start": datetime.fromtimestamp(110, timezone.utc).isoformat(),
        "requested_end": datetime.fromtimestamp(150, timezone.utc).isoformat(),
        "connect_id": CONNECT, "cluster_fingerprint": CLUSTER,
        "source_fingerprint": SOURCE, "source_binding_verified": True,
        "quality": {"passed": True},
        "boundary_policy": {"policy_id": "test-boundary", "dependency_horizon_seconds": 0,
                            "settling_seconds": 0},
        "entity_feature_contract": {"dependency_horizon_seconds": 0},
    }
    raw_path = tmp_path / "raw.json"
    raw_path.write_text("{}", encoding="utf-8")
    manifest["raw_path"] = str(raw_path)
    manifest["raw_sha256"] = hashlib.sha256(raw_path.read_bytes()).hexdigest()
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")

    accepted_path = audit_live(path, tmp_path / "accepted", attestations_path=journal)["manifest"]
    accepted = json.loads(open(accepted_path, encoding="utf-8").read())
    assert accepted["baseline"]["accepted_seconds"] == 40
    assert accepted["split_status"] == "segmented_evidence_only"

    manifest["source_binding_verified"] = False
    path.write_text(json.dumps(manifest), encoding="utf-8")
    blocked_path = audit_live(path, tmp_path / "blocked", attestations_path=journal)["manifest"]
    blocked = json.loads(open(blocked_path, encoding="utf-8").read())
    assert blocked["baseline"]["accepted_seconds"] == 0
    assert blocked["split_status"] == "blocked_no_certified_baseline"

    manifest["source_binding_verified"] = True
    path.write_text(json.dumps(manifest), encoding="utf-8")
    late_event = {"timestamp": datetime.fromtimestamp(120, timezone.utc).isoformat(),
                  "event_type": "inject_started"}
    audit_path.write_bytes(b"first\n" + (json.dumps(late_event) + "\n").encode())
    late_path = audit_live(path, tmp_path / "late", attestations_path=journal)["manifest"]
    late = json.loads(open(late_path, encoding="utf-8").read())
    assert late["baseline"]["accepted_seconds"] == 0
