"""On-demand profile tunnel: config, login-file checks, lease/idle lifecycle and routes. No network is used."""
import json
import urllib.parse
from threading import Lock
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from chaosgen.api.routes import telemetry
from chaosgen.modules import profile_tunnel as pt

HEADERS = {"X-Operator-Name": "synthetic"}
PROFILE_ID = "5c4001a1b2c3"
TUNNEL = {"enabled": True, "login_file": "C:/lab/login.json", "node": "master", "idle_minutes": 5,
          "observer_namespace": "lab-obs-monolith", "observer_service": "prometheus-query", "observer_port": 443}


def saved(**tunnel):
    from tests.test_k8s_profile_evidence import monolith

    return {**monolith(), "kubeconfig": "C:/kube/school.yaml", "context": "school", "tunnel": {**TUNNEL, **tunnel}}


class FakeParts:
    opened = 0

    def __init__(self, config):
        FakeParts.opened += 1
        self.api_port = 40000
        self.up = True
        self.closed = False

    def alive(self):
        return self.up and not self.closed

    def close(self):
        self.closed = True


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def manager():
    FakeParts.opened = 0
    clock = Clock()
    m = pt.TunnelManager(opener=FakeParts, clock=clock, reap_every_s=3600)
    m.clock = clock
    yield m
    m.close_all()


def test_config_reads_the_profile_and_its_prometheus_port():
    config = pt.config_from_profile(saved())
    assert config.local_port == 19443 and config.namespace == "lab-obs-monolith" and config.service == "prometheus-query"
    assert config.kubeconfig == "C:/kube/school.yaml" and config.context == "school" and config.idle_minutes == 5
    assert pt.config_from_profile(saved(enabled=False)) is None


@pytest.mark.parametrize("change, words", [
    ({"prometheus_url": "https://10.0.0.5:9090"}, "127.0.0.1"),
    ({"tunnel": {**TUNNEL, "login_file": " "}}, "login file"),
    ({"tunnel": {**TUNNEL, "observer_namespace": ""}}, "namespace"),
])
def test_half_set_up_tunnels_are_refused(change, words):
    with pytest.raises(pt.TunnelConfigError, match=words):
        pt.config_from_profile({**saved(), **change})


def test_login_file_shape_is_checked_without_echoing_passwords(tmp_path):
    with pytest.raises(pt.TunnelConfigError, match="not found"):
        pt.read_login(str(tmp_path / "missing.json"), "master")
    bad = tmp_path / "login.json"
    bad.write_text(json.dumps({"jump_host": {"host": "198.51.100.7", "username": "u", "password": "s3cret-jump"},
                               "nodes": {"master": {"host": "192.0.2.10", "username": "m", "password": ""}}}))
    with pytest.raises(pt.TunnelConfigError) as caught:
        pt.read_login(str(bad), "master")
    assert "nodes.master" in str(caught.value) and "s3cret" not in str(caught.value)
    good = tmp_path / "good.json"
    good.write_text(json.dumps({"jump_host": {"host": "198.51.100.7", "port": 22, "username": "u", "password": "p"},
                                "nodes": {"master": {"host": "192.0.2.10", "username": "m", "password": "q"}}}))
    jump, node = pt.read_login(str(good), "master")
    assert jump["host"] == "198.51.100.7" and node["host"] == "192.0.2.10"


def test_api_certificate_name_comes_from_the_kubeconfig(tmp_path):
    def kubeconfig(cluster):
        path = tmp_path / "kc.yaml"
        path.write_text(json.dumps({"current-context": "school",
                                    "contexts": [{"name": "school", "context": {"cluster": "c"}}],
                                    "clusters": [{"name": "c", "cluster": cluster}]}))
        return str(path)
    assert pt.kubeconfig_tls_name(kubeconfig({"server": "https://192.0.2.10:6443"}), None) == "192.0.2.10"
    # kubectl forgets the kubeconfig's tls-server-name once --server is overridden, so it is passed back explicitly.
    assert pt.kubeconfig_tls_name(kubeconfig({"server": "https://127.0.0.1:16443", "tls-server-name": "kubernetes"}), "school") == "kubernetes"
    with pytest.raises(pt.TunnelConfigError):
        pt.kubeconfig_tls_name(kubeconfig({"server": "x"}), "other")


def test_lease_opens_once_and_closes_only_after_idle_minutes(manager):
    config = pt.config_from_profile(saved())
    with manager.lease(config):
        with manager.lease(config):
            assert manager.status(config.profile_id)["in_use"] == 2
        manager.clock.now += 3600
        manager.reap()
        assert manager.status(config.profile_id)["state"] == "up", "a held tunnel never idles out"
    assert FakeParts.opened == 1
    row = manager.status(config.profile_id)
    assert row["state"] == "up" and row["closes_in_seconds"] == 300
    manager.clock.now += 299
    manager.reap()
    assert manager.status(config.profile_id)["state"] == "up"
    manager.clock.now += 1
    manager.reap()
    assert manager.status(config.profile_id)["state"] == "idle"
    with manager.lease(config):
        pass
    assert FakeParts.opened == 2


def test_dropped_tunnel_is_reported_then_reopened(manager):
    config = pt.config_from_profile(saved())
    manager.open(config)
    manager._tunnels[config.profile_id]._parts.up = False
    row = manager.status(config.profile_id)
    assert row["state"] == "failed" and "dropped" in row["error"]
    manager.open(config)
    assert manager.status(config.profile_id)["state"] == "up" and FakeParts.opened == 2


def test_open_failure_is_kept_as_a_readable_state():
    def refuse(config):
        raise pt.TunnelError("The jump host refused the login.")
    m = pt.TunnelManager(opener=refuse, reap_every_s=3600)
    config = pt.config_from_profile(saved())
    with pytest.raises(pt.TunnelError):
        with m.lease(config):
            pass
    row = m.status(config.profile_id)
    assert row["state"] == "failed" and row["error"] == "The jump host refused the login." and row["in_use"] == 0
    def crash(config):
        raise ValueError("password=hunter2")
    m2 = pt.TunnelManager(opener=crash, reap_every_s=3600)
    with pytest.raises(pt.TunnelError) as caught:
        m2.open(config)
    assert "hunter2" not in str(caught.value) and "hunter2" not in str(m2.status(config.profile_id))
    m.close_all(), m2.close_all()


def test_close_is_refused_while_in_use_and_settings_change_replaces_the_tunnel(manager):
    config = pt.config_from_profile(saved())
    with manager.lease(config):
        with pytest.raises(pt.TunnelError, match="in use"):
            manager.close(config.profile_id)
        with pytest.raises(pt.TunnelError, match="changed"):
            manager.open(pt.config_from_profile(saved(idle_minutes=10)))
    first = manager._tunnels[config.profile_id]._parts
    manager.open(pt.config_from_profile(saved(idle_minutes=10)))
    assert first.closed and manager.status(config.profile_id)["idle_minutes"] == 10
    assert manager.close(config.profile_id)["state"] == "idle"


def test_login_file_path_is_not_masked_by_the_settings_api():
    from chaosgen.api.routes.settings import _is_sensitive_config_key
    from chaosgen.config.settings import ChaosGenSettings

    assert not _is_sensitive_config_key("login_file")
    document = ChaosGenSettings.model_validate({"connect": {"kubernetes_profiles": [saved()]}})
    assert document.connect.kubernetes_profiles[0].tunnel.login_file == "C:/lab/login.json"
    with pytest.raises(ValueError):
        ChaosGenSettings.model_validate({"connect": {"kubernetes_profiles": [saved(observer_namespace="Lab Obs")]}})


@pytest.fixture
def client(monkeypatch, manager):
    from chaosgen.config import secrets
    from chaosgen.config import settings as config

    monkeypatch.delenv("CHAOSGEN_GATEWAY_SECRET", raising=False)
    document = config.ChaosGenSettings.model_validate({"connect": {"kubernetes_profiles": [saved()]}})
    monkeypatch.setattr(config, "load_settings", lambda: document)
    monkeypatch.setattr(secrets, "read_secrets_file", lambda: {})
    monkeypatch.setattr(pt, "TUNNELS", manager)
    app = FastAPI()
    app.include_router(telemetry.router)
    app.state.orchestrator = SimpleNamespace(pending_experiments=[], set_audit_context=lambda **k: None)
    app.state.mutating_lock = Lock()
    with TestClient(app) as c:
        yield c


def test_routes_list_open_and_close_the_tunnel(client):
    from tests.test_k8s_profile_evidence import PROFILE

    rows = client.get("/v1/telemetry/tunnels", headers=HEADERS).json()["tunnels"]
    assert rows == [{**rows[0], "profile_id": PROFILE, "state": "idle", "name": "school monolith"}]
    opened = client.post(f"/v1/telemetry/systems/{PROFILE}/tunnel/open", headers=HEADERS).json()
    assert opened["state"] == "up" and opened["local_port"] == 19443
    assert client.get("/v1/telemetry/tunnels", headers=HEADERS).json()["tunnels"][0]["state"] == "up"
    assert client.post(f"/v1/telemetry/systems/{PROFILE}/tunnel/close", headers=HEADERS).json()["state"] == "idle"
    assert client.post("/v1/telemetry/systems/000000000001/tunnel/open", headers=HEADERS).status_code == 404


def test_profile_test_holds_the_tunnel_while_it_queries(client, monkeypatch, manager):
    from chaosgen.ingestion import live_evidence
    from tests.test_k8s_profile_evidence import PROFILE

    seen = []
    def vector(self, expression, at=None):
        seen.append(manager.status(PROFILE)["in_use"])
        return [{"metric": {}, "value": [0, "1"]}]
    monkeypatch.setattr(live_evidence.Prometheus, "vector", vector)
    monkeypatch.setattr("chaosgen.config.secrets.read_profile_password", lambda _id: "synthetic")
    body = client.post(f"/v1/telemetry/systems/{PROFILE}/test", headers=HEADERS).json()
    assert body["ok"] is True and seen and all(n == 1 for n in seen)
    assert manager.status(PROFILE)["in_use"] == 0 and manager.status(PROFILE)["state"] == "up"


def test_profile_test_reports_a_tunnel_that_does_not_open(client, monkeypatch):
    from tests.test_k8s_profile_evidence import PROFILE

    def refuse(config):
        raise pt.TunnelError("The cluster node refused the login.")
    monkeypatch.setattr(pt, "TUNNELS", pt.TunnelManager(opener=refuse, reap_every_s=3600))
    monkeypatch.setattr("chaosgen.config.secrets.read_profile_password", lambda _id: "synthetic")
    response = client.post(f"/v1/telemetry/systems/{PROFILE}/test", headers=HEADERS)
    assert response.status_code == 503 and "refused the login" in response.json()["detail"]


def test_loki_url_adds_a_second_forward_over_the_same_session():
    config = pt.config_from_profile({**saved(), "loki_url": "https://127.0.0.1:19290"})
    assert config.forwards() == [("prometheus-query", 443, 19443), ("loki-query", 443, 19290)]
    assert pt.config_from_profile({**saved(loki_service=""), "loki_url": "https://127.0.0.1:19290"}).extra == ()
    assert pt.config_from_profile(saved()).extra == ()
    with pytest.raises(pt.TunnelConfigError, match="different local ports"):
        pt.config_from_profile({**saved(), "loki_url": "https://127.0.0.1:19443"})
    with pytest.raises(pt.TunnelConfigError, match="Loki URL"):
        pt.config_from_profile({**saved(), "loki_url": "https://10.0.0.5:3100"})


def test_status_lists_every_forwarded_port(manager):
    config = pt.config_from_profile({**saved(), "loki_url": "https://127.0.0.1:19290"})
    assert manager.open(config)["ports"] == [19443, 19290]


def test_profile_test_checks_each_access_log(monkeypatch, manager):
    from chaosgen.config import secrets
    from chaosgen.config import settings as config
    from chaosgen.ingestion import host_evidence, live_evidence
    from tests.test_access_log_evidence import LokiOpener, school
    from tests.test_k8s_profile_evidence import PROFILE

    document = config.ChaosGenSettings.model_validate(
        {"connect": {"kubernetes_profiles": [{**school(), "kubeconfig": "C:/kube/school.yaml", "context": "school",
                                              "tunnel": TUNNEL}]}})
    monkeypatch.setattr(config, "load_settings", lambda: document)
    monkeypatch.setattr(secrets, "read_profile_password", lambda _id: "synthetic")
    monkeypatch.setattr(pt, "TUNNELS", manager)
    monkeypatch.setattr(live_evidence.Prometheus, "vector", lambda self, e, at=None: [{"metric": {}, "value": [0, "1"]}])
    opener = LokiOpener()
    real = host_evidence.connect_logs
    monkeypatch.setattr(host_evidence, "connect_logs", lambda p, password_for=None: host_evidence.Loki(real(p).origin, opener))
    app = FastAPI()
    app.include_router(telemetry.router)
    app.state.mutating_lock = Lock()
    with TestClient(app) as c:
        body = c.post(f"/v1/telemetry/systems/{PROFILE}/test", headers=HEADERS).json()
    rows = {r["name"]: (r["kind"], r["status"]) for r in body["targets"]}
    assert rows["gateway-log"] == ("access_log", "up") and body["ok"] is True
    assert len(opener.urls) == 1 and "count_over_time" in urllib.parse.unquote(opener.urls[0])


def test_a_missing_python_module_is_named():
    def no_paramiko(config):
        raise ModuleNotFoundError("No module named 'paramiko'", name="paramiko")
    m = pt.TunnelManager(opener=no_paramiko, reap_every_s=3600)
    with pytest.raises(pt.TunnelError, match="'paramiko' is missing"):
        m.open(pt.config_from_profile(saved()))
    assert "requirements.txt" in m.status(PROFILE_ID)["error"]
    m.close_all()
