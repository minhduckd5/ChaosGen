"""Read-only stage 1.5 metadata/count probes; never collects feature ranges."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.extract_clean_live import save, sha

# --- START MODIFICATION ---
# Retain query metadata and aggregate presence counts, never alter window verdicts.
PROM = "http://10.50.1.220:9090"
LOKI = "http://10.50.1.220:3100"
METRICS = (
    "container_cpu_usage_seconds_total", "container_memory_working_set_bytes",
    "container_fs_reads_bytes_total", "container_fs_writes_bytes_total",
    "container_network_receive_bytes_total", "container_network_transmit_bytes_total",
    "kube_pod_owner", "kube_replicaset_owner", "kube_deployment_status_replicas_available",
    "kube_deployment_spec_replicas", "rpc_server_call_duration_seconds_bucket",
    "http_server_request_duration_seconds_bucket",
)


def resource_selector(metric: str) -> str:
    # MODIFIED: Pod network counters belong to sandbox namespaces and lack container labels.
    if metric.startswith("container_network_"):
        return metric + '{namespace="default",pod!="",interface!="lo"}'
    return metric + '{namespace="default",container!="",container!="POD"}'


def kubernetes_inventory() -> dict:
    raw = subprocess.run(["kubectl", "--context", "default", "-n", "default", "get",
                          "deployments,statefulsets,replicasets,pods,services", "-o", "json"],
                         check=True, capture_output=True, timeout=25).stdout
    result = []
    for item in json.loads(raw)["items"]:
        metadata = item["metadata"]
        result.append({"kind": item["kind"], "name": metadata["name"], "uid": metadata["uid"],
                       "namespace": metadata["namespace"], "labels": metadata.get("labels", {}),
                       "owners": metadata.get("ownerReferences", []),
                       "selector": item.get("spec", {}).get("selector", {})})
    return {"response_sha256": hashlib.sha256(raw).hexdigest(), "items": result,
            "contains_secrets_or_environment": False}


def remote_retention() -> dict:
    code = '''import glob,hashlib,json,subprocess,yaml
from pathlib import Path
p=json.loads(subprocess.check_output(['docker','inspect','obs-prometheus']))[0]
l=json.loads(subprocess.check_output(['docker','inspect','obs-loki']))[0]
mount=next(x['Source'] for x in p['Mounts'] if x['Destination']=='/prometheus')
blocks=[]
for f in glob.glob(mount+'/*/meta.json'):
 d=json.loads(Path(f).read_bytes());blocks.append({'ulid':d['ulid'],'minTime':d['minTime'],'maxTime':d['maxTime']})
f=Path('/opt/observability/config/loki/loki.yaml');raw=f.read_bytes();c=yaml.safe_load(raw)
print(json.dumps({'prometheus_command':p['Config']['Cmd'],'tsdb_blocks':blocks,'loki_command':l['Config']['Cmd'],'loki_config_sha256':hashlib.sha256(raw).hexdigest(),'loki_retention_period':c['limits_config']['retention_period'],'loki_retention_enabled':c['compactor']['retention_enabled'],'loki_retention_delete_delay':c['compactor']['retention_delete_delay']}))
'''
    completed = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
                                "vagrant@10.50.1.220", "sudo -n python3 -"],
                               input=code.encode(), capture_output=True, check=True, timeout=25)
    return json.loads(completed.stdout)


def probe(output: Path, extraction_path: Path) -> dict:
    extracted = json.loads(extraction_path.read_bytes())
    if sha(extraction_path) != extraction_path.stem.rsplit("-", 1)[-1]:
        raise ValueError("Extraction manifest integrity mismatch")
    source_manifest = Path(extracted["inputs"]["manifest"]["path"])
    if sha(source_manifest) != extracted["inputs"]["manifest"]["sha256"]:
        raise ValueError("Source manifest integrity mismatch")
    manifest = json.loads(source_manifest.read_bytes())
    session = requests.Session()
    provenance = []

    def request(url: str, params: dict | None = None) -> dict:
        response = session.get(url, params=params, timeout=(4, 20))
        response.raise_for_status()
        payload = response.json()
        if payload.get("status") != "success":
            raise ValueError("Telemetry probe failed")
        provenance.append({"url": url, "params": params,
                           "response_sha256": hashlib.sha256(response.content).hexdigest()})
        return payload["data"]

    flags = request(PROM + "/api/v1/status/flags")
    retention = remote_retention()
    retention["effective_prometheus_retention"] = {k: v for k, v in flags.items() if k.startswith("storage.tsdb.retention")}
    blocks = retention["tsdb_blocks"]
    retention["earliest_retained_block_utc"] = datetime.fromtimestamp(
        min(b["minTime"] for b in blocks) / 1000, timezone.utc).isoformat() if blocks else None
    retention["time_only_snapshot_start_expiry_utc"] = (
        datetime.fromisoformat(manifest["requested_start"]) + timedelta(days=15)).isoformat()
    retention["exact_deletion_time_known"] = False
    retention["reason"] = "15 GiB size cap, compaction and Loki delete delay prevent an exact expiry guarantee"
    inventory = kubernetes_inventory()
    metadata = {}
    for metric in METRICS:
        metadata[metric] = request(PROM + "/api/v1/series", {"match[]": metric,
            "start": manifest["requested_start"], "end": manifest["requested_end"]})
    metadata["loki_streams"] = request(LOKI + "/loki/api/v1/series", {
        "match[]": '{namespace="default"}',
        "start": str(int(datetime.fromisoformat(manifest["requested_start"]).timestamp() * 1e9)),
        "end": str(int(datetime.fromisoformat(manifest["requested_end"]).timestamp() * 1e9))})
    # One bounded log result supplies only earliest timestamp; message text is discarded.
    first = request(LOKI + "/loki/api/v1/query_range", {"query": '{namespace="default"}',
        "start": str(int(datetime.fromisoformat(manifest["requested_start"]).timestamp() * 1e9)),
        "end": str(int(datetime.fromisoformat(manifest["requested_end"]).timestamp() * 1e9)),
        "limit": 1, "direction": "forward"})
    stamps = [int(row[0]) for stream in first.get("result", []) for row in stream.get("values", [])]
    retention["earliest_default_log_in_requested_window_utc"] = datetime.fromtimestamp(
        min(stamps) / 1e9, timezone.utc).isoformat() if stamps else None
    # Metadata alone does not prove samples exist; count actual observations per CLEAN interval.
    available = [metric for metric in METRICS[:6] if any(r.get("namespace") == "default"
                  and r.get("pod") and (metric.startswith("container_network_") or
                  r.get("container") not in (None, "", "POD")) for r in metadata[metric])]
    counts = []
    for metric in available:
        for segment in extracted["segments"]:
            seconds = round(segment["duration_seconds"])
            query = ('sum by (namespace,pod) (count_over_time(' + resource_selector(metric) +
                     '[' + str(seconds) + 's]))')
            rows = request(PROM + "/api/v1/query", {"query": query, "time": segment["end"] - .001})["result"]
            counts.append({"metric": metric, "segment_id": segment["id"],
                           "counts": [{"labels": r["metric"], "count": float(r["value"][1])} for r in rows]})
    workloads = [r for r in inventory["items"] if r["kind"] in ("Deployment", "StatefulSet")]
    services = [r for r in inventory["items"] if r["kind"] == "Service"]
    availability_proposal = []
    for workload in workloads:
        selector = workload["selector"].get("matchLabels", {})
        matching = [s["name"] for s in services if s["selector"] and
                    all(selector.get(k) == v for k, v in s["selector"].items())]
        availability_proposal.append({"namespace": workload["namespace"], "deployment": workload["name"],
                                      "workload_uid": workload["uid"], "matched_service_selectors": matching,
                                      "status": "proposal_only" if len(matching) == 1 else "keep_deployment_identity",
                                      "historical_owner_evidence": "metadata present; time-resolved ownership not yet certified"})
    result = {"schema": "live-feature-probe/1", "observed_at": datetime.now(timezone.utc).isoformat(),
              "extraction_sha256": sha(extraction_path), "script_sha256": sha(Path(__file__)),
              "source_identity": {k: manifest[k] for k in ("connect_id", "cluster_fingerprint", "source_fingerprint")},
              "retention": retention, "inventory": inventory, "metadata": metadata,
              "clean_presence_counts": counts, "availability_mapping_proposal": availability_proposal,
              "rpc_methods": sorted({r.get("rpc_method", "") for r in metadata["rpc_server_call_duration_seconds_bucket"]}),
              "provenance": provenance, "request_count": len(provenance),
              "certified_feature_rows": None, "window_labels_changed": False,
              "feature_range_pulled": False, "server_mutated": False, "training_started": False,
              "unknowns": ["Metadata/presence counts do not certify coverage, units or historical ownership",
                           "Current inventory is not proof of historical deployment/service mapping",
                           "Exact data deletion deadline cannot be guaranteed under size retention"]}
    output.mkdir(parents=True, exist_ok=True)
    path = save(output, "feature-probe", result)
    return {"report": str(path.resolve()), "sha256": sha(path),
            "resource_probe_metrics": available, "requests": len(provenance),
            "workloads": [r["name"] for r in workloads], "window_labels_changed": False}


def extend_network(output: Path, parent: Path, extraction_path: Path) -> dict:
    """Append only missing network count probes; preserve the earlier resource evidence."""
    if sha(parent) != parent.stem.rsplit("-", 1)[-1]:
        raise ValueError("Parent probe integrity mismatch")
    data = json.loads(parent.read_bytes())
    if sha(extraction_path) != data["extraction_sha256"]:
        raise ValueError("CLEAN extraction mismatch")
    extraction = json.loads(extraction_path.read_bytes())
    existing = {(r["metric"], r["segment_id"]) for r in data["clean_presence_counts"]}
    session = requests.Session()
    for metric in METRICS[4:6]:
        for segment in extraction["segments"]:
            if (metric, segment["id"]) in existing:
                continue
            query = ('sum by (namespace,pod) (count_over_time(' + resource_selector(metric) +
                     '[' + str(round(segment["duration_seconds"])) + 's]))')
            params = {"query": query, "time": segment["end"] - .001}
            response = session.get(PROM + "/api/v1/query", params=params, timeout=(4, 20))
            response.raise_for_status()
            payload = response.json()
            if payload.get("status") != "success":
                raise ValueError("Network presence probe failed")
            data["provenance"].append({"url": PROM + "/api/v1/query", "params": params,
                                       "response_sha256": hashlib.sha256(response.content).hexdigest()})
            data["clean_presence_counts"].append({"metric": metric, "segment_id": segment["id"],
                "counts": [{"labels": r["metric"], "count": float(r["value"][1])}
                           for r in payload["data"]["result"]]})
    data.update(parent_probe_sha256=sha(parent), script_sha256=sha(Path(__file__)),
                observed_at=datetime.now(timezone.utc).isoformat(), request_count=len(data["provenance"]))
    output.mkdir(parents=True, exist_ok=True)
    path = save(output, "feature-probe-network", data)
    return {"report": str(path.resolve()), "sha256": sha(path), "requests": data["request_count"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--extraction", required=True, type=Path)
    parser.add_argument("--network-only-from", type=Path)
    args = parser.parse_args()
    result = extend_network(args.output, args.network_only_from, args.extraction) if args.network_only_from else probe(args.output, args.extraction)
    print(json.dumps(result))
# --- END MODIFICATION ---
