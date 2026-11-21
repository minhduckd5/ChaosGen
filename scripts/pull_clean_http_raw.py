"""Source-bound raw native HTTP capture; no SLI relabeling, split or model fit."""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import requests

from scripts.extract_clean_live import save, sha
from scripts.probe_clean_feature_sources import remote_retention
from scripts.pull_clean_native import canonical, proof

# --- START MODIFICATION ---
# Freeze the approved selectors and source-sample/reset rules before any capture.
PROM = "http://10.50.1.220:9090"
PROPOSAL_SHA = "5a515208c06d6fab2e837174c9d42b05adaa936ebe0655833e772593506d99f4"


def checked_json(path: Path, expected: str) -> dict:
    if sha(path) != expected:
        raise ValueError("Pinned input hash mismatch")
    return json.loads(path.read_bytes())


def pull(output: Path, proposal_path: Path, extraction_path: Path) -> dict:
    proposal = checked_json(proposal_path, PROPOSAL_SHA)
    extraction = checked_json(extraction_path, extraction_path.stem.rsplit("-", 1)[-1])
    manifest_ref = extraction["inputs"]["manifest"]
    manifest = checked_json(Path(manifest_ref["path"]), manifest_ref["sha256"])
    policy_ref = extraction["inputs"]["policy"]
    policy = checked_json(Path(policy_ref["path"]), proposal["policy_sha256"])
    if policy["source"] != proposal["source"] or proposal["source_fingerprint"] != manifest["source_fingerprint"]:
        raise ValueError("Approved HTTP source differs from original CLEAN evidence")
    output.mkdir(parents=True, exist_ok=True)
    rules = {"schema": "clean-raw-http-rules/1", "proposal_sha256": PROPOSAL_SHA,
             "extraction_sha256": sha(extraction_path), "policy_sha256": proposal["policy_sha256"],
             "source": proposal["source"], "queries": proposal["queries"],
             "rules": proposal["rules_before_pull"], "cadence_seconds": 60,
             "actual_scrape_interval_rule": "Source samples must increase; both sample times in same CLEAN run. Actual interval is reported; no rescale pretending it is exactly60s.",
             "horizon_rule": "Max composed support;420s only with qualified raw HTTP and no retained300s upstream feature, else660s",
             "counter_missing": "First/new/reset/gap/nonfinite/ambiguous series => null; no extrapolation",
             "buckets": "Delta per series, preserve status/route identity before aggregation; count matches+Inf and buckets monotonic; p95 valid only with positive count and supported quantile",
             "absent_status": "Absent5xx zero only when pinned independent pipeline evidence says complete for this exact slot; otherwise null",
             "window_labels_changed": False, "contract_applied": False}
    rules_path = save(output, "http-rules", rules)
    freeze = output / "rules-frozen-before-pull.json"
    if freeze.exists():
        if json.loads(freeze.read_bytes())["rules_sha256"] != sha(rules_path):
            raise ValueError("Previously frozen rules changed")
    else:
        freeze.write_bytes(canonical({"rules_sha256": sha(rules_path),
                                      "recorded_at": datetime.now(timezone.utc).isoformat()}))
    session = requests.Session()
    before_path = None

    def capture(query_id: str, endpoint: str, params: dict) -> tuple[dict, dict]:
        request = {"url": PROM + endpoint, "params": params, "query_id": query_id,
                   "rules_sha256": sha(rules_path)}
        key = hashlib.sha256(canonical(request)).hexdigest()
        cache = output / "responses"
        cache.mkdir(exist_ok=True)
        path = cache / f"{key}.json"
        if path.exists():
            item = json.loads(path.read_bytes())
            if item["request"] != request or item["response_sha256"] != hashlib.sha256(canonical(item["response"])).hexdigest():
                raise ValueError("Cached response hash mismatch")
            if item.get("before_proof") and sha(output / item["before_proof"]) != item["before_proof_sha256"]:
                raise ValueError("Cached proof hash mismatch")
        else:
            response = session.get(request["url"], params=params, timeout=(4, 30))
            response.raise_for_status()
            payload = response.json()
            if payload.get("status") != "success" or payload.get("warnings"):
                raise ValueError("Failed or partial HTTP query")
            item = {"request": request, "response": payload,
                    "response_sha256": hashlib.sha256(canonical(payload)).hexdigest(),
                    "captured_at": datetime.now(timezone.utc).isoformat(),
                    "before_proof": before_path.name if before_path else None,
                    "before_proof_sha256": sha(before_path) if before_path else None}
            path.write_bytes(canonical(item))
        return item["response"]["data"], {"path": str(path.resolve()), "sha256": sha(path),
                                                 "query_id": query_id, "request": request}

    # Retention check precedes feature extraction; pin raw API and read-only VM evidence.
    flags, flags_ref = capture("retention_flags", "/api/v1/status/flags", {})
    retention = remote_retention()
    blocks = retention["tsdb_blocks"]
    retention["effective_retention"] = {k: v for k, v in flags.items() if k.startswith("storage.tsdb.retention")}
    retention["earliest_retained_block_utc"] = datetime.fromtimestamp(
        min(b["minTime"] for b in blocks) / 1000, timezone.utc).isoformat() if blocks else None
    snapshot_start = datetime.fromisoformat(manifest["requested_start"]).timestamp()
    head, head_ref = capture("original_window_head_source_timestamp", "/api/v1/query",
                             {"query": proposal["queries"]["count_sample_timestamp"], "time": snapshot_start})
    retention["snapshot_head_count_series"] = len(head.get("result", []))
    retention["snapshot_head_sample_timestamps"] = [r["value"] for r in head.get("result", [])]
    retention["checked_at"] = datetime.now(timezone.utc).isoformat()
    retention_path = save(output, "retention-check", retention)
    print(json.dumps({"retention_check": str(retention_path), "flags": retention["effective_retention"],
                      "earliest_block": retention["earliest_retained_block_utc"],
                      "snapshot_head_count_series": retention["snapshot_head_count_series"]}), flush=True)
    if not head.get("result"):
        raise ValueError("Original window head missing: retention risk, stop before extraction")
    before, before_path = proof(manifest, output)
    artifacts = []
    for segment in extraction["segments"]:
        left = segment["start"]
        while left < segment["end"] - .001:
            right = min(left + 3600, segment["end"])
            end = right - 60 if right == segment["end"] else right
            for qid, query in proposal["queries"].items():
                data, ref = capture(qid, "/api/v1/query_range",
                                    {"query": query, "start": left, "end": end, "step": 60})
                if data.get("resultType") != "matrix":
                    raise ValueError("Raw HTTP matrix required")
                ref.update(segment_id=segment["id"], series=len(data["result"]),
                           observations=sum(len(r["values"]) for r in data["result"]))
                artifacts.append(ref)
            left = right
        if len(artifacts) % 40 == 0:
            print(json.dumps({"responses_completed": len(artifacts), "segment": segment["id"]}), flush=True)
    after, after_path = proof(manifest, output)
    if before["workload_inventory"] != after["workload_inventory"]:
        raise ValueError("Ownership inventory drift during pull")
    result = {"schema": "clean-raw-http-supplement/1", "rules_path": str(rules_path.resolve()),
              "rules_sha256": sha(rules_path), "extraction_sha256": sha(extraction_path),
              "proposal_sha256": PROPOSAL_SHA, "policy_sha256": proposal["policy_sha256"],
              "source_identity_match": True, "before_proof": str(before_path.resolve()),
              "after_proof": str(after_path.resolve()), "proof_hashes": [sha(before_path), sha(after_path)],
              "retention_path": str(retention_path.resolve()), "retention_sha256": sha(retention_path),
              "metadata_responses": [flags_ref, head_ref], "responses": artifacts,
              "raw_observations": sum(r["observations"] for r in artifacts),
              "script_sha256": sha(Path(__file__)), "window_labels_changed": False,
              "split_assigned": False, "features_created": False, "training_started": False}
    path = save(output, "http-raw-supplement", result)
    return {"path": str(path.resolve()), "sha256": sha(path), "responses": len(artifacts),
            "observations": result["raw_observations"]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--proposal", type=Path, required=True)
    parser.add_argument("--extraction", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(pull(args.output, args.proposal, args.extraction)))


if __name__ == "__main__":
    main()
# --- END MODIFICATION ---
