"""The run's Prometheus session sends the profile's login and CA to its own origin only. No network: send is stubbed."""

from __future__ import annotations

import pytest
from requests.adapters import HTTPAdapter

from chaosgen.config.settings import ChaosGenSettings, KubernetesConnectProfile
from chaosgen.ingestion.profile_session import execution_prometheus

ORIGIN = "https://127.0.0.1:19443"


def _settings(**prom) -> ChaosGenSettings:
    settings = ChaosGenSettings()
    settings.connect.kubernetes_profiles = [
        KubernetesConnectProfile(profile_id="2efacf687ddc", name="school", kubeconfig="k", context="school", **prom)]
    settings.connect.active_kubernetes_profile_id = "2efacf687ddc"
    return settings


def test_plain_profile_gets_no_session():
    url, session = execution_prometheus(_settings(prometheus_url="http://127.0.0.1:9090"))
    assert (url, session) == ("http://127.0.0.1:9090", None)


def test_missing_login_refuses_instead_of_querying_blind():
    with pytest.raises(ValueError, match="No Prometheus password"):
        execution_prometheus(_settings(prometheus_url=ORIGIN, prometheus_username="operator"),
                             password_for=lambda pid: None)


def test_login_ca_and_name_go_to_the_origin_only(monkeypatch, tmp_path):
    ca = tmp_path / "ca.crt"
    ca.write_text("synthetic", encoding="utf-8")
    sent = []

    def fake_send(self, request, **kwargs):
        sent.append((request.url, request.headers.get("Authorization"), kwargs.get("verify")))
        raise ConnectionError("stubbed")

    monkeypatch.setattr(HTTPAdapter, "send", fake_send)
    url, session = execution_prometheus(
        _settings(prometheus_url=ORIGIN, prometheus_username="operator", prometheus_ca_file=str(ca),
                  prometheus_tls_server_name="prometheus-query.lab-obs-monolith.svc"),
        password_for=lambda pid: "synthetic-pw")
    assert url == ORIGIN and session is not None and session.trust_env is False
    for target in (ORIGIN + "/api/v1/query", "https://elsewhere.invalid/health"):
        with pytest.raises(ConnectionError):
            session.get(target)
    (first_url, auth, verify), (other_url, other_auth, other_verify) = sent
    assert auth.startswith("Basic ") and verify == str(ca)
    assert other_auth is None and other_verify != str(ca)
    adapter = session.get_adapter(ORIGIN + "/api/v1/query")
    assert adapter._server_name == "prometheus-query.lab-obs-monolith.svc"


def test_call_rate_reads_through_the_profile_session():
    from chaosgen.evaluation.observed_effect import caller_call_rate

    class _Session:
        def get(self, url, **kwargs):
            self.url = url
            return type("R", (), {"raise_for_status": lambda s: None,
                                  "json": lambda s: {"data": {"result": [{"value": [0, "2.5"]}]}}})()

    session = _Session()
    assert caller_call_rate("https://observer.invalid/", "cart", session=session) == 2.5
    assert session.url == "https://observer.invalid/api/v1/query"


def test_the_effect_reader_reads_through_the_profile_session():
    from chaosgen.evaluation.observed_effect import _read_range

    class _Session:
        def get(self, url, **kwargs):
            self.url = url
            return type("R", (), {"raise_for_status": lambda s: None,
                                  "json": lambda s: {"data": {"result": [{"values": [[1, "2"], [2, "NaN"]]}]}}})()

    session = _Session()
    assert _read_range("https://observer.invalid", "up", 0, 10, session=session) == [(1.0, 2.0)]
    assert session.url == "https://observer.invalid/api/v1/query_range"
