"""MS-LLM-Secrets Slice 1.5 — allowlisted GET/PUT /v1/secrets."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from chaosgen.api.app import create_app
from chaosgen.orchestrator import ChaosOrchestrator

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

_HEADERS = {"X-Operator-Name": "secrets-operator"}


@pytest.fixture
def secrets_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / ".env"
    monkeypatch.setattr("chaosgen.config.secrets._ENV_FILE", path)
    monkeypatch.setattr("chaosgen.config.secrets.SECRETS_FILE", path)
    # paths module may also be referenced
    monkeypatch.setattr("chaosgen.config.paths.SECRETS_FILE", path)
    return path


@pytest.fixture
def client(secrets_file: Path) -> TestClient:
    app = create_app(orchestrator=ChaosOrchestrator(), mutating_lock=threading.Lock())
    with TestClient(app) as test_client:
        yield test_client


class TestGetSecrets:
    def test_missing_operator_401(self, client: TestClient) -> None:
        resp = client.get("/v1/secrets")
        assert resp.status_code == 401

    def test_gateway_secret_required_when_configured(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("CHAOSGEN_GATEWAY_SECRET", "expected-secret")
        resp = client.get("/v1/secrets", headers=_HEADERS)
        assert resp.status_code == 401

    def test_ollama_url_absent_is_set_false_despite_runtime_default(
        self, client: TestClient, secrets_file: Path
    ) -> None:
        # File exists but no OLLAMA_URL — load_secrets() would still default URL
        secrets_file.write_text("OPENAI_API_KEY=sk-test-never-leak\n", encoding="utf-8")
        resp = client.get("/v1/secrets", headers=_HEADERS)
        assert resp.status_code == 200, resp.text
        by_key = {item["key"]: item for item in resp.json()["secrets"]}
        assert by_key["OLLAMA_URL"]["is_set"] is False
        assert "value" not in by_key["OLLAMA_URL"] or by_key["OLLAMA_URL"].get("value") in (
            None,
            "",
        )

    def test_get_never_returns_api_key_material(
        self, client: TestClient, secrets_file: Path
    ) -> None:
        secrets_file.write_text(
            "OPENAI_API_KEY=sk-live-secret-abc123\n"
            "ANTHROPIC_API_KEY=sk-ant-secret-xyz\n"
            "GROQ_API_KEY=gsk-secret-999\n"
            "OLLAMA_URL=http://127.0.0.1:11434\n"
            "OPENAI_BASE_URL=https://api.openai.com/v1\n",
            encoding="utf-8",
        )
        resp = client.get("/v1/secrets", headers=_HEADERS)
        assert resp.status_code == 200
        body = resp.text
        assert "sk-live-secret-abc123" not in body
        assert "sk-ant-secret-xyz" not in body
        assert "gsk-secret-999" not in body
        data = resp.json()
        by_key = {item["key"]: item for item in data["secrets"]}
        for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GROQ_API_KEY"):
            assert by_key[key]["is_set"] is True
            assert "value" not in by_key[key] or by_key[key].get("value") is None
        assert by_key["OLLAMA_URL"]["is_set"] is True
        assert by_key["OLLAMA_URL"]["value"] == "http://127.0.0.1:11434"
        assert by_key["OPENAI_BASE_URL"]["is_set"] is True
        assert by_key["OPENAI_BASE_URL"]["value"] == "https://api.openai.com/v1"
        assert len(data["secrets"]) == 6

    def test_inspection_credential_persists_and_is_redacted(self, client: TestClient, monkeypatch) -> None:
        key = "CHAOSGEN_INSPECTION_API_KEY"
        monkeypatch.delenv(key, raising=False)
        headers = {"X-Operator-Name": "synthetic"}
        response = client.put("/v1/secrets", headers=headers, json={key: "synthetic-inspection-key"})
        assert response.status_code == 200
        assert response.json()["updated_keys"] == [key]
        assert "synthetic-inspection-key" not in response.text
        monkeypatch.delenv(key, raising=False)
        readback = client.get("/v1/secrets", headers=headers)
        assert readback.status_code == 200
        assert any(entry == {"key": key, "is_set": True, "value": None} for entry in readback.json()["secrets"])


class TestPutSecrets:
    def test_unknown_key_422(self, client: TestClient) -> None:
        resp = client.put(
            "/v1/secrets",
            json={"PROMETHEUS_TOKEN": "should-reject"},
            headers=_HEADERS,
        )
        assert resp.status_code == 422

    def test_put_acquires_mutating_lock(
        self, secrets_file: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Locked decision: PUT holds in-process MutatingLockDep (not settings 409)."""
        acquired = {"n": 0}

        class TrackingLock:
            def __enter__(self) -> "TrackingLock":
                acquired["n"] += 1
                return self

            def __exit__(self, *_a: object) -> None:
                return None

        app = create_app(
            orchestrator=ChaosOrchestrator(),
            mutating_lock=TrackingLock(),  # type: ignore[arg-type]
        )
        with TestClient(app) as client:
            resp = client.put(
                "/v1/secrets",
                json={"OLLAMA_URL": "http://lock-test:11434"},
                headers=_HEADERS,
            )
        assert resp.status_code == 200, resp.text
        assert acquired["n"] == 1

    def test_put_empty_keeps_previous(
        self, client: TestClient, secrets_file: Path
    ) -> None:
        secrets_file.write_text("OPENAI_API_KEY=keep-me\n", encoding="utf-8")
        resp = client.put(
            "/v1/secrets",
            json={"OPENAI_API_KEY": "   ", "OLLAMA_URL": ""},
            headers=_HEADERS,
        )
        assert resp.status_code == 200, resp.text
        assert "OPENAI_API_KEY=keep-me" in secrets_file.read_text(encoding="utf-8")

    def test_put_nonempty_updates(
        self, client: TestClient, secrets_file: Path
    ) -> None:
        secrets_file.write_text("OPENAI_API_KEY=old\n", encoding="utf-8")
        resp = client.put(
            "/v1/secrets",
            json={
                "OPENAI_API_KEY": "new-key-value",
                "OLLAMA_URL": "http://ollama.lab:11434",
            },
            headers=_HEADERS,
        )
        assert resp.status_code == 200, resp.text
        text = secrets_file.read_text(encoding="utf-8")
        assert "OPENAI_API_KEY=new-key-value" in text
        assert "OLLAMA_URL=http://ollama.lab:11434" in text
        # Response must not echo the new API key
        assert "new-key-value" not in resp.text

    def test_put_missing_operator_401(self, client: TestClient) -> None:
        resp = client.put("/v1/secrets", json={"OLLAMA_URL": "http://x"})
        assert resp.status_code == 401
