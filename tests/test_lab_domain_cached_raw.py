"""Synthetic-only sealed raw admission and HTTP regression contracts."""

import hashlib
import json

import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from chaosgen.api.routes.lab_domain import router
from chaosgen.ml import lab_domain_backend as backend
from chaosgen.ml import lab_domain_cached_raw as raw


def test_sealed_reader_never_globs_or_admits_other_paths(tmp_path):
    folder = tmp_path / "scratch" / "bundle"
    folder.mkdir(parents=True)
    path = folder / "source-abc.json"
    path.write_text('{"synthetic":true}')
    h = hashlib.sha256(path.read_bytes()).hexdigest()
    reader = raw.SealedReader(tmp_path, {str(path): h})
    assert reader.named("scratch/bundle", "source-*.json")["synthetic"]
    other = folder / "source-def.json"
    other.write_text("{}")
    with pytest.raises(ValueError, match="Unregistered"):
        reader.load(
            {
                "path": str(other),
                "sha256": hashlib.sha256(other.read_bytes()).hexdigest(),
            }
        )
    path.write_text('{"synthetic":false}')
    with pytest.raises(ValueError, match="changed"):
        reader.recheck()


@pytest.mark.parametrize(
    "name",
    [
        "test-features.parquet",
        "prospective-holdout/source.json",
        ".env",
        "secrets/config.json",
        "backup/records.json",
    ],
)
def test_protected_path_rejected_before_open(tmp_path, name):
    with pytest.raises(ValueError, match="Protected"):
        raw.SealedReader(tmp_path, {str(tmp_path / "scratch" / name): "unused"})


def test_log_stream_not_admissible(tmp_path):
    p = tmp_path / "scratch" / "response.json"
    p.parent.mkdir()
    p.write_text(
        json.dumps(
            {
                "response": {
                    "status": "success",
                    "data": {"resultType": "streams", "result": []},
                }
            }
        )
    )
    ref = {"path": str(p), "sha256": raw.sha(p)}
    reader = raw.SealedReader(tmp_path, {str(p): ref["sha256"]})
    with pytest.raises(ValueError, match="numeric"):
        reader.responses([ref])


def test_byte_mismatch_and_real_assembler_invocation(monkeypatch, tmp_path):
    frame = pd.DataFrame({"synthetic_cpu": [0.1]})
    expected = raw.parquet_digest(frame)
    report = {
        "source_files": {},
        "verified_outputs": [
            {"name": "validation-features.parquet", "sha256": expected}
        ],
    }
    versions = {"python": raw.platform.python_version()}
    calls = []

    def assembler(reader, fitted, root, emit):
        calls.append("raw")
        checked = [emit("validation-features.parquet", frame, expected)]
        return {"validation": frame}, checked, 1, {}

    monkeypatch.setattr(raw, "assemble_features", assembler)
    result, proof = raw.rebuild_validation(tmp_path, report, {"versions": versions})
    pd.testing.assert_frame_equal(result, frame)
    assert calls == ["raw"] and proof["raw_transform_invoked"]
    report["verified_outputs"][0]["sha256"] = "changed"
    with pytest.raises(ValueError, match="binding mismatch"):
        raw.rebuild_validation(tmp_path, report, {"versions": versions})


@pytest.mark.parametrize(
    "body",
    [
        {"input_mode": "live"},
        {"input_mode": "raw_bundle"},
        {
            "input_mode": "raw_bundle",
            "bundle_id": "historical-v2-train-validation",
            "advisor_preview": True,
        },
        {
            "input_mode": "raw_bundle",
            "bundle_id": "historical-v2-train-validation",
            "synthetic": True,
        },
        {"input_mode": "raw_bundle", "bundle_id": "test"},
        {"bundle_id": "historical-v2-train-validation"},
        {"path": "source.json"},
        {"entity_uid": "override"},
    ],
)
def test_http_scope_rejection_before_processing(body, monkeypatch):
    app = FastAPI()
    app.include_router(router)

    def forbidden(**kwargs):
        raise AssertionError("Processing must not run")

    monkeypatch.setattr(backend, "analyze_validation", forbidden)
    with TestClient(app) as client:
        assert (
            client.post(
                "/v1/telemetry/lab-domain/analyze",
                json=body,
                headers={"X-Operator-Name": "synthetic"},
            ).status_code
            == 422
        )


def test_http_raw_dispatch_and_lock(monkeypatch):
    from chaosgen.api.routes import lab_domain

    app = FastAPI()
    app.include_router(router)
    calls = []

    def analyze(**kwargs):
        calls.append(kwargs)
        return {
            "execution_authorized": False,
            "raw_proof": {"raw_transform_invoked": True},
        }

    monkeypatch.setattr(backend, "analyze_validation", analyze)
    body = {"input_mode": "raw_bundle", "bundle_id": "historical-v2-train-validation"}
    with TestClient(app) as client:
        result = client.post(
            "/v1/telemetry/lab-domain/analyze",
            json=body,
            headers={"X-Operator-Name": "synthetic"},
        )
        assert result.status_code == 200
        assert result.json()["raw_proof"]["raw_transform_invoked"]
        assert calls[0]["input_mode"] == "raw_bundle"
        lab_domain._analysis_lock.acquire()
        try:
            assert (
                client.post(
                    "/v1/telemetry/lab-domain/analyze",
                    json=body,
                    headers={"X-Operator-Name": "synthetic"},
                ).status_code
                == 409
            )
        finally:
            lab_domain._analysis_lock.release()


def test_raw_http_gateway_and_operator_auth_precede_processing(monkeypatch):
    monkeypatch.setenv("CHAOSGEN_GATEWAY_SECRET", "synthetic-only-gateway")
    app = FastAPI()
    app.include_router(router)
    monkeypatch.setattr(
        backend, "analyze_validation", lambda **kwargs: {"execution_authorized": False}
    )
    body = {"input_mode": "raw_bundle", "bundle_id": raw.BUNDLE_ID}
    url = "/v1/telemetry/lab-domain/analyze"
    with TestClient(app) as client:
        assert client.post(url, json=body).status_code == 401
        assert (
            client.post(
                url, json=body, headers={"X-Operator-Name": "synthetic"}
            ).status_code
            == 401
        )
        assert (
            client.post(
                url,
                json=body,
                headers={"X-Operator-Name": "synthetic", "X-Gateway-Secret": "wrong"},
            ).status_code
            == 401
        )
        assert (
            client.post(
                url,
                json=body,
                headers={
                    "X-Operator-Name": "synthetic",
                    "X-Gateway-Secret": "synthetic-only-gateway",
                },
            ).status_code
            == 200
        )


def test_golden_filename_alone_never_grants_read(monkeypatch, tmp_path):
    reader = raw.SealedReader(tmp_path, {})

    def forbidden(path):
        raise AssertionError("Unregistered file must not even be hashed")

    monkeypatch.setattr(raw, "sha", forbidden)
    with pytest.raises(ValueError, match="Unregistered"):
        reader.verify(
            {
                "path": str(tmp_path / "scratch/train-unregistered.parquet"),
                "sha256": "unregistered",
            }
        )
