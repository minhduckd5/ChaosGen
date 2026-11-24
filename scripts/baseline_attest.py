"""Capture one read-only Kubernetes baseline observation or reconcile its journal."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from chaosgen.advisor.target_inventory import KubernetesInventory
from chaosgen.config.infra_id import resolve_infra_id_from_settings
from chaosgen.config.settings import load_settings
from chaosgen.evaluation.baseline_attestation import (
    MUTATING_EVENTS,
    assess_kernel_network_rules,
    reconcile_observations,
    seal_observation,
)
from chaosgen.ingestion.telemetry_factory import build_telemetry_collector
from chaosgen.storage.atomic_io import ExclusiveFileLock, append_jsonl_line
from chaosgen.storage.audit import default_audit_path


# --- START MODIFICATION ---
# This sensor reads cluster state and local audit bytes; it never mutates Kubernetes.
DEFAULT_JOURNAL = ROOT / "scratch/entity-v2-baseline-attestation/observations.jsonl"
CHAOS_TYPES = (
    "networkchaos,podchaos,stresschaos,iochaos,timechaos,blockchaos,"
    "httpchaos,dnschaos,podnetworkchaos,podiochaos,podhttpchaos"
)
TRAFFIC_POLICY_ID = "online-boutique-frontend-log-traffic/3"
TRAFFIC_QUERY = (
    'sum(rate({namespace="default",pod=~"frontend-.*"} '
    '|~ "(?i)request complete" [5m]))'
)
MIN_TRAFFIC_PROXY_RATE = 0.1
MAX_TRAFFIC_SAMPLE_AGE_SECONDS = 120.0


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _journal_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        rows.append(json.loads(line))
    return rows


def _last_journal_row(path: Path) -> dict | None:
    if not path.exists() or path.stat().st_size == 0:
        return None
    with path.open("rb") as stream:
        size = stream.seek(0, 2)
        stream.seek(max(0, size - 64 * 1024))
        tail = stream.read()
    if not tail.endswith(b"\n"):
        raise ValueError("Baseline journal has a torn tail")
    lines = tail.splitlines()
    if not lines:
        return None
    return json.loads(lines[-1])


def _inventory_health(items: list[dict]) -> tuple[str, str, dict[str, str]]:
    deployments = [item for item in items if item.get("kind") == "Deployment"]
    pods = [item for item in items if item.get("kind") == "Pod"]
    by_name = {item["metadata"]["name"]: item for item in deployments}
    loadgenerator = by_name.get("loadgenerator")
    frontend = by_name.get("frontend")
    ready = bool(loadgenerator and frontend and pods)
    state = []
    for deployment in sorted(deployments, key=lambda item: item["metadata"]["name"]):
        spec, status = deployment.get("spec", {}), deployment.get("status", {})
        desired = spec.get("replicas", 1)
        if not isinstance(desired, int) or desired < 1 or status.get("readyReplicas", 0) != desired:
            ready = False
        state.append((deployment["metadata"]["name"], deployment["metadata"].get("uid"),
                      desired, spec.get("template", {})))
    pod_uids: dict[str, str] = {}
    for pod in sorted(pods, key=lambda item: item["metadata"]["name"]):
        metadata, status = pod.get("metadata", {}), pod.get("status", {})
        name = metadata.get("name", "")
        uid = metadata.get("uid", "")
        if not uid or status.get("phase") != "Running":
            ready = False
        containers = status.get("containerStatuses", [])
        if not containers or any(not container.get("ready") for container in containers):
            ready = False
        state.append((name, uid, [(container.get("name"), container.get("restartCount"))
                                  for container in containers]))
        pod_uids[name] = uid
    if not any(name.startswith("loadgenerator-") for name in pod_uids):
        ready = False
    return ("healthy" if ready else "unhealthy", _sha256(json.dumps(
        state, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode()), pod_uids)


# MODIFIED: Empty, reconciled PodNetworkChaos is recorded; any desired rule blocks baseline.
def _chaos_state(items: list[dict], pod_uids: dict[str, str]) -> tuple[str, str, int]:
    residual_empty = 0
    state = []
    status = "clear"
    for item in items:
        metadata, spec, observed = item.get("metadata", {}), item.get("spec", {}), item.get("status", {})
        kind = item.get("kind")
        owners = metadata.get("ownerReferences", [])
        owner_matches = any(
            owner.get("kind") == "Pod" and pod_uids.get(owner.get("name")) == owner.get("uid")
            for owner in owners
        )
        empty_reconciled = (kind == "PodNetworkChaos" and not spec and owner_matches
                            and observed.get("observedGeneration") == metadata.get("generation"))
        if empty_reconciled:
            residual_empty += 1
        else:
            status = "active_or_unverified_chaos_resource"
        state.append((kind, metadata.get("namespace"), metadata.get("name"),
                      metadata.get("uid"), metadata.get("generation"), spec,
                      observed.get("observedGeneration")))
    return status, _sha256(json.dumps(state, sort_keys=True, separators=(",", ":")).encode()), residual_empty


# MODIFIED: A fresh frontend completion log rate proves nonzero baseline traffic.
def _traffic_proxy(series: list, now: float) -> dict:
    samples = [sample for item in series for sample in item.samples
               if sample.timestamp <= now]
    latest = max(samples, key=lambda sample: sample.timestamp) if samples else None
    rate = latest.value if latest is not None else None
    age = now - latest.timestamp if latest is not None else None
    verified = (rate is not None and age is not None
                and 0 <= age <= MAX_TRAFFIC_SAMPLE_AGE_SECONDS
                and rate >= MIN_TRAFFIC_PROXY_RATE)
    return {"policy_id": TRAFFIC_POLICY_ID, "rate_lines_per_second": rate,
            "sample_age_seconds": age, "minimum_rate": MIN_TRAFFIC_PROXY_RATE,
            "maximum_age_seconds": MAX_TRAFFIC_SAMPLE_AGE_SECONDS,
            "future_aligned_samples": "ignored",
            "verified": verified}


# MODIFIED: Inspect the pod network namespace through its node's Chaos daemon.
def _kernel_rule_proofs(inventory: KubernetesInventory, chaos_items: list[dict],
                        workload_items: list[dict]) -> list[dict]:
    residuals = [item for item in chaos_items if item.get("kind") == "PodNetworkChaos"]
    if not residuals:
        return []
    daemon_items = inventory._get(["get", "pods", "--namespace", "chaos-mesh", "-o", "json"])["items"]
    daemons = {item.get("spec", {}).get("nodeName"): item["metadata"]["name"]
               for item in daemon_items if item.get("metadata", {}).get("name", "").startswith("chaos-daemon-")}
    pods = {item["metadata"]["name"]: item for item in workload_items
            if item.get("kind") == "Pod"}
    proofs = []
    for resource in residuals:
        owners = resource.get("metadata", {}).get("ownerReferences", [])
        owner = next((item for item in owners if item.get("kind") == "Pod"), {})
        pod = pods.get(owner.get("name"))
        uid = owner.get("uid", "")
        if (not pod or pod.get("metadata", {}).get("uid") != uid
                or not re.fullmatch(r"[a-f0-9-]{36}", uid)):
            proofs.append({"pod": owner.get("name"), "status": "owner_unverified"})
            continue
        daemon = daemons.get(pod.get("spec", {}).get("nodeName"))
        if not daemon:
            proofs.append({"pod": owner["name"], "status": "daemon_unavailable"})
            continue
        base = inventory.base + ["exec", "--namespace", "chaos-mesh", daemon, "--"]
        cgroup_uid = uid.replace("-", "_")
        find_pid = (
            'for path in /proc/[0-9]*/cgroup; do '
            f'if grep -Fq "pod{cgroup_uid}" "$path"; then '
            'pid=${path#/proc/}; printf "%s\\n" "${pid%/cgroup}"; break; fi; done'
        )
        try:
            found = subprocess.run(base + ["sh", "-c", find_pid], capture_output=True,
                                   text=True, timeout=30, check=True).stdout.strip()
            pid = found.splitlines()[0] if found else ""
            if not pid.isdigit():
                raise ValueError("No matching pod network namespace process")
            outputs = []
            for command in (["iptables-save"], ["ipset", "list", "-name"],
                            ["tc", "qdisc", "show"]):
                outputs.append(subprocess.run(
                    base + ["nsenter", "-t", pid, "-n", *command],
                    capture_output=True, text=True, timeout=30, check=True,
                ).stdout)
            result = assess_kernel_network_rules(*outputs)
            proofs.append({"pod": owner["name"], **result})
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError, IndexError):
            proofs.append({"pod": owner["name"], "status": "kernel_probe_failed"})
    return proofs


def _audit_watermark(previous: dict | None) -> tuple[dict, int]:
    path = default_audit_path()
    raw = path.read_bytes() if path.exists() else b""
    prior_size = (previous or {}).get("audit", {}).get("size", 0)
    valid_prefix = isinstance(prior_size, int) and 0 <= prior_size <= len(raw)
    prefix_sha = _sha256(raw[:prior_size]) if valid_prefix else None
    delta = raw[prior_size:] if valid_prefix else raw
    malformed = 0
    mutation_count = 0
    if previous and (not raw.endswith(b"\n") or (delta and not delta.startswith(b"{"))):
        malformed += 1
    if previous:
        for line in delta.splitlines():
            try:
                event = json.loads(line)
                if not isinstance(event, dict) or not event.get("event_type"):
                    raise ValueError("Invalid audit event")
                mutation_count += event["event_type"] in MUTATING_EVENTS
            except (ValueError, TypeError):
                malformed += 1
    return ({"exists": path.exists(), "size": len(raw), "sha256": _sha256(raw),
             "prefix_sha256": prefix_sha, "malformed_delta": malformed}, mutation_count)


def capture_once(journal: Path) -> dict:
    journal.parent.mkdir(parents=True, exist_ok=True)
    with ExclusiveFileLock(journal.with_name(journal.name + ".capture.lock")):
        previous = _last_journal_row(journal)
        settings = load_settings()
        profile = settings.connect.kubernetes
        connect_id = resolve_infra_id_from_settings(settings)
        inventory = KubernetesInventory(kubeconfig=profile.kubeconfig,
                                        context=profile.context, connect_id=connect_id)
        probe_started = time.time()
        cluster_before = inventory.fingerprint()
        data = inventory._get(["get", "deployments,pods", "--namespace", "default", "-o", "json"])
        health, inventory_hash, pod_uids = _inventory_health(data.get("items", []))
        chaos_rows = inventory._get(["get", CHAOS_TYPES, "--all-namespaces", "-o", "json"])
        chaos_status, chaos_hash, residual_empty = _chaos_state(chaos_rows.get("items", []), pod_uids)
        kernel_proofs = _kernel_rule_proofs(inventory, chaos_rows.get("items", []), data.get("items", []))
        if chaos_status != "clear":
            health = chaos_status
        if any(proof.get("status") != "clear" for proof in kernel_proofs):
            health = "kernel_network_unverified"
        inventory_hash = _sha256(f"{inventory_hash}|{chaos_hash}".encode())
        collector = build_telemetry_collector(settings)
        prometheus_rows = collector.prometheus.query(
            'kube_pod_info{namespace="default",pod=~"(frontend|loadgenerator)-.*"}'
        )
        prometheus_uids = {row.labels.get("pod"): row.labels.get("uid")
                           for row in prometheus_rows}
        monitored = {name: uid for name, uid in pod_uids.items()
                     if name.startswith(("frontend-", "loadgenerator-"))}
        prom_match = len(monitored) >= 2 and all(
            prometheus_uids.get(name) == uid for name, uid in monitored.items()
        )
        loki_pods, loki_error = collector.loki.label_values("pod")
        loki_match = loki_error is None and all(name in loki_pods for name in monitored)
        # MODIFIED: A newly visible cluster label invalidates the pinned source scope.
        prom_clusters, prom_cluster_error = collector.prometheus.label_values("cluster")
        loki_clusters, loki_cluster_error = collector.loki.label_values("cluster")
        bound_source = settings.telemetry.source_bindings.get(connect_id)
        expected_clusters = sorted(bound_source.cluster_labels) if bound_source else []
        cluster_labels_match = (
            prom_cluster_error is None and loki_cluster_error is None
            and bool(expected_clusters)
            and prom_clusters == expected_clusters and loki_clusters == expected_clusters
        )
        traffic_series = collector.loki.query_metric_range(
            TRAFFIC_QUERY, time.time() - 120, time.time(), "60s",
        )
        traffic = _traffic_proxy(traffic_series, time.time())
        cluster_after = inventory.fingerprint()
        if cluster_before != cluster_after:
            health = "unhealthy"
        if health == "healthy" and (not prom_match or not loki_match):
            health = "unverified_telemetry"
        if health == "healthy" and not traffic["verified"]:
            health = "unverified_traffic"
        try:
            final_binding = bool(collector.binding_probe()) if collector.binding_probe else False
        except (ValueError, OSError, RuntimeError, subprocess.SubprocessError):
            final_binding = False
        audit, mutation_count = _audit_watermark(previous)
        captured_at = time.time()
        if captured_at - probe_started > 60:
            health = "probe_too_slow"
        observation = seal_observation({
            "timestamp": captured_at,
            "previous_hash": previous["content_hash"] if previous else None,
            "connect_id": connect_id,
            "cluster_fingerprint": cluster_after,
            "source_fingerprint": collector.source_fingerprint,
            "source_binding_verified": bool(collector.source_binding_verified
                                            and final_binding and prom_match and loki_match
                                            and cluster_labels_match),
            "source_boundary": collector.boundary_proof,
            "observed_cluster_labels": {"prometheus": prom_clusters, "loki": loki_clusters},
            "health": health,
            "inventory_hash": inventory_hash,
            "chaos_status": chaos_status,
            "empty_reconciled_podnetworkchaos": residual_empty,
            "kernel_network_proofs": kernel_proofs,
            "prometheus_uid_match": prom_match,
            "loki_pod_match": loki_match,
            "traffic_proxy": traffic,
            "audit": audit,
            "mutation_event_count": mutation_count,
        })
        append_jsonl_line(journal, observation)
        return observation


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("capture", "reconcile"))
    parser.add_argument("--journal", type=Path, default=DEFAULT_JOURNAL)
    args = parser.parse_args()
    if args.mode == "capture":
        record = capture_once(args.journal)
        print(json.dumps({key: record[key] for key in (
            "timestamp", "connect_id", "source_binding_verified", "health",
            "prometheus_uid_match", "loki_pod_match", "mutation_event_count", "content_hash",
        )}, sort_keys=True))
    else:
        rows = _journal_rows(args.journal)
        if not rows:
            raise ValueError("No baseline observations")
        last = rows[-1]
        result = reconcile_observations(
            rows, connect_id=last["connect_id"],
            cluster_fingerprint=last["cluster_fingerprint"],
            source_fingerprint=last["source_fingerprint"],
        )
        print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
# --- END MODIFICATION ---
