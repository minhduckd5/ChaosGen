"""Bounded synthetic upload transport; no lab data or model deserialization."""
import json
from pathlib import Path
from threading import Lock
from types import SimpleNamespace

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest

from chaosgen.api.routes import telemetry
from chaosgen.config.settings import ChaosGenSettings
from chaosgen.ml import adaptive_selection

BODY = json.dumps({"schema": "lab-candidate-numeric-capture/1"})
HEADERS = {"Content-Type": "application/json", "X-Operator-Name": "synthetic",
           "X-Capture-Provenance": "synthetic-lab-aggregates"}


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(telemetry.tempfile, "tempdir", str(tmp_path))
    monkeypatch.delenv("CHAOSGEN_GATEWAY_SECRET", raising=False)
    app = FastAPI()
    app.include_router(telemetry.router)
    app.state.orchestrator = SimpleNamespace(pending_experiments=[], set_audit_context=lambda **k: None)
    app.state.mutating_lock = Lock()
    with TestClient(app) as client:
        yield client
    assert not list(tmp_path.glob("chaosgen-capture-*"))


@pytest.mark.parametrize("refuse", [False, True])
def test_upload_reuses_adaptive_analyze_and_always_removes_capture(client, monkeypatch, refuse):
    paths = []
    def analyze(payload, **kwargs):
        path = Path(payload.export_path); paths.append(path)
        assert path.read_text() == BODY
        assert payload.analysis_mode == "adaptive" and payload.source == "export"
        assert not payload.generate_scenarios and kwargs["force"] is False
        if refuse:
            raise HTTPException(422, "UNSUPPORTED_PROFILE: NO_REGISTERED_BUNDLES")
        return {"analyzed": True, "candidate_details": {"selection": {"reason": "KEEP_CURRENT"}}}
    monkeypatch.setattr(telemetry, "telemetry_analyze", analyze)
    result = client.post("/v1/telemetry/analyze-capture", content=BODY, headers=HEADERS)
    assert result.status_code == (422 if refuse else 200)
    assert len(paths) == 1 and not paths[0].exists()


@pytest.mark.parametrize("case,status", [("operator", 401), ("gateway", 401), ("provenance", 422),
    ("mime", 415), ("json", 422), ("schema", 422), ("size", 413)])
def test_upload_rejects_unsafe_or_invalid_requests(client, monkeypatch, case, status):
    headers = HEADERS.copy(); body = BODY
    if case == "operator": headers.pop("X-Operator-Name")
    elif case == "gateway": monkeypatch.setenv("CHAOSGEN_GATEWAY_SECRET", "synthetic-secret")
    elif case == "provenance": headers.pop("X-Capture-Provenance")
    elif case == "mime": headers["Content-Type"] = "text/plain"
    elif case == "json": body = "not-json"
    elif case == "schema": body = '{}'
    elif case == "size": monkeypatch.setattr(telemetry, "MAX_CAPTURE_UPLOAD_BYTES", 8)
    def forbidden(*args, **kwargs):
        pytest.fail("Rejected uploads must not reach Analyze")
    monkeypatch.setattr(telemetry, "telemetry_analyze", forbidden)
    result = client.post("/v1/telemetry/analyze-capture", content=body, headers=headers)
    assert result.status_code == status


def test_real_empty_registry_refusal_survives_upload(client, monkeypatch, tmp_path):
    monkeypatch.setattr(adaptive_selection, "REGISTRY_PATH", tmp_path / "missing-registry.json")
    monkeypatch.setattr(telemetry, "load_settings", lambda: ChaosGenSettings())
    monkeypatch.setattr(telemetry, "resolve_prometheus_url", lambda: "")
    monkeypatch.setattr(telemetry, "resolve_loki_url", lambda: "")
    result = client.post("/v1/telemetry/analyze-capture", content=BODY, headers=HEADERS)
    assert result.status_code == 422
    assert result.json()["detail"] == "UNSUPPORTED_PROFILE: NO_REGISTERED_BUNDLES"


def test_concurrent_capture_is_rejected_without_reading_or_queueing(client):
    assert telemetry._CAPTURE_UPLOAD_LOCK.acquire(blocking=False)
    try:
        response = client.post("/v1/telemetry/analyze-capture", content=BODY, headers=HEADERS)
        assert response.status_code == 429
    finally:
        telemetry._CAPTURE_UPLOAD_LOCK.release()


def test_upload_timeout_removes_temp_capture_and_releases_slot(client, monkeypatch):
    async def timeout(self):
        raise TimeoutError("synthetic upload timeout")
        yield b""
    monkeypatch.setattr(telemetry.Request, "stream", timeout)
    response = client.post("/v1/telemetry/analyze-capture", content=BODY, headers=HEADERS)
    assert response.status_code == 408
    assert not telemetry._CAPTURE_UPLOAD_LOCK.locked()
