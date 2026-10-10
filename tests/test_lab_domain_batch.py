"""Frozen scorer contract using synthetic candidates, never fitting an estimator."""

import json

import numpy as np
import pandas as pd
import pytest

from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ml import lab_domain_batch as batch
from tests.test_lab_domain_window import collect_fixture, fixture_registration


class FixedDetector:
    def score_samples(self, matrix):
        return np.full(len(matrix), -0.9)


def candidate(uid="duid"):
    columns = ["cpu__mean"]
    group = {
        "entities": ["frontend"],
        "required_input_columns": columns,
        "required_missing_masks": ["cpu__mean__missing"],
        "ml_columns": columns,
    }
    scaler = {
        "entity": "frontend",
        "columns": columns,
        "median": [0],
        "denominator": [1],
    }
    return (
        {"groups": {"g": group}},
        {json.dumps(["cluster", "default", uid], separators=(",", ":")): scaler},
        {"g": {"value": 0.5}},
        {"g": {"IsolationForest": FixedDetector(), "KMeans": None}},
    )


def approval(ref):
    return {
        "scoring_approved": True,
        "bundle_sha256": ref["sha256"],
        "candidate_manifest_sha256": batch.MANIFEST_HASH,
        "window_id": "synthetic",
        "context": "fixture",
    }


def test_frozen_scoring_keeps_abstentions_and_events(tmp_path):
    a, d, ref = collect_fixture(tmp_path)
    permit = approval(ref)
    output, result = batch.score_bundle(
        a,
        d,
        ref["sha256"],
        permit,
        b.digest(permit),
        tmp_path / "out",
        tmp_path / "copy",
        fixture_candidate=candidate(),
    )
    assert len(result["rows"]) == 15
    assert result["summary"][0]["scoreable"] < 15
    assert len(result["two_bin_events"]) == 1
    assert result["readiness_is_ml"] is False
    assert result["fit"] is False
    assert b.file_digest(tmp_path / "out" / output["name"]) == output["sha256"]


def test_new_uid_abstains_without_fallback(tmp_path):
    a, d, ref = collect_fixture(tmp_path)
    permit = approval(ref)
    _, result = batch.score_bundle(
        a,
        d,
        ref["sha256"],
        permit,
        b.digest(permit),
        tmp_path / "out",
        tmp_path / "copy",
        fixture_candidate=candidate("old"),
    )
    assert result["summary"][0]["coverage"] == 0
    assert not result["two_bin_events"]
    assert all(r["score"] is None for r in result["rows"])


def test_no_scoring_or_model_read_without_separate_permission(tmp_path, monkeypatch):
    monkeypatch.setattr(batch, "load_candidate", lambda: pytest.fail("Model read"))
    with pytest.raises(PermissionError):
        batch.score_bundle(tmp_path, tmp_path, "bad", {}, "wrong", tmp_path, tmp_path)
    a, d, ref = collect_fixture(tmp_path)
    permit = approval(ref)
    with pytest.raises(PermissionError, match="Fixture"):
        batch.score_bundle(
            a,
            d,
            ref["sha256"],
            permit,
            b.digest(permit),
            tmp_path / "out",
            tmp_path / "copy",
        )


def test_event_runs_never_cross_gap_uid_or_abstention():
    rows = pd.DataFrame(
        {
            "entity": ["s"] * 8,
            "entity_uid": ["a"] * 6 + ["b"] * 2,
            "segment_id": ["x"] * 8,
            "timestamp": [0, 60, 180, 240, 300, 360, 420, 480],
            "status": [
                "positive",
                "positive",
                "positive",
                "INCONCLUSIVE_TELEMETRY_GAP",
                "positive",
                "positive",
                "positive",
                "negative",
            ],
        }
    )
    events = batch.consecutive_events(rows)
    assert [(e["start"], e["end"]) for e in events] == [(0, 60), (300, 360)]


def test_readiness_rule_kept_separate(tmp_path):
    reg = fixture_registration()
    from tests.test_lab_domain_window import fixture_response

    def send(req):
        response = fixture_response(req)
        if req["role"] == "baseline_workload_ready":
            response["data"]["result"][0]["values"][-1][1] = "0"
        return response

    a, d, ref = collect_fixture(tmp_path, reg, send)
    permit = approval(ref)
    _, result = batch.score_bundle(
        a,
        d,
        ref["sha256"],
        permit,
        b.digest(permit),
        tmp_path / "out",
        tmp_path / "copy",
        fixture_candidate=candidate(),
    )
    assert len(result["readiness_rule"]) == 1
    assert result["readiness_rule"][0]["availability"] == 0


def test_real_candidate_not_read_on_code_binding_mismatch(tmp_path, monkeypatch):
    reg = fixture_registration()
    reg["context"] = "read_only_demo"
    monkeypatch.setattr(batch, "load_bundle", lambda *a: (reg, []))
    monkeypatch.setattr(batch, "load_candidate", lambda: pytest.fail("Candidate read"))
    permit = approval({"sha256": "bundle"})
    permit["context"] = reg["context"]
    with pytest.raises(ValueError, match="code differs"):
        batch.score_bundle(
            tmp_path, tmp_path, "bundle", permit, b.digest(permit), tmp_path, tmp_path
        )
