"""MS-G4: reject effective serverless on PUT /v1/settings before persist."""

from __future__ import annotations

import threading

import pytest

from chaosgen.api.app import create_app
from chaosgen.config.connect_routing import UNSUPPORTED_EXECUTION_ENVIRONMENT
from chaosgen.config.settings import ChaosGenSettings, UserHints
from chaosgen.orchestrator import ChaosOrchestrator
from chaosgen.schemas.discovery import ArchitectureType, EnvironmentType

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

_HEADERS = {"X-Operator-Name": "g4-operator"}


@pytest.fixture
def client() -> TestClient:
    app = create_app(orchestrator=ChaosOrchestrator(), mutating_lock=threading.Lock())
    with TestClient(app) as test_client:
        yield test_client


def test_put_rejects_explicit_serverless_environment(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Case A — path 1
    saved = {"called": False}
    monkeypatch.setattr(
        "chaosgen.api.routes.settings.load_settings",
        lambda: ChaosGenSettings(),
    )
    monkeypatch.setattr(
        "chaosgen.api.routes.settings.save_settings",
        lambda *a, **k: saved.__setitem__("called", True),
    )
    resp = client.put(
        "/v1/settings",
        json={
            "hints": {
                "architecture": "microservices",
                "environment": "serverless",
            }
        },
        headers=_HEADERS,
    )
    assert resp.status_code == 422
    assert resp.json()["detail"] == UNSUPPORTED_EXECUTION_ENVIRONMENT
    assert saved["called"] is False


def test_put_rejects_architecture_serverless_with_null_environment(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Case B — path 2 (effective default)
    saved = {"called": False}
    monkeypatch.setattr(
        "chaosgen.api.routes.settings.load_settings",
        lambda: ChaosGenSettings(),
    )
    monkeypatch.setattr(
        "chaosgen.api.routes.settings.save_settings",
        lambda *a, **k: saved.__setitem__("called", True),
    )
    resp = client.put(
        "/v1/settings",
        json={"hints": {"architecture": "serverless", "environment": None}},
        headers=_HEADERS,
    )
    assert resp.status_code == 422
    assert resp.json()["detail"] == UNSUPPORTED_EXECUTION_ENVIRONMENT
    assert saved["called"] is False


def test_put_allows_kubernetes(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    # Case C
    captured: dict[str, ChaosGenSettings] = {}
    monkeypatch.setattr(
        "chaosgen.api.routes.settings.load_settings",
        lambda: ChaosGenSettings(),
    )
    monkeypatch.setattr(
        "chaosgen.api.routes.settings.save_settings",
        lambda settings, path=None: captured.__setitem__("settings", settings),
    )
    resp = client.put(
        "/v1/settings",
        json={
            "hints": {
                "architecture": "microservices",
                "environment": "kubernetes",
            }
        },
        headers=_HEADERS,
    )
    assert resp.status_code == 200, resp.text
    assert captured["settings"].hints.environment == EnvironmentType.KUBERNETES


def test_put_allows_docker_compose(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Case D
    captured: dict[str, ChaosGenSettings] = {}
    monkeypatch.setattr(
        "chaosgen.api.routes.settings.load_settings",
        lambda: ChaosGenSettings(),
    )
    monkeypatch.setattr(
        "chaosgen.api.routes.settings.save_settings",
        lambda settings, path=None: captured.__setitem__("settings", settings),
    )
    resp = client.put(
        "/v1/settings",
        json={"hints": {"environment": "docker_compose"}},
        headers=_HEADERS,
    )
    assert resp.status_code == 200, resp.text
    assert captured["settings"].hints.environment == EnvironmentType.DOCKER_COMPOSE


def test_put_sticky_reject_when_legacy_serverless_on_disk(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Case H — intentional sticky reject: unrelated field change still 422
    legacy = ChaosGenSettings(
        hints=UserHints(
            architecture=ArchitectureType.SERVERLESS,
            environment=EnvironmentType.SERVERLESS,
        )
    )
    saved = {"called": False}
    monkeypatch.setattr("chaosgen.api.routes.settings.load_settings", lambda: legacy)
    monkeypatch.setattr(
        "chaosgen.api.routes.settings.save_settings",
        lambda *a, **k: saved.__setitem__("called", True),
    )
    resp = client.put(
        "/v1/settings",
        json={"developer_mode": True},
        headers=_HEADERS,
    )
    assert resp.status_code == 422
    assert resp.json()["detail"] == UNSUPPORTED_EXECUTION_ENVIRONMENT
    assert saved["called"] is False


