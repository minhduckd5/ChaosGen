"""MS-LLM Settings UI — POST /v1/ai/check honesty fields."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from chaosgen.api.app import create_app
from chaosgen.config.settings import ChaosGenSettings
from chaosgen.orchestrator import ChaosOrchestrator

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

_HEADERS = {"X-Operator-Name": "ai-check-operator"}


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    path = tmp_path / ".env"
    monkeypatch.setattr("chaosgen.config.secrets._ENV_FILE", path)
    monkeypatch.setattr(
        "chaosgen.api.routes.ai.load_settings",
        lambda: ChaosGenSettings(llm_provider="openai", llm_model="gpt-4o"),
    )
    monkeypatch.setattr(
        "chaosgen.api.routes.ai.provider_credential_status",
        lambda _p: (False, "OPENAI_API_KEY not configured"),
    )
    app = create_app(orchestrator=ChaosOrchestrator(), mutating_lock=threading.Lock())
    with TestClient(app) as test_client:
        yield test_client


def test_ai_check_echoes_provider_model_never_key(client: TestClient) -> None:
    resp = client.post("/v1/ai/check", headers=_HEADERS, json={})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["provider"] == "openai"
    assert data["model"] == "gpt-4o"
    assert data["ok"] is False
    assert "OPENAI_API_KEY" in data["message"]
    assert "sk-" not in resp.text


def test_ai_check_requires_operator(client: TestClient) -> None:
    resp = client.post("/v1/ai/check", json={})
    assert resp.status_code == 401
