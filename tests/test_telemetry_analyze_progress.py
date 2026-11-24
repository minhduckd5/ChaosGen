"""Analyze progress store + lock-free progress endpoint."""

from __future__ import annotations

import threading

import pytest

from chaosgen.api.app import create_app
from chaosgen.api.telemetry_progress import clear_progress, get_progress, set_progress
from chaosgen.orchestrator import ChaosOrchestrator

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture
def client() -> TestClient:
    orch = ChaosOrchestrator()
    app = create_app(orchestrator=orch, mutating_lock=threading.Lock())
    with TestClient(app) as test_client:
        yield test_client


def test_progress_store_seq_increments():
    clear_progress()
    assert get_progress()["phase"] == "idle"
    set_progress("Collecting…", phase="collect")
    a = get_progress()
    assert a["message"] == "Collecting…"
    assert a["seq"] == 1
    set_progress("Detecting…", phase="detect")
    b = get_progress()
    assert b["seq"] == 2
    assert b["message"] == "Detecting…"


def test_analyze_progress_endpoint(client: TestClient):
    clear_progress()
    set_progress("Engineering features…", phase="features")
    resp = client.get("/v1/telemetry/analyze/progress")
    assert resp.status_code == 200
    body = resp.json()
    assert body["message"] == "Engineering features…"
    assert body["phase"] == "features"
    assert body["seq"] >= 1
