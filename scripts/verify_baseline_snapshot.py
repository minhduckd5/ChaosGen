"""Offline, fail-closed verification of downloaded telemetry and its audit.

This tool never contacts Kubernetes, fits a model, or modifies input evidence.
An approved SLI policy and historical health series are required for CLEAN.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path


# --- START MODIFICATION ---
# Evaluate each cadence interval; absence of evidence is never a healthy zero.
SIGNALS = {
    "traffic": "boutique_http_requests_rate5m",
    "latency": "boutique_http_latency_p95",
    "errors": "boutique_http_error_ratio_rate5m",
    "logs": "log_volume",
    "log_errors": "log_error_rate",
    "deployment": "baseline_deployment_available",
    "probe": "baseline_frontend_probe_success",
    "readiness": "baseline_workload_ready",
}


def digest(payload: dict) -> str:
    return hashlib.sha256(json.dumps(
        payload, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode()).hexdigest()


def load_verified(manifest_path: Path, audit_path: Path) -> tuple[dict, dict, dict]:
    manifest_bytes = manifest_path.read_bytes()
    manifest = json.loads(manifest_bytes)
    audit = json.loads(audit_path.read_bytes())
    if hashlib.sha256(manifest_bytes).hexdigest() != audit["source_manifest_sha256"]:
        raise ValueError("Audit does not match the supplied source manifest")
    raw_bytes = Path(manifest["raw_path"]).read_bytes()
    if hashlib.sha256(raw_bytes).hexdigest() != manifest["raw_sha256"]:
        raise ValueError("Raw snapshot hash mismatch")
    # Immutable audit artifacts use the SHA256 of their exact stored bytes.
    if audit_path.name != f"live-audit-{hashlib.sha256(audit_path.read_bytes()).hexdigest()}.json":
        raise ValueError("Audit must be an intact content-addressed live-audit artifact")
    baseline = dict(audit["baseline"])
    baseline_hash = baseline.pop("content_hash")
    if digest(baseline) != baseline_hash:
        raise ValueError("Baseline interval content hash mismatch")
    data = json.loads(raw_bytes)
    if (not manifest.get("source_fingerprint") or not manifest.get("connect_id")
            or data.get("source_fingerprint") != manifest.get("source_fingerprint")
            or data.get("connect_profile_id") != manifest.get("connect_id")
            or data.get("source_binding_verified") is not True):
        raise ValueError("Raw snapshot source binding mismatch")
    return manifest, audit, data


def validate_policy(policy: dict | None) -> None:
    if policy is None:
        return
    if not isinstance(policy.get("policy_id"), str) or not policy["policy_id"]:
        raise ValueError("SLI policy needs a frozen policy_id")
    if policy["policy_id"] == "baseline-sli-policy/1":
        if (policy.get("status") != "operator_approved" or policy.get("window_seconds") != 300
                or policy.get("minimum_frontend_requests") != 200
                or policy.get("max_latency_seconds") != 1
                or policy.get("max_error_ratio") != 0.01
                or policy.get("business_exemptions") != []):
            raise ValueError("Policy differs from the operator-approved bounds")
        return
    for name in ("min_frontend_rps", "max_latency_seconds", "max_error_ratio",
                 "max_log_error_lines_per_second"):
        value = policy.get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise ValueError(f"SLI policy needs finite nonnegative {name}")
    if policy["min_frontend_rps"] <= 0 or policy["max_latency_seconds"] <= 0 or policy["max_error_ratio"] > 1:
        raise ValueError("Invalid SLI traffic, latency or ratio bounds")


# MODIFIED: An externally pinned hash is mandatory before policy-backed assessment.
def load_pinned_policy(path: Path, expected_sha256: str) -> dict:
    raw = path.read_bytes()
    if len(expected_sha256) != 64 or hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise ValueError("SLI policy hash mismatch")
    policy = json.loads(raw)
    validate_policy(policy)
    return policy


# MODIFIED: Supplement only supplies telemetry; original audit acceptance stays intact.
def merge_supplement(manifest_path: Path, manifest: dict, data: dict, path: Path) -> dict:
    raw = path.read_bytes()
    bundle = json.loads(raw)
    if path.name != f"baseline-supplement-{hashlib.sha256(raw).hexdigest()}.json":
        raise ValueError("Supplement content hash mismatch")
    if bundle.get("schema") != "baseline-supplement/1" or bundle.get("source_manifest_sha256") != hashlib.sha256(manifest_path.read_bytes()).hexdigest():
        raise ValueError("Supplement does not match source manifest")
    for key in ("connect_id", "cluster_fingerprint", "source_fingerprint", "requested_start", "requested_end"):
        if bundle.get(key) != manifest.get(key):
            raise ValueError(f"Supplement {key} mismatch")
    proofs = bundle.get("source_proofs", [])
    if len(proofs) != 2:
        raise ValueError("Supplement needs before/after source proofs")
    for proof in proofs:
        sealed = dict(proof)
        expected = sealed.pop("content_hash", None)
        if digest(sealed) != expected or proof.get("source_binding_verified") is not True:
            raise ValueError("Supplement source proof is invalid")
        if any(proof.get(key) != manifest.get(key) for key in ("connect_id", "cluster_fingerprint", "source_fingerprint")):
            raise ValueError("Supplement source identity mismatch")
    allowed = {SIGNALS[name] for name in ("probe", "readiness", "deployment", "log_errors")}
    metrics = bundle.get("metrics", [])
    if any(row.get("query_id") not in allowed for row in metrics):
        raise ValueError("Supplement cannot replace application SLI or audit evidence")
    replacements = {row["query_id"] for row in metrics}
    return {**data, "metrics": [row for row in data["metrics"] if row.get("query_id") not in replacements] + metrics}


# MODIFIED: Replace all three sampled SLIs together using one hash-bound native source.
def merge_http_evidence(manifest_path: Path, manifest: dict, data: dict, path: Path,
                        policy: dict, policy_sha256: str) -> dict:
    raw = path.read_bytes()
    bundle = json.loads(raw)
    if path.name != f"baseline-http-evidence-{hashlib.sha256(raw).hexdigest()}.json":
        raise ValueError("HTTP evidence content hash mismatch")
    if (bundle.get("schema") != "baseline-http-evidence/1"
            or bundle.get("policy_file_sha256") != policy_sha256
            or bundle.get("source_manifest_sha256") != hashlib.sha256(manifest_path.read_bytes()).hexdigest()
            or bundle.get("source_id") != policy["source"]["id"]):
        raise ValueError("HTTP evidence policy/source mismatch")
    proofs = bundle.get("source_proofs", [])
    if len(proofs) != 2:
        raise ValueError("HTTP evidence requires before/after source proofs")
    for proof in proofs:
        sealed = dict(proof)
        expected = sealed.pop("content_hash", None)
        if (digest(sealed) != expected or proof.get("source_binding_verified") is not True
                or any(proof.get(k) != manifest.get(k) for k in ("connect_id", "cluster_fingerprint", "source_fingerprint"))
                or proof.get("source_boundary", {}).get("config_sha256", {}).get("collector") != policy["completeness"]["collector_config_sha256"]):
            raise ValueError("HTTP source/config proof mismatch")
    replacements = {SIGNALS[k] for k in ("traffic", "errors", "latency")}
    mapping = {"requests": SIGNALS["traffic"], "ratio": SIGNALS["errors"],
               "latency": SIGNALS["latency"], "complete": "baseline_http_complete"}
    metrics = [{"query_id": qid, "entity_name": "frontend", "labels": {"service_name": "frontend"},
                "samples": bundle["resolved"][key]} for key, qid in mapping.items()]
    return {**data, "native_http_proof_present": True,
            "metrics": [row for row in data["metrics"] if row.get("query_id") not in replacements] + metrics}


def assess(manifest: dict, audit: dict, data: dict, policy: dict | None = None) -> dict:
    validate_policy(policy)
    native = bool(policy and policy.get("policy_id") == "baseline-sli-policy/1")
    signals = {**SIGNALS, **({"completeness": "baseline_http_complete"} if native else {})}
    start = datetime.fromisoformat(manifest["requested_start"]).timestamp()
    end = datetime.fromisoformat(manifest["requested_end"]).timestamp()
    cadence = manifest["quality"]["resolved_thresholds"]["cadence_seconds"]
    horizon = manifest["boundary_policy"]["dependency_horizon_seconds"]
    if not all(math.isfinite(x) for x in (start, end, cadence, horizon)) or end <= start or cadence <= 0 or horizon < 0:
        raise ValueError("Invalid snapshot window or frozen cadence/horizon")
    cells: dict = defaultdict(lambda: defaultdict(list))
    series_counts = Counter()
    failures = []
    # Frontend app signals and all supplied probe/workload readiness series.
    for series in data["metrics"]:
        query = series.get("query_id")
        names = [name for name, qid in signals.items() if query == qid]
        if not names:
            continue
        name = names[0]
        labels = series.get("labels", {})
        entity = series.get("entity_name") or labels.get("service_name") or labels.get("service") or labels.get("app")
        if name not in ("probe", "readiness", "deployment") and entity != "frontend":
            continue
        series_counts[name] += 1
        seen = set()
        for sample in series.get("samples", []):
            stamp, value = sample["timestamp"], sample.get("value")
            if not isinstance(stamp, (int, float)) or not math.isfinite(stamp):
                continue
            # Round tolerates only submillisecond JSON timestamp precision loss.
            slot = math.floor((stamp - start + 0.001) / cadence)
            if slot < 0 or stamp > end + 0.001:
                continue
            if slot in seen:
                cells[slot][name].append(None)
            seen.add(slot)
            valid = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0
            cells[slot][name].append(value if valid else None)
            if name in ("probe", "readiness", "deployment") and valid and value != 1:
                failures.append((max(start, stamp - cadence), min(end, stamp + cadence + horizon), name))
    segments = []
    reasons_seconds = Counter()
    accepted = audit["baseline"]["accepted"]
    mutations = (audit.get("attestation") or {}).get("mutation_windows", [])
    for slot in range(math.ceil((end - start) / cadence)):
        left, right = start + slot * cadence, min(end, start + (slot + 1) * cadence)
        reasons, dirty = [], False
        if native and not data.get("native_http_proof_present"):
            reasons.append("native_http_source_proof_missing")
        if not audit.get("manifest_proof_ok") or not manifest.get("source_binding_verified"):
            reasons.append("source_or_manifest_proof_missing")
        if not any(x["start"] <= left and x["end"] >= right for x in accepted):
            reasons.append("attestation_or_audit_coverage_missing")
        for row in mutations:
            if row["start"] < right and row["end"] + horizon > left:
                reasons.append("mutation_or_recovery_window")
                dirty = True
        for fstart, fend, name in failures:
            if fstart < right and fend > left:
                reasons.append(f"{name}_failure_with_feature_horizon")
                dirty = True
        values = {}
        for name in signals:
            samples = cells[slot].get(name, [])
            if not series_counts[name] or len(samples) != series_counts[name] or any(v is None for v in samples):
                reasons.append(f"{name}_missing_or_invalid")
            else:
                values[name] = samples
        if policy is None:
            reasons.append("approved_sli_policy_missing")
            for name in ("errors", "log_errors"):
                if any(v > 0 for v in values.get(name, [])):
                    reasons.append(f"{name}_requires_business_error_classification")
        elif native:
            sufficient = bool(values.get("traffic")) and min(values["traffic"]) >= policy["minimum_frontend_requests"]
            complete = (data.get("native_http_proof_present") is True
                        and values.get("completeness") == [1])
            if not sufficient:
                reasons.append("insufficient_frontend_requests")
            if not complete:
                reasons.append("metric_pipeline_completeness_missing")
            ratio = values.get("errors", [])
            if any(x > 0 for x in values.get("log_errors", [])) and (not ratio or all(x == 0 for x in ratio)):
                reasons.append("log_metric_error_conflict")
                complete = False
            # Low load/completeness failures cannot be called SLI degradation.
            if sufficient and complete:
                for name, bound in (("latency", policy["max_latency_seconds"]), ("errors", policy["max_error_ratio"])):
                    if any(value > bound for value in values.get(name, [])):
                        reasons.append(f"{name}_sli_breach")
                        dirty = True
        else:
            bounds = {
                "traffic": ("min_frontend_rps", lambda x, bound: x < bound),
                "latency": ("max_latency_seconds", lambda x, bound: x > bound),
                "errors": ("max_error_ratio", lambda x, bound: x > bound),
                "log_errors": ("max_log_error_lines_per_second", lambda x, bound: x > bound),
            }
            for name, (key, breached) in bounds.items():
                if any(breached(v, policy[key]) for v in values.get(name, [])):
                    reasons.append(f"{name}_sli_breach")
                    dirty = True
        state = "CONTAMINATED" if dirty else "UNKNOWN" if reasons else "CLEAN"
        reasons = sorted(set(reasons))
        for reason in reasons:
            reasons_seconds[reason] += right - left
        if segments and segments[-1]["status"] == state and segments[-1]["reasons"] == reasons:
            segments[-1]["end"] = right
        else:
            segments.append({"start": left, "end": right, "status": state, "reasons": reasons})
    # MODIFIED: Each disconnected CLEAN run supplies its own feature history.
    # Never let feature support cross an UNKNOWN interval or count short fragments.
    usable = []
    warmup_seconds = math.ceil(horizon / cadence) * cadence
    for segment in segments:
        if segment["status"] != "CLEAN" or horizon == 0:
            usable.append(segment)
            continue
        # At least one whole feature cadence must remain after the lookback.
        cutoff = (segment["end"] if segment["end"] - segment["start"] < warmup_seconds + cadence
                  else segment["start"] + warmup_seconds)
        warmup = {"start": segment["start"], "end": cutoff, "status": "UNKNOWN",
                  "reasons": ["feature_lookback_support_missing"]}
        usable.append(warmup)
        reasons_seconds["feature_lookback_support_missing"] += cutoff - segment["start"]
        if cutoff < segment["end"]:
            usable.append({**segment, "start": cutoff})
    segments = usable
    hours = {state: sum(x["end"] - x["start"] for x in segments if x["status"] == state) / 3600
             for state in ("CLEAN", "UNKNOWN", "CONTAMINATED")}
    # Merge clean intervals regardless of diagnostic changes in other states.
    longest = max((x["end"] - x["start"] for x in segments if x["status"] == "CLEAN"), default=0) / 3600
    return {"schema": "baseline-snapshot-verification/3", "scope": "frontend SLI plus supplied workload/probe health; not all-target training certification",
            "window_gate_policy_id": "baseline-window-gates/2026-10-07-cumulative-48h",
            "minimum_cumulative_clean_hours": 48,
            "segment_feature_lookback_seconds": horizon,
            "minimum_raw_clean_segment_seconds": warmup_seconds + cadence,
            "split_purge_embargo": "CorpusBoundaryPolicy; apply independently at future chronological split boundaries",
            "minimum_continuous_hours": None,
            "window": {"start": start, "end": end}, "hours": hours,
            "longest_clean_hours": longest, "live_entry_window_passed": hours["CLEAN"] >= 48,
            "promotion_window_passed": hours["CLEAN"] >= 168,
            "policy": policy, "policy_sha256": digest(policy) if policy else None,
            "boundary_policy": manifest["boundary_policy"], "signal_series": dict(series_counts),
            "reason_hours": {k: v / 3600 for k, v in sorted(reasons_seconds.items())},
            "segments": segments, "training_authorized": False,
            "limitations": ["Hashes prove consistency, not independent authenticity.",
                            "Telemetry cannot repair missing historical audit/source attestation.",
                            "Only whole cadence intervals are accepted; boundary fragments remain UNKNOWN.",
                            "Zero CLEAN hours with UNKNOWN evidence does not prove the system was unhealthy.",
                            "Public fit/holdout certification and other training gates are outside this report."]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--audit", required=True, type=Path)
    parser.add_argument("--policy", type=Path, help="Frozen operator-approved SLI policy JSON; absence blocks CLEAN")
    parser.add_argument("--policy-sha256", help="Operator-pinned exact-file SHA256 recorded before this run")
    parser.add_argument("--supplement", type=Path, help="Source-matched immutable historical health/log bundle")
    parser.add_argument("--http-evidence", type=Path, help="One native-source count/ratio/p95 bundle tied to the frozen policy")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        manifest, audit, data = load_verified(args.manifest, args.audit)
        if args.supplement:
            data = merge_supplement(args.manifest, manifest, data, args.supplement)
        if bool(args.policy) != bool(args.policy_sha256):
            raise ValueError("--policy and --policy-sha256 must be supplied together")
        policy = load_pinned_policy(args.policy, args.policy_sha256) if args.policy else None
        if args.http_evidence:
            if not policy or policy.get("policy_id") != "baseline-sli-policy/1":
                raise ValueError("HTTP evidence requires the pinned approved native HTTP policy")
            data = merge_http_evidence(args.manifest, manifest, data, args.http_evidence, policy, args.policy_sha256)
        report = assess(manifest, audit, data, policy)
        report["evidence"] = {"manifest_sha256": hashlib.sha256(args.manifest.read_bytes()).hexdigest(),
                              "audit_sha256": hashlib.sha256(args.audit.read_bytes()).hexdigest(),
                              "raw_sha256": manifest["raw_sha256"]}
        if args.supplement:
            report["evidence"]["supplement_sha256"] = hashlib.sha256(args.supplement.read_bytes()).hexdigest()
        if args.policy:
            report["evidence"]["policy_file_sha256"] = args.policy_sha256
        if args.http_evidence:
            report["evidence"]["http_evidence_sha256"] = hashlib.sha256(args.http_evidence.read_bytes()).hexdigest()
        args.output.mkdir(parents=True, exist_ok=True)
        path = args.output / f"baseline-verification-{digest(report)}.json"
        content = json.dumps(report, sort_keys=True, indent=2, allow_nan=False) + "\n"
        if path.exists() and path.read_text(encoding="utf-8") != content:
            raise ValueError("Existing report integrity mismatch")
        if not path.exists():
            with path.open("x", encoding="utf-8") as stream:
                stream.write(content)
        print(json.dumps({"report": str(path), "hours": report["hours"],
                          "longest_clean_hours": report["longest_clean_hours"],
                          "reason_hours": report["reason_hours"]}))
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(2, f"Verification failed: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
# --- END MODIFICATION ---
