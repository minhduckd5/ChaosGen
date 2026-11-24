"""Read-only baseline observations and fail-closed interval certification."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass

from chaosgen.evaluation.corpus_contract import Window


# --- START MODIFICATION ---
# Adjacent, intact observations are required before any interval is certified.
SCHEMA = "entity-baseline-attestation/1"
MUTATING_EVENTS = frozenset({
    "approved", "inject_started", "inject_finished", "rollback", "hatch_used",
    "orphan_sweep", "ssh_host_action",
})


@dataclass(frozen=True)
class AttestationPolicy:
    max_interval_seconds: float = 300.0

    def __post_init__(self) -> None:
        if not math.isfinite(self.max_interval_seconds) or self.max_interval_seconds <= 0:
            raise ValueError("Attestation interval must be finite and positive")


def _digest(payload: dict) -> str:
    return hashlib.sha256(json.dumps(
        payload, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")).hexdigest()


def seal_observation(payload: dict) -> dict:
    """Hash the exact captured evidence without claiming it is a signature."""
    record = {**payload, "schema": SCHEMA}
    record.pop("content_hash", None)
    return {**record, "content_hash": _digest(record)}


# MODIFIED: Pod matches prove observed scope, while ingress proof is a separate gate.
def assess_source_exclusivity(
    cluster_pods: dict[tuple[str, str], str],
    prometheus_pods: dict[tuple[str, str], str],
    loki_pod_names: set[str],
    *, required_pod_names: set[str],
) -> dict:
    cluster_names = {name for _, name in cluster_pods}
    matched = sum(cluster_pods.get(key) == uid for key, uid in prometheus_pods.items())
    loki_matched = len(loki_pod_names & cluster_names)
    report = {
        "cluster_pods": len(cluster_pods),
        "prometheus_pods": len(prometheus_pods),
        "prometheus_uid_matches": matched,
        "loki_pod_labels": len(loki_pod_names),
        "loki_name_matches": loki_matched,
        "required_pods": len(required_pod_names),
        "required_pods_visible": sum(
            name in loki_pod_names and any(
                key[1] == name and cluster_pods.get(key) == uid
                for key, uid in prometheus_pods.items()
            ) for name in required_pod_names
        ),
        "status": "observed_pod_scope" if (
            cluster_pods and prometheus_pods and loki_pod_names and required_pod_names
            and matched == len(prometheus_pods)
            and loki_matched == len(loki_pod_names)
            and all(name in loki_pod_names and any(
                key[1] == name and cluster_pods.get(key) == uid
                for key, uid in prometheus_pods.items()
            ) for name in required_pod_names)
        ) else "blocked",
    }
    return {**report, "content_hash": _digest(report)}


# MODIFIED: The residual PodNetworkChaos requires a read-only namespace rule check.
def assess_kernel_network_rules(
    iptables_save: str, ipset_names: str, tc_qdisc: str,
) -> dict:
    iptables_rules = [line for line in iptables_save.splitlines()
                      if line.startswith("-A CHAOS-")]
    ipsets = [line.strip() for line in ipset_names.splitlines() if line.strip()]
    qdisc_rules = [line for line in tc_qdisc.splitlines()
                   if line.startswith("qdisc ") and not any(
                       line.startswith(f"qdisc {normal} ")
                       for normal in ("noqueue", "pfifo_fast", "fq_codel")
                   )]
    report = {
        "policy_id": "chaos-mesh-pod-network-kernel/1",
        "chaos_iptables_rule_count": len(iptables_rules),
        "ipset_count": len(ipsets),
        "unexpected_qdisc_count": len(qdisc_rules),
        "status": "clear" if (
            iptables_save.strip() and tc_qdisc.strip()
            and not iptables_rules and not ipsets and not qdisc_rules
        ) else "unverified_or_active",
        "iptables_sha256": hashlib.sha256(iptables_save.encode()).hexdigest(),
        "ipset_sha256": hashlib.sha256(ipset_names.encode()).hexdigest(),
        "tc_sha256": hashlib.sha256(tc_qdisc.encode()).hexdigest(),
    }
    return {**report, "content_hash": _digest(report)}


def _verified(record: dict) -> bool:
    body = {key: value for key, value in record.items() if key != "content_hash"}
    return (record.get("schema") == SCHEMA
            and isinstance(record.get("content_hash"), str)
            and record["content_hash"] == _digest(body))


def reconcile_observations(
    observations: list[dict], *, connect_id: str, cluster_fingerprint: str,
    source_fingerprint: str, policy: AttestationPolicy = AttestationPolicy(),
) -> dict:
    """Return intervals only where the audit chain, source and health all hold."""
    if not all((connect_id, cluster_fingerprint, source_fingerprint)):
        raise ValueError("Expected source identity is required")
    if any(not _verified(record) for record in observations):
        raise ValueError("Baseline attestation contains an invalid content hash or schema")
    if observations and observations[0].get("previous_hash") is not None:
        raise ValueError("Baseline attestation journal must begin at its genesis record")
    audit_coverage: list[Window] = []
    healthy_windows: list[Window] = []
    mutation_windows: list[Window] = []
    intervals: list[dict] = []
    for previous, current in zip(observations, observations[1:]):
        start, end = previous.get("timestamp"), current.get("timestamp")
        if not isinstance(start, (int, float)) or not isinstance(end, (int, float)):
            raise ValueError("Attestation timestamps must be numeric")
        if not math.isfinite(start) or not math.isfinite(end) or end <= start:
            raise ValueError("Attestation timestamps must increase")
        window = Window(start, end)
        reasons = []
        if end - start > policy.max_interval_seconds:
            reasons.append("observation_gap")
        if current.get("previous_hash") != previous["content_hash"]:
            reasons.append("attestation_chain_broken")
        for record in (previous, current):
            if (record.get("connect_id") != connect_id
                    or record.get("cluster_fingerprint") != cluster_fingerprint
                    or record.get("source_fingerprint") != source_fingerprint):
                reasons.append("source_identity_mismatch")
            if record.get("source_binding_verified") is not True:
                reasons.append("source_binding_unverified")
            boundary = record.get("source_boundary")
            if (not isinstance(boundary, dict) or boundary.get("status") != "verified"
                    or not isinstance(boundary.get("boundary_fingerprint"), str)
                    or not boundary.get("manifest_hash")):
                reasons.append("source_boundary_unverified")
        prior_boundary = previous.get("source_boundary") or {}
        next_boundary = current.get("source_boundary") or {}
        if (prior_boundary.get("boundary_fingerprint")
                != next_boundary.get("boundary_fingerprint")
                or prior_boundary.get("manifest_hash") != next_boundary.get("manifest_hash")):
            reasons.append("source_boundary_drift")
        prior_audit = previous.get("audit") or {}
        next_audit = current.get("audit") or {}
        prior_size, next_size = prior_audit.get("size"), next_audit.get("size")
        if (prior_audit.get("exists") is not True or next_audit.get("exists") is not True
                or not isinstance(prior_size, int) or not isinstance(next_size, int)
                or prior_size < 0 or next_size < prior_size
                or next_audit.get("prefix_sha256") != prior_audit.get("sha256")
                or next_audit.get("malformed_delta", 1) != 0):
            reasons.append("audit_watermark_unverified")
        else:
            audit_coverage.append(window)
        if (previous.get("health") != "healthy" or current.get("health") != "healthy"
                or previous.get("inventory_hash") != current.get("inventory_hash")):
            reasons.append("workload_health_or_rollout_changed")
        mutation_count = current.get("mutation_event_count")
        if not isinstance(mutation_count, int) or mutation_count < 0:
            reasons.append("mutation_event_count_invalid")
        elif mutation_count != 0:
            reasons.append("chaos_or_operator_event")
            mutation_windows.append(window)
        if not reasons:
            healthy_windows.append(window)
        intervals.append({"start": start, "end": end, "reasons": sorted(set(reasons))})
    result = {
        "schema": "entity-baseline-attestation-reconcile/1",
        "policy": {"max_interval_seconds": policy.max_interval_seconds},
        "intervals": intervals,
        "audit_coverage": [{"start": w.start, "end": w.end} for w in audit_coverage],
        "healthy_windows": [{"start": w.start, "end": w.end} for w in healthy_windows],
        "mutation_windows": [{"start": w.start, "end": w.end} for w in mutation_windows],
    }
    return {**result, "content_hash": _digest(result)}
# --- END MODIFICATION ---
