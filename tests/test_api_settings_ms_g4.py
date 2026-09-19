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


def test_gui_combo_lists_exclude_serverless() -> None:
    from chaosgen.gui.views.settings_view import _ARCH_VALUES, _ENV_VALUES

    assert "serverless" not in _ARCH_VALUES
    assert "serverless" not in _ENV_VALUES


def test_gui_on_save_blocks_legacy_serverless_before_persist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case GUI-H: _on_save rejects effective serverless; save_settings not called.

    Combo strip alone is insufficient — legacy YAML can still load serverless from
    disk. This calls SettingsView._on_save with that state retained after apply.
    """
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication, QMessageBox

    from chaosgen.gui.views.settings_view import SettingsView

    existing = QApplication.instance()
    if existing is None:
        QApplication([])

    legacy = ChaosGenSettings(
        hints=UserHints(
            architecture=ArchitectureType.SERVERLESS,
            environment=EnvironmentType.SERVERLESS,
        )
    )
    saved = {"called": False}
    warned = {"called": False}
    emitted = {"called": False}

    monkeypatch.setattr(
        "chaosgen.config.settings.load_settings",
        lambda: legacy,
    )
    monkeypatch.setattr(
        "chaosgen.config.settings.save_settings",
        lambda *a, **k: saved.__setitem__("called", True),
    )
    monkeypatch.setattr(
        "chaosgen.config.secrets.save_secret",
        lambda *a, **k: None,
    )
    monkeypatch.setattr(
        "chaosgen.config.secrets.delete_secret",
        lambda *a, **k: None,
    )
    monkeypatch.setattr(
        "chaosgen.config.secrets.load_secrets",
        lambda: {},
    )
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda *a, **k: warned.__setitem__("called", True) or QMessageBox.StandardButton.Ok,
    )

    view = SettingsView()
    # Retain disk serverless through apply (combo no longer offers the value).
    monkeypatch.setattr(view, "_apply_form_to_settings", lambda settings: None)
    view.settings_saved.connect(lambda: emitted.__setitem__("called", True))

    view._on_save()

    assert warned["called"] is True
    assert saved["called"] is False
    assert emitted["called"] is False
    assert UNSUPPORTED_EXECUTION_ENVIRONMENT in view._status.text()

    view.close()
    view.deleteLater()
    app = QApplication.instance()
    if app is not None:
        app.processEvents()
