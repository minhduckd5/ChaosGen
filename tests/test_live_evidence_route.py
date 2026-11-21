"""Live evidence analysis route with the collectors replaced by synthetic captures."""
import json
import time
from threading import Lock
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from chaosgen.api.routes import telemetry
from tests.test_http_evidence import BASE_START, OBS_START, evidence
from tests.test_telemetry_evidence import write_capture

HEADERS = {"X-Operator-Name": "synthetic"}
URL = "/v1/telemetry/analyze-live-evidence"


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.delenv("CHAOSGEN_GATEWAY_SECRET", raising=False)
    app = FastAPI()
    app.include_router(telemetry.router)
    app.state.orchestrator = SimpleNamespace(pending_experiments=[], set_audit_context=lambda **k: None)
    app.state.mutating_lock = Lock()
    with TestClient(app) as c:
        yield c


def _payload(tmp_path, errors=None):
    obs = json.loads(write_capture(tmp_path / "o.json", OBS_START, 5, peak_ticks=[4080, 4140]).read_text())
    base = json.loads(write_capture(tmp_path / "b.json", BASE_START, 60).read_text())
    return {"observations": [obs], "baseline": [base], "http": evidence(OBS_START, 5, errors=errors),
            "http_baseline": [evidence(BASE_START, 60)]}, {"observation_start": OBS_START}


def test_live_route_collects_then_analyzes_without_staging(client, monkeypatch, tmp_path):
    calls = []
    def collect(minutes, hours, start=None):
        calls.append((minutes, hours))
        return _payload(tmp_path, errors={4080: 0.5, 4140: 0.5})
    monkeypatch.setattr(telemetry, "_collect_live_payload", collect)
    response = client.post(URL + "?observation_minutes=30&baseline_hours=12", headers=HEADERS)
    assert response.status_code == 200, response.text
    body = response.json()
    assert calls == [(30, 12)]
    assert body["analysis_mode"] == "evidence" and body["inspection_status"] == "not_requested"
    assert body["live_window"] == {"observation_start": OBS_START}
    triage = {row["service"]: row["triage"] for row in body["report"]["services"]}
    assert triage["adservice"]["verdict"] == "eligible" and triage["checkoutservice"]["verdict"] == "noise"
    assert client.app.state.orchestrator.pending_experiments == []


@pytest.mark.parametrize("error,status", [(OSError("down"), 503), (TimeoutError(), 503),
                                          (ValueError("Pod identity changed during the capture."), 409)])
def test_live_route_maps_collection_failures(client, monkeypatch, error, status):
    def collect(*_, **__):
        raise error
    monkeypatch.setattr(telemetry, "_collect_live_payload", collect)
    response = client.post(URL, headers=HEADERS)
    assert response.status_code == status
    assert not telemetry._CAPTURE_UPLOAD_LOCK.locked()


def test_live_route_uses_a_two_hour_baseline_unless_told_otherwise(client, monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(telemetry, "_collect_live_payload", lambda m, h, s=None: (calls.append((m, h)), _payload(tmp_path))[1])
    assert client.post(URL + "?observation_minutes=60", headers=HEADERS).status_code == 200
    assert calls == [(60, 2)] and telemetry.LIVE_BASELINE_HOURS == 2


def test_live_route_bounds_and_concurrency(client, monkeypatch):
    monkeypatch.setattr(telemetry, "_collect_live_payload", lambda *_, **__: pytest.fail("must not collect"))
    assert client.post(URL + "?observation_minutes=4", headers=HEADERS).status_code == 422
    assert client.post(URL + "?baseline_hours=25", headers=HEADERS).status_code == 422
    assert client.post(URL, headers={}).status_code == 401
    assert telemetry._CAPTURE_UPLOAD_LOCK.acquire(blocking=False)
    try:
        assert client.post(URL, headers=HEADERS).status_code == 429
    finally:
        telemetry._CAPTURE_UPLOAD_LOCK.release()


def test_a_specific_past_window_is_passed_through_and_labeled(client, monkeypatch, tmp_path):
    seen = []
    def collect(minutes, hours, start=None):
        seen.append((minutes, hours, start))
        payload, window = _payload(tmp_path)
        return payload, {**window, "window_kind": "specific" if start is not None else "lookback"}
    monkeypatch.setattr(telemetry, "_collect_live_payload", collect)
    start = (int(time.time()) - 3 * 86400) // 60 * 60
    response = client.post(URL + f"?observation_minutes=15&observation_start={start}", headers=HEADERS)
    assert response.status_code == 200, response.text
    assert seen == [(15, 2, start)] and response.json()["live_window"]["window_kind"] == "specific"
    assert client.post(URL, headers=HEADERS).json()["live_window"]["window_kind"] == "lookback"


def test_specific_window_is_validated_before_any_collection(client, monkeypatch):
    monkeypatch.setattr(telemetry, "_collect_live_payload", lambda *_, **__: pytest.fail("must not collect"))
    now = int(time.time())
    aligned = (now - 86400) // 60 * 60
    bad = {
        "unaligned": aligned + 7,
        "in the future": (now + 3600) // 60 * 60,
        "ends inside the settle gap": (now - 60) // 60 * 60,
        "older than retention": (now - 20 * 86400) // 60 * 60,
    }
    for label, start in bad.items():
        response = client.post(URL + f"?observation_minutes=15&observation_start={start}", headers=HEADERS)
        assert response.status_code == 422, label
    assert client.post(URL + "?observation_start=-5", headers=HEADERS).status_code == 422
