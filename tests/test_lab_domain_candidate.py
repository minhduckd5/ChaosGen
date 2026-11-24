"""Synthetic candidate adapter tests; no real artifact or telemetry access."""

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from chaosgen.ml.entity_corpus_features import FEATURE_COLUMNS
from chaosgen.ml.lab_domain_candidate import load_candidate, score_frame


class SyntheticForest:
    def score_samples(self, x):
        return -x[:, 0]

    def fit(self, x):
        pytest.fail("Frozen inference must never fit")


@pytest.fixture
def artifacts(tmp_path):
    def save(name, payload):
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        path = tmp_path / name
        path.write_bytes(data)
        return {"path": str(path), "sha256": hashlib.sha256(data).hexdigest()}

    group = {"entities": ["frontend"], "ml_columns": ["cpu__mean"],
             "required_input_columns": ["cpu__mean"],
             "required_missing_masks": ["cpu__mean__missing"]}
    key = json.dumps(["cluster", "default", "uid1"], separators=(",", ":"))
    scaler = save("scalers.json", {"entries": {key: {
        "entity": "frontend", "columns": ["cpu__mean"], "median": [0], "denominator": [1]}}})
    model = {"columns": ["cpu__mean"], "scaler_sha256": scaler["sha256"],
             "IsolationForest": SyntheticForest(), "KMeans": None}
    manifest = save("manifest.json", {
        "schema": "lab-domain-fitted-validation-artifact/1",
        "prefit_spec": save("spec.json", {"groups": {"frontend": group}}),
        "scalers": scaler,
        "thresholds": save("thresholds.json", {"groups": {"frontend": {
            "comparison": "score > threshold", "value": 0.5}}}),
        "models": {"frontend": save("model.bin", b"synthetic-estimator")}})
    return manifest, model


def candidate(artifacts):
    ref, model = artifacts
    return load_candidate(ref["path"], ref["sha256"], deserialize=lambda _: model)


def frame():
    data = pd.DataFrame(np.zeros((4, len(FEATURE_COLUMNS))), columns=FEATURE_COLUMNS)
    data["cpu__mean"] = [0.5, 0.6, 0.7, 0.8]
    data["entity"] = "frontend"
    data["entity_uid"] = ["uid1", "uid1", "unseen", "uid1"]
    data["cluster_fingerprint"] = "cluster"
    data["namespace"] = "default"
    data["segment_id"] = "new-window"
    data["timestamp"] = [1000, 1060, 1120, 1180]
    data.loc[3, "cpu__mean__missing"] = 1
    return data


def test_frozen_tie_unknown_uid_missing_support_and_no_clean(artifacts):
    result = score_frame(frame(), candidate(artifacts))
    assert result.status.tolist() == ["BELOW_THRESHOLD", "ANOMALOUS", "UNKNOWN", "UNKNOWN"]
    assert result.loc[2, "reason"] == "unregistered entity or UID"
    assert result.loc[3, "reason"] == "missing required input"
    assert result.loc[0, "score"] == result.loc[0, "threshold"] == 0.5
    assert "CLEAN" not in set(result.status)


def test_verify_all_bytes_before_deserialization(artifacts):
    ref, _ = artifacts
    manifest = json.loads(Path(ref["path"]).read_text())
    Path(manifest["models"]["frontend"]["path"]).write_bytes(b"corrupted")

    def forbidden(_):
        pytest.fail("Corrupt artifact must stop before deserialization")

    with pytest.raises(ValueError, match="hash mismatch"):
        load_candidate(ref["path"], ref["sha256"], deserialize=forbidden)


def test_main_gui_layout_is_not_padded_into_candidate_schema(artifacts):
    with pytest.raises(ValueError, match="schema required"):
        score_frame(frame().drop(columns=["cpu__p95__missing"]), candidate(artifacts))


def test_zero_scaler_denominator_is_rejected(artifacts):
    selected = candidate(artifacts)
    next(iter(selected["scalers"].values()))["denominator"] = [0]
    with pytest.raises(ValueError, match="denominator"):
        score_frame(frame(), selected)


def test_duplicate_evaluation_identity_is_rejected(artifacts):
    rows = frame()
    rows.loc[1, "timestamp"] = rows.loc[0, "timestamp"]
    with pytest.raises(ValueError, match="Unique"):
        score_frame(rows, candidate(artifacts))
