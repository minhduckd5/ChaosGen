"""Bounded local workload/clock/ground-truth checkpoint, without features or fit."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from collections import Counter
from pathlib import Path

from scripts.extract_clean_live import save, sha

# --- START MODIFICATION ---
# Explicit pod UID and owner edges bind resources to application Deployments at sample time.
FILES = ("container_cpu_usage_seconds_total", "container_memory_working_set_bytes",
         "kube_pod_info", "kube_pod_owner", "kube_replicaset_owner",
         "kube_deployment_status_replicas_available", "kube_deployment_spec_replicas")
RUN = "2024-05-06-17-01-11-ts-error-F1-generated-with-ts-admin-basic-info-service"
BYTE_LIMIT = 16 * 1024 * 1024


def matrix(path: Path) -> list:
    if path.stat().st_size > BYTE_LIMIT:
        raise ValueError("Selected JSON exceeds byte budget")
    data = json.loads(path.read_bytes())
    if data.get("status") != "success" or data.get("data", {}).get("resultType") != "matrix":
        raise ValueError("Successful Prometheus matrix required")
    return data["data"]["result"]


def resource_rate(previous: tuple | None, current: tuple) -> float | None:
    if previous is None:
        return None
    a, av = previous
    b, bv = current
    if not all(math.isfinite(x) for x in (a, av, b, bv)) or b <= a or min(av, bv) < 0 or bv < av:
        return None
    return (bv-av)/(b-a)


def unique_insert(mapping: dict, key: tuple, value: str) -> None:
    if key in mapping and mapping[key] != value:
        raise ValueError("Ambiguous historical UID/owner")
    mapping[key] = value


def audit_run(run: Path) -> dict:
    root = run / "monitoring-prometheus"
    evidence, rows = [], {}
    for name in FILES:
        path = root / f"{name}.json"
        rows[name] = matrix(path)
        evidence.append({"path": str(path.resolve()), "sha256": sha(path),
                         "series": len(rows[name]), "kind": "telemetry_or_identity"})
    pod_uid, pod_rs, rs_dep = {}, {}, {}
    for row in rows["kube_pod_info"]:
        labels = row["metric"]
        for stamp, value in row["values"]:
            if float(value) == 1:
                unique_insert(pod_uid, (labels.get("namespace"), labels.get("pod"), stamp), labels.get("uid", ""))
    for row in rows["kube_pod_owner"]:
        labels = row["metric"]
        if labels.get("owner_kind") == "ReplicaSet" and labels.get("owner_is_controller") == "true":
            for stamp, value in row["values"]:
                if float(value) == 1:
                    unique_insert(pod_rs, (labels.get("namespace"), labels.get("pod"), stamp), labels["owner_name"])
    for row in rows["kube_replicaset_owner"]:
        labels = row["metric"]
        if labels.get("owner_kind") == "Deployment" and labels.get("owner_is_controller") == "true":
            for stamp, value in row["values"]:
                if float(value) == 1:
                    unique_insert(rs_dep, (labels.get("namespace"), labels.get("replicaset"), stamp), labels["owner_name"])
    counters, scopes, normalized_digest, observations, join_failures = Counter(), set(), hashlib.sha256(), 0, Counter()
    normalized_rows = 0
    timestamps = []
    for metric in FILES[:2]:
        for row in rows[metric]:
            labels = row["metric"]
            match = re.search(r"/pod([0-9a-f-]+)$", labels.get("id", ""))
            if labels.get("namespace") != "default" or labels.get("container") != "" or not match:
                continue
            # Standalone pod total only; never add named containers or pause copies to it.
            if metric.endswith("seconds_total") and labels.get("cpu") != "total":
                continue
            previous = None
            for stamp, raw in row["values"]:
                observations += 1
                uid = pod_uid.get(("default", labels.get("pod"), stamp))
                rs = pod_rs.get(("default", labels.get("pod"), stamp))
                deployment = rs_dep.get(("default", rs, stamp))
                if uid != match.group(1) or not deployment:
                    join_failures["uid_or_owner_unmatched"] += 1
                    previous = None
                    continue
                if not deployment.startswith("ts-") or not deployment.endswith("-service"):
                    join_failures["non_application_deployment"] += 1
                    previous = None
                    continue
                value = float(raw)
                if not math.isfinite(value) or value < 0:
                    raise ValueError("Invalid resource telemetry")
                scopes.add(deployment)
                timestamps.append(stamp)
                unit = "cores" if metric.endswith("seconds_total") else "bytes"
                normalized = resource_rate(previous, (stamp, value)) if unit == "cores" else value
                counters["cpu_counter_reset"] += int(previous is not None and value < previous[1] and unit == "cores")
                previous = (stamp, value)
                if normalized is not None:
                    normalized_rows += 1
                    encoded = json.dumps([deployment, uid, stamp, metric, unit, normalized], separators=(",", ":"), allow_nan=False).encode()
                    normalized_digest.update(encoded)
    available, desired = {}, {}
    for name, target in ((FILES[-2], available), (FILES[-1], desired)):
        for row in rows[name]:
            labels = row["metric"]
            dep = labels.get("deployment", "")
            if labels.get("namespace") == "default" and dep in scopes:
                for stamp, raw in row["values"]:
                    key, value = (dep, stamp), float(raw)
                    if key in target and target[key] != value:
                        raise ValueError("Conflicting availability series")
                    target[key] = value
    valid_ratios = sum(1 for key, value in available.items()
                       if math.isfinite(value) and value >= 0 and math.isfinite(desired.get(key, math.nan))
                       and desired[key] > 0)
    test_files = sorted((run / "tests").glob("*.java"))
    status_calls = Counter()
    for path in test_files:
        if path.stat().st_size > BYTE_LIMIT:
            raise ValueError("Test source budget exceeded")
        text = path.read_text(encoding="utf-8")
        status_calls.update(re.findall(r"statusCode\((\d+)\)", text))
        evidence.append({"path": str(path.resolve()), "sha256": sha(path), "kind": "generated_test_cases_not_timed_episodes"})
    # A file-name F1 or cleaned hint is not a verified timestamped fault/healthy annotation.
    relative_files = [str(p.relative_to(run)) for p in run.rglob("*") if p.is_file()]
    candidate_annotations = [p for p in relative_files if re.search(r"(ground.?truth|inject|anomaly|label|episode)", Path(p).name, re.IGNORECASE)]
    return {"run": str(run.resolve()), "evidence": evidence,
            "manifest_name_hint": "cleaned" if "ts-error-cleaned-" in run.name else "F1",
            "application_deployments": sorted(scopes), "resource_observations_inspected": observations,
            "join_exclusions": dict(join_failures), "normalized_scalar_rows": normalized_rows,
            "normalized_scalar_digest": normalized_digest.hexdigest(), "scalar_normalization_verified": True,
            "normalization": "Per pod UID cumulative CPU seconds/elapsed seconds -> cores; memory bytes; no pod-total double counting",
            "cpu_counter_resets": counters["cpu_counter_reset"],
            "availability_ratios_supported": valid_ratios,
            "availability_unit": "available replicas / desired replicas; desired<=0 -> missing",
            "observed_start_epoch": min(timestamps), "observed_end_epoch": max(timestamps),
            "observed_duration_minutes": (max(timestamps)-min(timestamps))/60,
            "generated_test_status_assertions": dict(status_calls),
            "annotation_candidate_paths": candidate_annotations,
            "accepted_healthy_evaluation_windows": 0, "healthy_support_status": "unverified_not_certified_zero",
            "verified_timestamped_fault_episodes": 0,
            "reason": "Generated HTTP test assertions do not establish fault-family injection start/end or healthy truth; directory hints are insufficient"}


def checkpoint(root: Path, output: Path) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    fault = root / RUN
    candidates = [p for p in root.iterdir() if p.is_dir() and "ts-error-cleaned-generated-with-ts-admin-basic-info-service" in p.name]
    if not candidates:
        raise ValueError("No matching cleaned comparator run")
    clean_hint = min(candidates, key=lambda p: hashlib.sha256(p.name.encode()).hexdigest())
    runs = [audit_run(p) for p in (fault, clean_hint)]
    # Replay the bounded scalar transform; equality proves determinism, not healthy status.
    repeated = [audit_run(p) for p in (fault, clean_hint)]
    if [r["normalized_scalar_digest"] for r in repeated] != [r["normalized_scalar_digest"] for r in runs]:
        raise ValueError("Scalar normalization nondeterministic")
    result = {"schema": "traintickettrace-checkpoint/2", "scope": "Two bounded runs, not all422 directories",
              "comparator_selection": "Target-matched cleaned-name directories, minimum sha256(name); selection before values",
              "runs": runs, "application_signal_family_potential": ["resource_saturation", "availability"],
              "deterministic_scalar_normalization": True, "full_entity_v2_transform_verified": False,
              "fit_eligible": False, "evaluation_eligible": False, "holdout_eligible": False,
              "blockers": ["timestamped_fault_taxonomy_and_episode_mapping_missing",
                           "healthy_ground_truth_unverified", "500_accepted_healthy_windows_unverified",
                           "full_entity_v2_transform_and_manual_semantic_review_pending"],
              "features_created": False, "training_started": False, "script_sha256": sha(Path(__file__))}
    path = save(output, "traintickettrace-checkpoint", result)
    return {"path": str(path.resolve()), "sha256": sha(path),
            "application_deployments": [len(r["application_deployments"]) for r in runs],
            "normalized_scalar_rows": [r["normalized_scalar_rows"] for r in runs],
            "holdout_eligible": False}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(checkpoint(args.source, args.output)))


if __name__ == "__main__":
    main()
# --- END MODIFICATION ---
