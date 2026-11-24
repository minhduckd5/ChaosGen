"""Resumable, source-bound native counters/log signals in pinned CLEAN intervals."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from bind_baseline_source import inspect_source

from scripts.extract_clean_live import save, sha

# --- START MODIFICATION ---
# Immutable rules precede collection. Counter reset intervals stay missing.
ERROR_REGEX = "(?i)error|fatal|panic|critical"
CONTAINER_METRICS = "container_cpu_usage_seconds_total|container_memory_working_set_bytes|container_fs_reads_bytes_total|container_fs_writes_bytes_total"
NETWORK_METRICS = "container_network_receive_bytes_total|container_network_transmit_bytes_total"
QUERIES = {
    "container_raw": ('prometheus', '{__name__=~"' + CONTAINER_METRICS + '",namespace="default",container!="",container!="POD"}'),
    "network_raw": ('prometheus', '{__name__=~"' + NETWORK_METRICS + '",namespace="default",pod!="",interface!="lo"}'),
    "capacity_raw": ('prometheus', '{__name__=~"kube_pod_container_resource_requests|kube_pod_container_resource_limits",namespace="default",resource=~"cpu|memory"}'),
    "ownership_raw": ('prometheus', '{__name__=~"kube_pod_info|kube_pod_owner|kube_replicaset_owner|kube_replicaset_created|kube_deployment_created",namespace="default"}'),
    "log_volume": ('loki', 'sum by (app) (rate({namespace="default",app=~"adservice|cartservice|checkoutservice|currencyservice|emailservice|frontend|loadgenerator|paymentservice|productcatalogservice|recommendationservice|redis-cart|shippingservice"}[60s]))'),
    "log_error_rate": ('loki', 'sum by (app) (rate({namespace="default",app=~"adservice|cartservice|checkoutservice|currencyservice|emailservice|frontend|loadgenerator|paymentservice|productcatalogservice|recommendationservice|redis-cart|shippingservice"} |~ "' + ERROR_REGEX + '" [60s]))'),
}


def canonical(payload: dict) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def counter_delta(previous: float | None, current: float | None, elapsed: float) -> float | None:
    if (previous is None or current is None or not math.isfinite(previous) or not math.isfinite(current)
            or previous < 0 or current < previous or abs(elapsed - 60) > .001):
        return None
    return (current - previous) / elapsed


def resolve_log_error(error: float | None, volume: float | None, queries_succeeded: bool) -> float | None:
    if not queries_succeeded or volume is None or not math.isfinite(volume) or volume <= 0:
        return None
    if error is None:
        return 0.0
    return error if math.isfinite(error) and error >= 0 else None


def inventory() -> dict:
    raw = subprocess.run(["kubectl", "--context", "default", "-n", "default", "get",
                          "pods,replicasets,deployments,services", "-o", "json"], check=True,
                         capture_output=True, timeout=25).stdout
    return {"items": [{"kind": item["kind"], "name": item["metadata"]["name"],
                       "uid": item["metadata"]["uid"], "created_at": item["metadata"]["creationTimestamp"],
                       "namespace": item["metadata"]["namespace"], "owners": item["metadata"].get("ownerReferences", []),
                       "selector": item.get("spec", {}).get("selector", {})}
                      for item in json.loads(raw)["items"]]}


def proof(expected: dict, output: Path) -> tuple[dict, Path]:
    report, _ = inspect_source()
    if report.get("probe_status") != "passed" or report["observed"].get("status") != "observed_pod_scope":
        raise ValueError("Source proof failed")
    if any(report[k] != expected[k] for k in ("connect_id", "cluster_fingerprint", "source_fingerprint")):
        raise ValueError("Pinned source identity drift")
    report["observed_at"] = datetime.now(timezone.utc).isoformat()
    report["workload_inventory"] = inventory()
    return report, save(output, "source-proof", report)


def pull(output: Path, extraction_path: Path) -> dict:
    if sha(extraction_path) != extraction_path.stem.rsplit("-", 1)[-1]:
        raise ValueError("Pinned extraction hash mismatch")
    extraction = json.loads(extraction_path.read_bytes())
    original = Path(extraction["inputs"]["manifest"]["path"])
    if sha(original) != extraction["inputs"]["manifest"]["sha256"]:
        raise ValueError("Original manifest hash mismatch")
    manifest = json.loads(original.read_bytes())
    output.mkdir(parents=True, exist_ok=True)
    rules = {"schema": "clean-native-mapping-rules/1", "date": "2026-10-07",
             "extraction_sha256": sha(extraction_path), "queries": QUERIES,
             "cadence_seconds": 60, "feature_schema_change": False,
             "container_selection": "named containers only; exclude empty/POD; CPU total only, never sum per-CPU with total",
             "network_selection": "pod sandbox eth0/non-loopback; pod/namespace/node/interface identity retained; no named-container requirement",
             "duplicate_series": "same runtime identity at same slot must agree; disagreeing copies remain ambiguous, never summed",
             "counter_rule": "same full runtime series, two adjacent 60s observations in same CLEAN interval; negative/reset/gap => null; no extrapolation",
             "aggregation_order": "per-runtime counter delta before summing named containers; do not join different runtime IDs across restarts",
             "capacity": "collect CPU cores and memory byte requests/limits; zero/missing denominator => missing. Entity v2 has no globally fixed saturation unit; mapping must specify one before fit",
             "ownership": "historical pod uid/owner -> ReplicaSet -> Deployment labels + current UID/creation/owner chain stable before/after; ambiguity => no logical entity join",
             "log_contract": {"regex": ERROR_REGEX, "window_seconds": 60,
                 "absent_error": "zero only with successful same-slot, same-app volume query >0; otherwise null",
                 "scope": "observed Loki stream keyword rate, not certified request error ratio or loss-free logging"},
             "window_selection": "only 71 existing CLEAN intervals, half-open; no prefix extension or verdict changes",
             "upstream_log_support": "first 60s has upstream support outside segment; retain raw but not assert feature eligibility",
             "training_started": False}
    rules_path = save(output, "mapping-rules", rules)
    freeze_path = output / "rules-frozen-before-pull.json"
    if freeze_path.exists():
        frozen = json.loads(freeze_path.read_bytes())
        if frozen["rules_sha256"] != sha(rules_path):
            raise ValueError("Previously frozen rules differ")
    else:
        freeze_path.write_bytes(canonical({"rules_sha256": sha(rules_path),
             "recorded_at": datetime.now(timezone.utc).isoformat(), "state": "before_native_pull"}))
    before, before_path = proof(manifest, output)
    cache = output / "responses"
    cache.mkdir(exist_ok=True)
    session, artifacts = requests.Session(), []
    new_requests = 0
    for segment in extraction["segments"]:
        left = segment["start"]
        while left < segment["end"] - .001:
            right = min(left + 3600, segment["end"])
            end_sample = right - 60 if right == segment["end"] else right
            for qid, (kind, query) in QUERIES.items():
                base = "http://10.50.1.220:9090/api/v1/query_range" if kind == "prometheus" else "http://10.50.1.220:3100/loki/api/v1/query_range"
                params = {"query": query, "start": left, "end": end_sample, "step": 60}
                if kind == "loki":
                    params.update(start=str(round(left * 1e9)), end=str(round(end_sample * 1e9)))
                request = {"url": base, "params": params, "query_id": qid,
                           "segment_id": segment["id"], "rules_sha256": sha(rules_path)}
                key = hashlib.sha256(canonical(request)).hexdigest()
                path = cache / (key + ".json")
                if path.exists():
                    item = json.loads(path.read_bytes())
                    if item["request"] != request or hashlib.sha256(canonical(item["response"])).hexdigest() != item["response_sha256"]:
                        raise ValueError("Cached response integrity mismatch")
                    old_proof = output / item["source_before_proof"]
                    if sha(old_proof) != item["source_before_proof_sha256"]:
                        raise ValueError("Cached source proof mismatch")
                else:
                    response = session.get(base, params=params, timeout=(4, 25))
                    response.raise_for_status()
                    payload = response.json()
                    if payload.get("status") != "success" or payload.get("data", {}).get("resultType") != "matrix":
                        raise ValueError("Expected successful matrix response")
                    if payload.get("warnings"):
                        raise ValueError("Partial/warned query cannot certify a response")
                    item = {"request": request, "response": payload,
                            "response_sha256": hashlib.sha256(canonical(payload)).hexdigest(),
                            "source_before_proof": before_path.name,
                            "source_before_proof_sha256": sha(before_path),
                            "captured_at": datetime.now(timezone.utc).isoformat()}
                    path.write_bytes(canonical(item))
                    new_requests += 1
                artifacts.append({"path": str(path.resolve()), "sha256": sha(path),
                                  "request": request, "source_before_proof_sha256": item["source_before_proof_sha256"],
                                  "series": len(item["response"]["data"]["result"]),
                                  "observations": sum(len(r["values"]) for r in item["response"]["data"]["result"])})
                if len(artifacts) % 60 == 0:
                    print(json.dumps({"progress_responses": len(artifacts), "new_requests": new_requests}), flush=True)
            left = right
    after, after_path = proof(manifest, output)
    if before["workload_inventory"] != after["workload_inventory"]:
        raise ValueError("Workload ownership changed during extraction")
    result = {"schema": "clean-native-supplement/1", "extraction_sha256": sha(extraction_path),
              "source_manifest_sha256": sha(original), "rules_path": str(rules_path.resolve()),
              "rules_sha256": sha(rules_path), "freeze_record": str(freeze_path.resolve()),
              "source_before_proof": str(before_path.resolve()), "source_after_proof": str(after_path.resolve()),
              "source_proof_hashes": [sha(before_path), sha(after_path)], "responses": artifacts,
              "observations": sum(r["observations"] for r in artifacts), "new_requests": new_requests,
              "window_labels_changed": False, "contract_changed": False,
              "feature_partitions_created": False, "training_started": False,
              "server_mutated": False, "script_sha256": sha(Path(__file__))}
    path = save(output, "native-supplement", result)
    return {"report": str(path.resolve()), "sha256": sha(path),
            "responses": len(artifacts), "observations": result["observations"]}


def backup(directories: list[Path], destination: Path) -> Path:
    manifest = []
    destination.mkdir(parents=True, exist_ok=True)
    for directory in directories:
        for source in sorted(directory.rglob("*")):
            if not source.is_file():
                continue
            target = destination / directory.name / source.relative_to(directory)
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists() or sha(target) != sha(source):
                shutil.copy2(source, target)
            if sha(target) != sha(source):
                raise ValueError("Backup hash mismatch")
            manifest.append({"relative_path": target.relative_to(destination).as_posix(),
                             "sha256": sha(source), "bytes": source.stat().st_size})
    return save(destination, "backup-manifest", {"schema": "evidence-backup/1", "files": manifest})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--extraction", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(pull(args.output, args.extraction)))
# --- END MODIFICATION ---
