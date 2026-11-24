"""MS-B connect probes: saved target only, no caller URL, timeout is not a 500."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from chaosgen.api.app import create_app
from chaosgen.config.settings import ChaosGenSettings
from chaosgen.orchestrator import ChaosOrchestrator

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

_HEADERS = {"X-Operator-Name": "probe-operator"}
_SECRETS = ("BEGIN CERTIFICATE", "clusters:", "super-secret-token-xyz")


@pytest.fixture
def client() -> TestClient:
    app = create_app(orchestrator=ChaosOrchestrator(), mutating_lock=threading.Lock())
    with TestClient(app) as test_client:
        yield test_client


def _patch_saved(monkeypatch: pytest.MonkeyPatch, settings: ChaosGenSettings) -> None:
    monkeypatch.setattr("chaosgen.api.routes.connect.load_settings", lambda: settings)


def _kubeconfig(tmp_path: Path) -> Path:
    path = tmp_path / "kubeconfig"
    path.write_text(
        "\n".join(
            [
                "apiVersion: v1",
                "kind: Config",
                "current-context: lab",
                "clusters:",
                "- name: lab",
                "  cluster:",
                "    server: https://10.9.8.7:6443",
                "    certificate-authority-data: BEGIN CERTIFICATE secret-cert-body",
                "contexts:",
                "- name: lab",
                "  context:",
                "    cluster: lab",
                "    user: lab-user",
                "users:",
                "- name: lab-user",
                "  user:",
                "    token: super-secret-token-xyz",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return path


def test_override_body_does_not_dial_or_stat(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    dialed: list[str] = []
    stated: list[str] = []

    def _dial(target: str, timeout: float) -> bool:
        dialed.append(target)
        return True

    def _stat(path: str) -> bool:
        stated.append(path)
        return True

    monkeypatch.setattr("chaosgen.api.routes.connect.dial_saved_endpoint", _dial)
    monkeypatch.setattr("chaosgen.api.routes.connect.stat_saved_path", _stat)
    _patch_saved(
        monkeypatch,
        ChaosGenSettings(
            connect={
                "docker": {"host": "tcp://saved-docker:2375", "compose_file": "C:/saved/compose.yml"},
                "kubernetes": {"kubeconfig": "C:/saved/kubeconfig"},
                "broker": {"type": "kafka", "bootstrap": "saved-broker:9092"},
                "toxiproxy": {"api_url": "http://saved-toxi:8474"},
            }
        ),
    )

    cases = [
        ("/v1/connect/docker/test", {"host": "http://169.254.169.254", "compose_file": "C:/caller/secret.yml"}),
        ("/v1/connect/kubernetes/test", {"url": "https://169.254.169.254", "kubeconfig": "C:/caller/kube"}),
        ("/v1/connect/broker/test", {"bootstrap": "http://169.254.169.254:9092", "admin_api_url": "http://evil"}),
        ("/v1/connect/toxiproxy/test", {"host": "http://169.254.169.254", "api_url": "http://evil:8474"}),
    ]
    for path, body in cases:
        resp = client.post(path, json=body, headers=_HEADERS)
        assert resp.status_code == 422, resp.text
        assert resp.json()["detail"] == "arbitrary_endpoint_rejected"
    assert dialed == []
    assert stated == []
    assert "169.254.169.254" not in stated


def test_empty_body_probes_saved_target_only(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    dialed: list[str] = []
    stated: list[str] = []
    compose = tmp_path / "saved-compose.yml"
    compose.write_text("services: {}\n", encoding="utf-8")
    kube = _kubeconfig(tmp_path)

    def _dial(target: str, timeout: float) -> bool:
        dialed.append(target)
        return True

    def _stat(path: str) -> bool:
        stated.append(path)
        return Path(path).is_file()

    monkeypatch.setattr("chaosgen.api.routes.connect.dial_saved_endpoint", _dial)
    monkeypatch.setattr("chaosgen.api.routes.connect.stat_saved_path", _stat)
    _patch_saved(
        monkeypatch,
        ChaosGenSettings(
            connect={
                "docker": {"host": "tcp://saved-docker:2375", "compose_file": str(compose)},
                "kubernetes": {"kubeconfig": str(kube), "context": "lab"},
                "broker": {
                    "type": "kafka",
                    "bootstrap": "saved-broker:9092",
                    "admin_api_url": "http://saved-admin:9644",
                },
                "toxiproxy": {"api_url": "http://saved-toxi:8474"},
            }
        ),
    )

    docker = client.post("/v1/connect/docker/test", headers=_HEADERS)
    assert docker.status_code == 200
    assert docker.json()["ok"] is True
    assert docker.json()["target"] == "saved-docker-host"
    assert "tcp://saved-docker:2375" not in docker.text
    assert dialed == ["tcp://saved-docker:2375"]
    assert stated == [str(compose)]

    k8s = client.post("/v1/connect/kubernetes/test", headers=_HEADERS)
    assert k8s.status_code == 200
    assert k8s.json()["target"] == "lab"
    assert dialed[-1] == "https://10.9.8.7:6443"
    for secret in _SECRETS:
        assert secret not in k8s.text

    broker = client.post("/v1/connect/broker/test", json={"use": "admin"}, headers=_HEADERS)
    assert broker.status_code == 200
    assert broker.json()["target"] == "kafka"
    assert dialed[-1] == "http://saved-admin:9644"
    assert "http://saved-admin:9644" not in broker.text

    toxi = client.post("/v1/connect/toxiproxy/test", headers=_HEADERS)
    assert toxi.status_code == 200
    assert toxi.json()["target"] == "saved toxiproxy"
    assert dialed[-1] == "http://saved-toxi:8474"


def test_timeout_is_ok_false_not_500(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    stated: list[str] = []

    def _slow(target: str, timeout: float) -> bool:
        time.sleep(0.4)
        return True

    monkeypatch.setattr("chaosgen.api.routes.connect.PROBE_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr("chaosgen.api.routes.connect.dial_saved_endpoint", _slow)
    monkeypatch.setattr("chaosgen.api.routes.connect.stat_saved_path", lambda path: stated.append(path) or True)
    _patch_saved(
        monkeypatch,
        ChaosGenSettings(connect={"docker": {"host": "tcp://saved-docker:2375", "compose_file": "C:/saved/compose.yml"}}),
    )

    resp = client.post("/v1/connect/docker/test", headers=_HEADERS)
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert body["message"] == "timeout"
    assert stated == []


def test_missing_operator_is_401(client: TestClient) -> None:
    resp = client.post("/v1/connect/docker/test", json={})
    assert resp.status_code == 401


def test_missing_gateway_secret_is_401(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHAOSGEN_GATEWAY_SECRET", "expected-secret")
    resp = client.post("/v1/connect/docker/test", headers=_HEADERS)
    assert resp.status_code == 401


def test_probe_does_not_persist_or_emit_audit(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    writes: list[str] = []

    def _save(*_args, **_kwargs):
        writes.append("save")

    def _audit(*_args, **_kwargs):
        writes.append("audit")

    monkeypatch.setattr("chaosgen.config.settings.save_settings", _save)
    monkeypatch.setattr("chaosgen.storage.audit.emit_best_effort", _audit)
    monkeypatch.setattr("chaosgen.storage.atomic_io.append_jsonl_line", _audit)
    monkeypatch.setattr("chaosgen.api.routes.connect.dial_saved_endpoint", lambda target, timeout: False)
    _patch_saved(monkeypatch, ChaosGenSettings(connect={"docker": {"host": "tcp://saved-docker:2375"}}))

    resp = client.post("/v1/connect/docker/test", headers=_HEADERS)
    assert resp.status_code == 200
    assert resp.json()["ok"] is False
    assert resp.json()["message"] == "unreachable"
    assert writes == []


def test_missing_saved_field_is_422(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_saved(monkeypatch, ChaosGenSettings())
    resp = client.post("/v1/connect/toxiproxy/test", headers=_HEADERS)
    assert resp.status_code == 422


def test_unknown_kube_context_is_422(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    kube = _kubeconfig(tmp_path)
    _patch_saved(monkeypatch, ChaosGenSettings(connect={"kubernetes": {"kubeconfig": str(kube)}}))
    resp = client.post("/v1/connect/kubernetes/test", json={"context": "not-saved"}, headers=_HEADERS)
    assert resp.status_code == 422


def test_put_mirrors_connect_kubeconfig_into_inject(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    captured: dict[str, ChaosGenSettings] = {}

    monkeypatch.setattr("chaosgen.api.routes.settings.load_settings", lambda: ChaosGenSettings())

    def _save(settings: ChaosGenSettings, path: str | None = None) -> None:
        captured["settings"] = settings

    monkeypatch.setattr("chaosgen.api.routes.settings.save_settings", _save)
    kube = str(tmp_path / "kubeconfig")
    resp = client.put(
        "/v1/settings",
        json={"connect": {"kubernetes": {"kubeconfig": kube, "default_namespace": "boutique", "context": "lab"}}},
        headers=_HEADERS,
    )
    assert resp.status_code == 200, resp.text
    saved = captured["settings"]
    assert saved.inject.kubeconfig == kube
    assert saved.inject.default_namespace == "boutique"
    assert saved.inject.context == "lab"
    assert saved.inject.enabled is True
