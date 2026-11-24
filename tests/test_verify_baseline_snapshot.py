"""Adversarial checks for offline baseline certification."""

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest


# --- START MODIFICATION ---
# Snapshot verification must not turn missing or contradictory evidence into CLEAN.
spec = importlib.util.spec_from_file_location(
    "verify_baseline_snapshot", Path(__file__).parents[1] / "scripts/verify_baseline_snapshot.py",
)
verifier = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verifier)


def fixture_data():
    start = 1_700_000_000
    manifest = {
        "requested_start": datetime.fromtimestamp(start, timezone.utc).isoformat(),
        "requested_end": datetime.fromtimestamp(start + 180, timezone.utc).isoformat(),
        "source_binding_verified": True,
        "quality": {"resolved_thresholds": {"cadence_seconds": 60}},
        "boundary_policy": {"dependency_horizon_seconds": 60},
    }
    audit = {"manifest_proof_ok": True, "baseline": {"accepted": [{"start": start, "end": start + 180}]},
             "attestation": {"mutation_windows": []}}
    values = {"traffic": 2, "latency": 0.01, "errors": 0, "logs": 2,
              "log_errors": 0, "deployment": 1, "probe": 1, "readiness": 1}
    data = {"metrics": [{"query_id": qid, "entity_name": "frontend",
                          "samples": [{"timestamp": start + offset, "value": values[name]}
                                      for offset in (0, 60, 120)]}
                         for name, qid in verifier.SIGNALS.items()]}
    policy = {"policy_id": "test-only/1", "min_frontend_rps": 1,
              "max_latency_seconds": 0.1, "max_error_ratio": 0,
              "max_log_error_lines_per_second": 0}
    return manifest, audit, data, policy


def test_complete_evidence_and_explicit_policy_are_clean_and_deterministic():
    args = fixture_data()
    result = verifier.assess(*args)
    assert result == verifier.assess(*deepcopy(args))
    assert result["hours"]["CLEAN"] == pytest.approx(120 / 3600)
    assert not result["training_authorized"]
    assert not result["live_entry_window_passed"]
    assert result["minimum_continuous_hours"] is None
    assert not result["promotion_window_passed"]


@pytest.mark.parametrize("failure", ["missing_sample", "null", "nan", "duplicate", "missing_signal"])
def test_missing_invalid_and_duplicate_samples_never_become_clean(failure):
    m, a, data, policy = fixture_data()
    series = data["metrics"][-1]
    if failure == "missing_signal":
        data["metrics"].pop()
    elif failure == "missing_sample":
        series["samples"].pop(1)
    elif failure == "duplicate":
        series["samples"].append(deepcopy(series["samples"][1]))
    else:
        series["samples"][1]["value"] = None if failure == "null" else float("nan")
    result = verifier.assess(m, a, data, policy)
    assert result["hours"]["UNKNOWN"] > 0
    assert "readiness_missing_or_invalid" in result["reason_hours"]


def test_probe_failure_excludes_feature_dependency_horizon():
    m, a, data, policy = fixture_data()
    data["metrics"][-2]["samples"][1]["value"] = 0
    result = verifier.assess(m, a, data, policy)
    assert result["hours"]["CONTAMINATED"] == 0.05


def test_no_policy_does_not_classify_business_rejections_as_outage():
    m, a, data, _ = fixture_data()
    data["metrics"][2]["samples"][1]["value"] = 0.2
    result = verifier.assess(m, a, data)
    assert result["hours"]["CLEAN"] == 0
    assert result["hours"]["CONTAMINATED"] == 0
    assert "errors_requires_business_error_classification" in result["reason_hours"]


def test_missing_attestation_cannot_be_repaired_by_healthy_metrics():
    m, a, data, policy = fixture_data()
    a["baseline"]["accepted"] = []
    result = verifier.assess(m, a, data, policy)
    assert result["hours"]["CLEAN"] == 0
    assert result["hours"]["UNKNOWN"] == 0.05


def test_clean_segments_do_not_require_continuity_after_operator_amendment():
    m, a, data, policy = fixture_data()
    data["metrics"][-1]["samples"].pop(1)
    result = verifier.assess(m, a, data, policy)
    assert not result["live_entry_window_passed"]
    assert result["hours"]["UNKNOWN"] > 0
    assert result["longest_clean_hours"] == 0
    assert not result["training_authorized"]


def test_48_clean_hours_can_accumulate_without_joining_gaps_or_counting_duplicates():
    m, a, data, policy = fixture_data()
    start = a["baseline"]["accepted"][0]["start"]
    end = start + 53 * 3600
    m["requested_end"] = datetime.fromtimestamp(end, timezone.utc).isoformat()
    a["baseline"]["accepted"] = [{"start": start, "end": end}]
    for row in data["metrics"]:
        value = row["samples"][0]["value"]
        row["samples"] = [{"timestamp": t, "value": value} for t in range(start, end, 60)]
    data["metrics"][-1]["samples"] = [x for x in data["metrics"][-1]["samples"]
                                      if not start + 26 * 3600 <= x["timestamp"] < start + 27 * 3600]
    report = verifier.assess(m, a, data, policy)
    assert report["live_entry_window_passed"]
    assert report["longest_clean_hours"] < 48
    assert report["hours"]["CLEAN"] == pytest.approx(52 - 120 / 3600)
    data["metrics"][0]["samples"].append(deepcopy(data["metrics"][0]["samples"][10]))
    duplicate = verifier.assess(m, a, data, policy)
    assert duplicate["hours"]["CLEAN"] < report["hours"]["CLEAN"]


def test_short_segment_is_excluded_by_frozen_horizon_not_by_an_hour_gate():
    m, a, data, policy = fixture_data()
    m["boundary_policy"]["dependency_horizon_seconds"] = 354
    result = verifier.assess(m, a, data, policy)
    assert result["minimum_raw_clean_segment_seconds"] == 420
    assert result["hours"]["CLEAN"] == 0
    assert result["reason_hours"]["feature_lookback_support_missing"] == 0.05


def test_mutation_excludes_recovery_horizon():
    m, a, data, policy = fixture_data()
    start = a["baseline"]["accepted"][0]["start"]
    a["attestation"]["mutation_windows"] = [{"start": start + 60, "end": start + 61}]
    result = verifier.assess(m, a, data, policy)
    assert result["hours"]["CONTAMINATED"] == pytest.approx(120 / 3600)


def test_tampered_raw_bytes_rejected_before_assessment(tmp_path):
    raw = tmp_path / "raw.json"
    raw.write_text("{}")
    manifest = {"raw_path": str(raw), "raw_sha256": hashlib.sha256(b"different").hexdigest()}
    mf = tmp_path / "manifest.json"
    mf.write_text(json.dumps(manifest))
    af = tmp_path / "audit.json"
    af.write_text(json.dumps({"source_manifest_sha256": hashlib.sha256(mf.read_bytes()).hexdigest()}))
    with pytest.raises(ValueError, match="Raw snapshot hash mismatch"):
        verifier.load_verified(mf, af)


def test_invalid_policy_cannot_lower_quality_gate_silently():
    m, a, data, policy = fixture_data()
    policy["max_error_ratio"] = float("nan")
    with pytest.raises(ValueError, match="max_error_ratio"):
        verifier.assess(m, a, data, policy)


def test_pinned_policy_hash_rejects_changes_before_assessment(tmp_path):
    _, _, _, policy = fixture_data()
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(policy))
    expected = hashlib.sha256(path.read_bytes()).hexdigest()
    assert verifier.load_pinned_policy(path, expected) == policy
    policy["max_error_ratio"] = 0.3
    path.write_text(json.dumps(policy))
    with pytest.raises(ValueError, match="hash mismatch"):
        verifier.load_pinned_policy(path, expected)


@pytest.mark.parametrize("load,complete,latency,ratio,logs,expected", [
    (500, 1, 0.1, 0, 0, "CLEAN"),
    (100, 1, 2, 0.1, 0, "UNKNOWN"),
    (500, 0, 2, 0.1, 0, "UNKNOWN"),
    (500, 1, 2, 0, 0, "CONTAMINATED"),
    (500, 1, 0.1, 0.02, 0, "CONTAMINATED"),
    (500, 1, 0.1, 0, 0.1, "UNKNOWN"),
])
def test_approved_native_http_policy_distinguishes_evidence_from_degradation(load, complete, latency, ratio, logs, expected):
    m, a, data, _ = fixture_data()
    policy = {"policy_id": "baseline-sli-policy/1", "status": "operator_approved", "window_seconds": 300,
              "minimum_frontend_requests": 200, "max_latency_seconds": 1, "max_error_ratio": 0.01,
              "business_exemptions": []}
    data["native_http_proof_present"] = True
    changes = {"traffic": load, "latency": latency, "errors": ratio, "log_errors": logs}
    for row in data["metrics"]:
        for name, value in changes.items():
            if row["query_id"] == verifier.SIGNALS[name]:
                for sample in row["samples"]:
                    sample["value"] = value
    data["metrics"].append({"query_id": "baseline_http_complete", "entity_name": "frontend",
                            "samples": [{"timestamp": x["timestamp"], "value": complete} for x in data["metrics"][0]["samples"]]})
    result = verifier.assess(m, a, data, policy)
    assert result["hours"][expected] > 0
    if expected == "UNKNOWN":
        assert result["hours"]["CONTAMINATED"] == 0


def test_supplement_cannot_match_a_different_snapshot(tmp_path):
    mf = tmp_path / "manifest.json"
    mf.write_text("{}")
    bundle = {"schema": "baseline-supplement/1", "source_manifest_sha256": "wrong"}
    raw = json.dumps(bundle).encode()
    path = tmp_path / f"baseline-supplement-{hashlib.sha256(raw).hexdigest()}.json"
    path.write_bytes(raw)
    with pytest.raises(ValueError, match="does not match"):
        verifier.merge_supplement(mf, {}, {}, path)


def test_complete_supplement_only_changes_telemetry_and_rejects_identity_drift(tmp_path):
    m, _, data, _ = fixture_data()
    m.update({"source_fingerprint": "source", "cluster_fingerprint": "cluster", "connect_id": "connect"})
    mf = tmp_path / "manifest.json"
    mf.write_text(json.dumps(m))
    proof = {key: m[key] for key in ("source_fingerprint", "cluster_fingerprint", "connect_id")}
    proof["source_binding_verified"] = True
    proof["content_hash"] = verifier.digest(proof)
    bundle = {**m, "schema": "baseline-supplement/1", "source_manifest_sha256": hashlib.sha256(mf.read_bytes()).hexdigest(),
              "source_proofs": [proof, proof], "metrics": [data["metrics"][-1]]}
    raw = json.dumps(bundle).encode()
    path = tmp_path / f"baseline-supplement-{hashlib.sha256(raw).hexdigest()}.json"
    path.write_bytes(raw)
    original = deepcopy(data)
    assert len(verifier.merge_supplement(mf, m, data, path)["metrics"]) == len(data["metrics"])
    assert data == original
    bundle["source_proofs"][0] = {**proof, "source_fingerprint": "foreign"}
    raw = json.dumps(bundle).encode()
    path = tmp_path / f"baseline-supplement-{hashlib.sha256(raw).hexdigest()}.json"
    path.write_bytes(raw)
    with pytest.raises(ValueError, match="source proof is invalid"):
        verifier.merge_supplement(mf, m, data, path)
# --- END MODIFICATION ---
