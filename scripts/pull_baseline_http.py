"""Read-only native HTTP SLI evidence, collected after an externally pinned policy."""
from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path

import requests

from pull_baseline_supplement import canonical, capture_once, DEFAULT_JOURNAL, load_settings, proof_matches, pull_range
from chaosgen.config.telemetry_endpoints import resolve_prometheus_url


# --- START MODIFICATION ---
# Preserve independent native HTTP metric semantics; no sampled trace fallback.
def queries(policy: dict) -> dict[str, str]:
    source = policy["source"]
    selector = ",".join(f'{k}="{v}"' for k, v in sorted(source["labels"].items()))
    count = source["metric"] + "_count"
    bucket = source["metric"] + "_bucket"
    status = source["http_status_label"]
    total = f"sum(increase({count}{{{selector}}}[5m]))"
    up = 'up{job="otel-collector",instance=~"otel-collector:8888|otel-collector:8889"}'
    # Missing samples/targets cannot become successful completeness.
    live = f'(min(min_over_time({up}[5m])) == bool 1) * (count(min_over_time({up}[5m])) == bool 2) * (min(count_over_time({up}[5m])) >= bool 9)'
    return {
        "request_count": total,
        "error_count": f'sum(increase({count}{{{selector},{status}=~"5.."}}[5m]))',
        "client_4xx_count": f'sum(increase({count}{{{selector},{status}=~"4.."}}[5m]))',
        "p95": f"histogram_quantile(0.95, sum by (le) (rate({bucket}{{{selector}}}[5m])))",
        "inf_bucket_ratio": f'sum(increase({bucket}{{{selector},le="+Inf"}}[5m])) / ({total})',
        "up": live,
        "refused": 'sum(increase(otelcol_receiver_refused_metric_points{receiver="otlp",job="otel-collector",instance="otel-collector:8888"}[5m]))',
        "export_failed": 'sum(increase(otelcol_exporter_send_failed_metric_points{exporter="prometheus",job="otel-collector",instance="otel-collector:8888"}[5m]))',
    }


def resolve_point(values: dict, *, unsampled: bool, matching_source: bool) -> dict:
    required = ("request_count", "p95", "inf_bucket_ratio", "up", "refused", "export_failed")
    complete = (unsampled and matching_source and all(
        isinstance(values.get(key), (int, float)) and math.isfinite(values[key]) and values[key] >= 0
        for key in required
    ) and values["request_count"] > 0 and values["up"] == 1
        and values["refused"] == 0 and values["export_failed"] == 0
        and math.isclose(values["inf_bucket_ratio"], 1, rel_tol=1e-9, abs_tol=1e-9))
    errors = values.get("error_count")
    imputed = errors is None and complete
    if imputed:
        errors = 0.0
    if errors is not None and (not math.isfinite(errors) or errors < 0 or errors > values.get("request_count", 0)):
        complete = False
    fourxx = values.get("client_4xx_count")
    if fourxx is not None and (not math.isfinite(fourxx) or fourxx < 0 or fourxx > 0):
        complete = False  # No client-cause taxonomy exemption was approved.
    return {"complete": complete, "error_ratio": errors / values["request_count"] if complete else None,
            "missing_numerator_zero": imputed and complete}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--policy", type=Path, required=True)
    parser.add_argument("--policy-sha256", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    policy_raw = args.policy.read_bytes()
    if hashlib.sha256(policy_raw).hexdigest() != args.policy_sha256:
        raise ValueError("Policy pin mismatch before pull")
    policy = json.loads(policy_raw)
    manifest_raw = args.manifest.read_bytes()
    manifest = json.loads(manifest_raw)
    manifest_sha = hashlib.sha256(manifest_raw).hexdigest()
    if policy["source_manifest_sha256"] != manifest_sha:
        raise ValueError("Policy source snapshot mismatch")
    before = capture_once(DEFAULT_JOURNAL)
    if not proof_matches(before, manifest) or before["source_boundary"]["config_sha256"]["collector"] != policy["completeness"]["collector_config_sha256"]:
        raise ValueError("Source/config proof mismatch")
    start = datetime.fromisoformat(manifest["requested_start"]).timestamp()
    end = datetime.fromisoformat(manifest["requested_end"]).timestamp()
    cache = args.output / "http-sli-chunks"
    cache.mkdir(parents=True, exist_ok=True)
    url = resolve_prometheus_url(load_settings()).rstrip("/") + "/api/v1/query_range"
    collected, provenance, failures = {}, [], []
    with requests.Session() as session:
        for name, query in queries(policy).items():
            points = {}
            for index in range(math.ceil((end - start) / 3600)):
                left, right = start + index * 3600, min(end, start + (index + 1) * 3600)
                try:
                    saved = pull_range(session, url, query, left, right, 60, cache)
                    rows = saved["response"]["data"]["result"]
                    if len(rows) > 1:
                        raise ValueError("Expected one aggregate from fixed native source")
                    for row in rows:
                        for stamp, value in row["values"]:
                            number = float(value)
                            number = number if math.isfinite(number) else None
                            key = str(stamp)
                            if key in points and points[key] != number:
                                raise ValueError("Conflicting overlapping HTTP evidence")
                            points[key] = number
                    provenance.append({"query_id": name, "request": saved["request"], "response_sha256": saved["response_sha256"]})
                except (requests.RequestException, ValueError) as exc:
                    failures.append({"query_id": name, "start": left, "end": right, "reason": str(exc)[:200]})
                    if sum(row["query_id"] == name for row in failures) >= 3:
                        break
                if index % 24 == 0 or right == end:
                    print(f"{name}: {index + 1}/168 chunks", flush=True)
            collected[name] = points
    after = capture_once(DEFAULT_JOURNAL)
    if not proof_matches(after, manifest) or after["source_boundary"]["config_sha256"]["collector"] != policy["completeness"]["collector_config_sha256"]:
        raise ValueError("Source/config changed while pulling")
    # Raw counter-derived evidence is retained; inference remains inspectable.
    stamps = sorted({stamp for points in collected.values() for stamp in points}, key=float)
    output = {key: [] for key in ("requests", "ratio", "latency", "complete", "zero_numerator")}
    for stamp in stamps:
        values = {key: points.get(stamp) for key, points in collected.items()}
        result = resolve_point(values, unsampled=not policy["completeness"]["sampling_before_metric"], matching_source=True)
        values_out = {"requests": values.get("request_count"), "ratio": result["error_ratio"],
                      "latency": values.get("p95"), "complete": int(result["complete"]),
                      "zero_numerator": int(result["missing_numerator_zero"])}
        for key, value in values_out.items():
            output[key].append({"timestamp": float(stamp), "value": value})
    bundle = {"schema": "baseline-http-evidence/1", "policy_file_sha256": args.policy_sha256,
              "source_manifest_sha256": manifest_sha, "source_id": policy["source"]["id"],
              "source_proofs": [before, after], "raw_values": collected, "resolved": output,
              "provenance": provenance, "failures": failures,
              "limits": ["No attestation gap is repaired by this evidence.", "Collector completeness is not a proof against arbitrary uninstrumented application failures."]}
    raw = canonical(bundle)
    path = args.output / f"baseline-http-evidence-{hashlib.sha256(raw).hexdigest()}.json"
    if not path.exists():
        with path.open("xb") as stream:
            stream.write(raw)
    print(json.dumps({"http_evidence": str(path), "failed_chunks": len(failures), "points": len(stamps)}))


if __name__ == "__main__":
    main()
# --- END MODIFICATION ---
