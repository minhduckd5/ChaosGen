"""Regression: GET masking must not corrupt inject.label_key on Save."""

from __future__ import annotations

import threading

import pytest

from chaosgen.api.app import create_app
from chaosgen.api.routes.settings import (
    _looks_like_mask_placeholder,
    _mask_sensitive_values,
    _restore_masked_placeholders,
)
from chaosgen.config.settings import ChaosGenSettings, InjectSettings
from chaosgen.orchestrator import ChaosOrchestrator

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

_HEADERS = {"X-Operator-Name": "mask-operator"}


@pytest.fixture
def client() -> TestClient:
    app = create_app(orchestrator=ChaosOrchestrator(), mutating_lock=threading.Lock())
    with TestClient(app) as test_client:
        yield test_client


def test_label_key_not_masked_on_get() -> None:
    data = {"inject": {"label_key": "app", "api_token": "secret-value"}}
    masked = _mask_sensitive_values(data)
    assert masked["inject"]["label_key"] == "app"
    assert masked["inject"]["api_token"] == "se******ue"


def test_restore_masked_label_key_placeholder() -> None:
    current = {"inject": {"label_key": "app"}}
    incoming = {"inject": {"label_key": "******"}}
    restored = _restore_masked_placeholders(incoming, current)
    assert restored["inject"]["label_key"] == "app"
    assert _looks_like_mask_placeholder("******")


def test_inject_settings_heals_star_mask() -> None:
    inj = InjectSettings(label_key="******")
    assert inj.label_key == "app"


def test_put_settings_does_not_persist_masked_label_key(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    saved: dict = {}
    monkeypatch.setattr(
        "chaosgen.api.routes.settings.load_settings",
        lambda: ChaosGenSettings(inject=InjectSettings(label_key="app")),
    )

    def _capture(settings: ChaosGenSettings, path=None) -> None:
        saved["label_key"] = settings.inject.label_key

    monkeypatch.setattr("chaosgen.api.routes.settings.save_settings", _capture)
    resp = client.put(
        "/v1/settings",
        json={"inject": {"label_key": "******", "enabled": True}},
        headers=_HEADERS,
    )
    assert resp.status_code == 200
    assert saved["label_key"] == "app"
