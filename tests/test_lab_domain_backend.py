"""Offline backend contract boundaries; no fitting or artifact-dependent tests."""

import json

import numpy as np
import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from chaosgen.api.routes.lab_domain import router
from chaosgen.ml import lab_domain_backend as backend


class Detector:
    def score_samples(self, matrix):
        return -np.full(len(matrix), 0.5)


def fixture_data():
    frame = pd.DataFrame(
        [
            {
                "entity": "frontend",
                "entity_uid": "uid",
                "cluster_fingerprint": "cluster",
                "namespace": "default",
                "segment_id": "segment",
                "timestamp": 1000.0,
                "cpu__mean": 1.0,
                "cpu_missing": False,
            }
        ]
    )
    group = {
        "entities": ["frontend"],
        "required_input_columns": ["cpu__mean"],
        "required_missing_masks": ["cpu_missing"],
        "ml_columns": ["cpu__mean"],
    }
    key = json.dumps(["cluster", "default", "uid"], separators=(",", ":"))
    scaler = {
        key: {
            "entity": "frontend",
            "columns": ["cpu__mean"],
            "median": [0.0],
            "denominator": [1.0],
        }
    }
    return (
        frame,
        {"groups": {"frontend": group}},
        scaler,
        {"frontend": {"value": 0.5}},
        {"frontend": {"IsolationForest": Detector(), "KMeans": None}},
    )


def test_strict_threshold_tie_negative():
    rows, _ = backend.score_frame(*fixture_data())
    assert rows.iloc[0].status == "negative"


@pytest.mark.parametrize("mode", ["missing", "masked", "unknown_uid"])
def test_abstention_keeps_row(mode):
    args = fixture_data()
    frame = args[0]
    if mode == "missing":
        frame.loc[0, "cpu__mean"] = np.nan
    elif mode == "masked":
        frame.loc[0, "cpu_missing"] = True
    else:
        frame.loc[0, "entity_uid"] = "new-uid"
    rows, scores = backend.score_frame(*args)
    assert len(rows) == 1
    assert rows.iloc[0].status == "INCONCLUSIVE_TELEMETRY_GAP"
    assert scores.empty


def test_hash_mismatch_blocks_read(tmp_path):
    path = tmp_path / "manifest.json"
    path.write_text("{}")
    with pytest.raises(ValueError, match="hash mismatch"):
        backend.verified_json({"path": str(path), "sha256": "incorrect"})


def test_api_auth_and_no_live_export_inputs(monkeypatch):
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    monkeypatch.setattr(
        backend, "analyze_validation", lambda **kwargs: {"execution_authorized": False}
    )
    url = "/v1/telemetry/lab-domain/analyze"
    assert client.post(url, json={}).status_code == 401
    headers = {"X-Operator-Name": "offline-contract"}
    assert client.post(url, json={"source": "live"}, headers=headers).status_code == 422
    assert (
        client.post(url, json={}, headers=headers).json()["execution_authorized"]
        is False
    )
