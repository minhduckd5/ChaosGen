"""Read-only, resumable historical health/log pull for an immutable snapshot."""

from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path
import sys

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from baseline_attest import DEFAULT_JOURNAL, capture_once
from chaosgen.config.settings import load_settings
from chaosgen.config.telemetry_endpoints import resolve_loki_url, resolve_prometheus_url


# --- START MODIFICATION ---
# Capture source proofs before and after collection; never replace historical audit.
HEALTH_QUERIES = {
    "baseline_frontend_probe_success": 'min_over_time(probe_success{job="blackbox-frontend"}[1m])',
    "baseline_workload_ready": 'min_over_time(kube_pod_status_ready{namespace="default",condition="true"}[1m])',
    "baseline_deployment_available": 'min_over_time((kube_deployment_status_replicas_available{namespace="default"} / kube_deployment_spec_replicas{namespace="default"})[1m:15s])',
}


def digest_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def canonical(value: dict) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def proof_matches(proof: dict, manifest: dict) -> bool:
    return proof.get("source_binding_verified") is True and all(
        proof.get(key) == manifest.get(key)
        for key in ("connect_id", "cluster_fingerprint", "source_fingerprint")
    )


def pull_range(session, url: str, query: str, start: float, end: float,
               step: float, cache: Path) -> dict:
    request = {"url": url, "query": query, "start": start, "end": end, "step": step}
    key = digest_bytes(canonical(request))
    path = cache / f"request-{key}.json"
    if path.exists():
        saved = json.loads(path.read_bytes())
        if saved.get("request") != request or digest_bytes(canonical(saved["response"])) != saved.get("response_sha256"):
            raise ValueError("Cached response integrity mismatch")
        return saved
    response = session.get(url, params={"query": query, "start": start, "end": end, "step": step}, timeout=(5, 20))
    response.raise_for_status()
    payload = response.json()
    if payload.get("status") != "success" or payload.get("data", {}).get("resultType") != "matrix":
        raise ValueError("Expected successful matrix response")
    saved = {"request": request, "response": payload,
             "response_sha256": digest_bytes(canonical(payload))}
    with path.open("xb") as stream:
        stream.write(canonical(saved))
    return saved


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    manifest_bytes = args.manifest.read_bytes()
    manifest = json.loads(manifest_bytes)
    start = datetime.fromisoformat(manifest["requested_start"]).timestamp()
    end = datetime.fromisoformat(manifest["requested_end"]).timestamp()
    step = manifest["quality"]["resolved_thresholds"]["cadence_seconds"]
    if step != 60 or end <= start:
        raise ValueError("Historical min-over-time queries require the frozen 60-second cadence")
    args.output.mkdir(parents=True, exist_ok=True)
    cache = args.output / "supplement-chunks"
    cache.mkdir(exist_ok=True)
    before = capture_once(DEFAULT_JOURNAL)
    if not proof_matches(before, manifest):
        raise ValueError("Current source does not match original snapshot")
    settings = load_settings()
    prom = resolve_prometheus_url(settings).rstrip("/") + "/api/v1/query_range"
    loki = resolve_loki_url(settings).rstrip("/") + "/loki/api/v1/query_range"
    catalog = {q["id"]: q for q in manifest["queries"]}
    # Zero errors are established only where a positive log-volume denominator exists.
    log_query = f'({catalog["log_error_rate"]["query"]}) or (0 * ({catalog["log_volume"]["query"]}))'
    queries = [(name, prom, query) for name, query in HEALTH_QUERIES.items()]
    queries.append(("log_error_rate", loki, log_query))
    collected, provenance, errors = {}, [], []
    with requests.Session() as session:
        for name, url, query in queries:
            # One-hour sequential requests bound server work and retain successful chunks.
            total = math.ceil((end - start) / 3600)
            for index in range(total):
                left, right = start + index * 3600, min(end, start + (index + 1) * 3600)
                try:
                    saved = pull_range(session, url, query, left, right, step, cache)
                    provenance.append({"query_id": name, "start": left, "end": right,
                                       "request": saved["request"], "response_sha256": saved["response_sha256"]})
                    for row in saved["response"]["data"]["result"]:
                        labels = row["metric"]
                        key = (name, json.dumps(labels, sort_keys=True))
                        target = collected.setdefault(key, {"query_id": name, "labels": labels,
                            "entity_name": labels.get("app"), "samples": {}})
                        for stamp, value in row["values"]:
                            numeric = float(value)
                            numeric = numeric if math.isfinite(numeric) else None
                            stamp_key = str(stamp)
                            if stamp_key in target["samples"] and target["samples"][stamp_key]["value"] != numeric:
                                raise ValueError("Conflicting overlapping chunk samples")
                            target["samples"][stamp_key] = {"timestamp": float(stamp), "value": numeric}
                except (requests.RequestException, ValueError) as exc:
                    errors.append({"query_id": name, "start": left, "end": right, "error": str(exc)[:250]})
                    # Repeated timeouts must not create an unbounded load on the VM.
                    if sum(x["query_id"] == name for x in errors) >= 3:
                        print(f"{name}: stopping after 3 failed chunks; remaining window unverified", flush=True)
                        break
                if index % 12 == 0 or index == total - 1:
                    print(f"{name}: {index + 1}/{total} chunks", flush=True)
    after = capture_once(DEFAULT_JOURNAL)
    if not proof_matches(after, manifest):
        raise ValueError("Source changed while collecting; cached chunks cannot certify binding")
    metrics = []
    for row in collected.values():
        row["samples"] = sorted(row["samples"].values(), key=lambda x: x["timestamp"])
        metrics.append(row)
    bundle = {"schema": "baseline-supplement/1", "source_manifest_sha256": digest_bytes(manifest_bytes),
              "connect_id": manifest["connect_id"], "cluster_fingerprint": manifest["cluster_fingerprint"],
              "source_fingerprint": manifest["source_fingerprint"], "requested_start": manifest["requested_start"],
              "requested_end": manifest["requested_end"], "source_proofs": [before, after],
              "metrics": metrics, "provenance": provenance, "errors": errors,
              "log_zero_rule": "Zero error rate only when an actual matching log-volume series exists",
              "historical_mutation_proof": "unchanged; telemetry cannot backfill audit gaps"}
    raw = canonical(bundle)
    path = args.output / f"baseline-supplement-{digest_bytes(raw)}.json"
    if not path.exists():
        with path.open("xb") as stream:
            stream.write(raw)
    print(json.dumps({"supplement": str(path), "series": len(metrics), "failed_chunks": len(errors)}))


if __name__ == "__main__":
    main()
# --- END MODIFICATION ---
