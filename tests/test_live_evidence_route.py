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
    def collect(minutes, hours, start=None, baseline_end=None):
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
    assert triage["adservice"]["verdict"] == "real" and triage["checkoutservice"]["verdict"] == "noise"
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
    monkeypatch.setattr(telemetry, "_collect_live_payload", lambda m, h, s=None, b=None: (calls.append((m, h)), _payload(tmp_path))[1])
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
    def collect(minutes, hours, start=None, baseline_end=None):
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


def test_a_past_window_whose_baseline_leaves_retention_is_refused(client, monkeypatch):
    monkeypatch.setattr(telemetry, "_collect_live_payload", lambda *_, **__: pytest.fail("must not collect"))
    start = (int(time.time()) - telemetry.LIVE_MAX_AGE_SECONDS + 3600) // 60 * 60   # window inside, 2 h baseline not
    response = client.post(URL + f"?observation_minutes=15&observation_start={start}", headers=HEADERS)
    assert response.status_code == 422 and "baseline" in response.json()["detail"]



@pytest.fixture
def saved_host(monkeypatch):
    """Settings with one Bare Metal profile filled in the Connect form, and one left incomplete."""
    from chaosgen.config import settings as config
    from tests.test_host_evidence import plan12_host

    document = config.ChaosGenSettings.model_validate({"connect": {"host_profiles": [
        {**plan12_host(), "hostname": "10.50.1.231", "user": "vagrant"},
        {"profile_id": "000000000001", "name": "half filled", "telemetry": {"enabled": True, "units": []}},
        {"profile_id": "000000000002", "name": "no telemetry"},
    ]}})
    monkeypatch.setattr(config, "load_settings", lambda: document)
    return document


def test_systems_listing_comes_from_saved_host_profiles(client, saved_host):
    from tests.test_host_evidence import PROFILE

    body = client.get("/v1/telemetry/systems", headers=HEADERS).json()
    rows = {row["id"]: row for row in body["systems"]}
    assert set(rows) == {PROFILE, "000000000001"}
    assert rows[PROFILE]["status"] == "ready" and rows[PROFILE]["units"] == ["frontend-host", "backend-jvm", "backend-host"]
    assert rows["000000000001"]["status"] == "incomplete" and rows["000000000001"]["problem"]
    assert "19090" not in json.dumps(body)  # the configured URL never leaves Settings


def test_unknown_or_incomplete_system_is_404_and_boutique_untouched(client, monkeypatch, saved_host):
    monkeypatch.setattr(telemetry, "_collect_live_payload", lambda *a, **k: pytest.fail("Boutique path used"))
    assert client.post(URL + "?system=nope", headers=HEADERS).status_code == 404
    assert client.post(URL + "?system=000000000001", headers=HEADERS).status_code == 404


def test_system_route_uses_the_saved_profile(client, monkeypatch, saved_host):
    from chaosgen.ingestion import host_evidence
    from tests.test_host_evidence import PROFILE, START, FakePrometheus

    real = host_evidence.collect
    monkeypatch.setattr(telemetry.time, "time", lambda: START + 3 * 3600)  # inside the 7-day retention
    monkeypatch.setattr(telemetry, "_collect_live_payload", lambda *a, **k: pytest.fail("Boutique path used"))
    monkeypatch.setattr(host_evidence, "collect", lambda *a, **k: real(*a, prom=FakePrometheus()))
    monkeypatch.setattr(telemetry, "_audited_experiments", lambda profile_id=None: [])
    response = client.post(URL + f"?system={PROFILE}&observation_minutes=30&baseline_hours=2"
                           f"&observation_start={START}&inspect_model=true", headers=HEADERS)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["report"]["resource_scope"] == "host" and body["inspection_status"] == "not_supported"
    assert body["live_window"]["source"] == PROFILE


def test_system_route_maps_unreachable_tunnel_to_503(client, monkeypatch, saved_host):
    from chaosgen.ingestion import host_evidence
    from tests.test_host_evidence import PROFILE

    def down(*_, **__):
        raise OSError("connection refused")
    monkeypatch.setattr(host_evidence, "collect", down)
    response = client.post(URL + f"?system={PROFILE}", headers=HEADERS)
    assert response.status_code == 503 and "tunnel" in response.json()["detail"]


def test_system_test_reports_each_target(client, monkeypatch, saved_host):
    from chaosgen.ingestion import live_evidence
    from tests.test_host_evidence import PROFILE

    seen = []
    def vector(self, expression, at=None):
        seen.append(expression)
        if "10.50.1.230" in expression:
            return []
        return [{"metric": {}, "value": [0, "1"]}]
    monkeypatch.setattr(live_evidence.Prometheus, "vector", vector)
    body = client.post(f"/v1/telemetry/systems/{PROFILE}/test", headers=HEADERS).json()
    status = {row["name"]: row["status"] for row in body["targets"]}
    assert body["ok"] is False and status["frontend-host"] == "not_found" and status["backend-jvm"] == "up"
    assert all(expression.startswith("max(up{") for expression in seen) and len(seen) == 4


def test_system_test_refuses_incomplete_and_maps_closed_tunnel(client, monkeypatch, saved_host):
    from chaosgen.ingestion import live_evidence
    from tests.test_host_evidence import PROFILE

    assert client.post("/v1/telemetry/systems/000000000001/test", headers=HEADERS).status_code == 422
    def down(self, expression, at=None):
        raise OSError("refused")
    monkeypatch.setattr(live_evidence.Prometheus, "vector", down)
    response = client.post(f"/v1/telemetry/systems/{PROFILE}/test", headers=HEADERS)
    assert response.status_code == 503 and "tunnel" in response.json()["detail"]


def test_school_profile_is_listed_once_its_password_is_saved(client, monkeypatch):
    from chaosgen.config import secrets
    from chaosgen.config import settings as config
    from tests.test_k8s_profile_evidence import PROFILE, monolith

    document = config.ChaosGenSettings.model_validate({"connect": {"kubernetes_profiles": [monolith()]}})
    monkeypatch.setattr(config, "load_settings", lambda: document)
    stored = {}
    monkeypatch.setattr(secrets, "save_secret", lambda key, value: stored.__setitem__(key, value))
    monkeypatch.setattr(secrets, "read_secrets_file", lambda: dict(stored))

    row = client.get("/v1/telemetry/systems", headers=HEADERS).json()["systems"][0]
    assert row["driver"] == "kubernetes" and row["status"] == "incomplete" and "password" in row["problem"]

    assert client.put(f"/v1/telemetry/systems/{PROFILE}/password", json={"password": "line\nbreak"},
                      headers=HEADERS).status_code == 422
    assert client.put("/v1/telemetry/systems/unknown/password", json={"password": "x"}, headers=HEADERS).status_code == 404
    saved = client.put(f"/v1/telemetry/systems/{PROFILE}/password", json={"password": "s3cret"}, headers=HEADERS)
    assert saved.status_code == 200 and "s3cret" not in saved.text
    assert stored == {secrets.profile_password_key(PROFILE): "s3cret"}

    body = client.get("/v1/telemetry/systems", headers=HEADERS)
    row = body.json()["systems"][0]
    assert row["status"] == "ready" and row["identity"] == "kubernetes_pod" and row["units"] == ["petclinic"]
    assert "s3cret" not in body.text and "aio-query" not in body.text and "19443" not in body.text


def test_gateway_login_refusal_is_explained(client, monkeypatch):
    import urllib.error

    from chaosgen.config import secrets
    from chaosgen.config import settings as config
    from chaosgen.ingestion import live_evidence
    from tests.test_k8s_profile_evidence import PROFILE, monolith

    document = config.ChaosGenSettings.model_validate({"connect": {"kubernetes_profiles": [monolith()]}})
    monkeypatch.setattr(config, "load_settings", lambda: document)
    monkeypatch.setattr(secrets, "read_secrets_file", lambda: {secrets.profile_password_key(PROFILE): "wrong"})

    def refused(self, expression, at=None):
        raise urllib.error.HTTPError("https://127.0.0.1:19443", 401, "Unauthorized", {}, None)
    monkeypatch.setattr(live_evidence.Prometheus, "vector", refused)
    response = client.post(f"/v1/telemetry/systems/{PROFILE}/test", headers=HEADERS)
    assert response.status_code == 502 and "login" in response.json()["detail"]


PINNED = "http://10.50.1.220:9090"


@pytest.fixture
def linked(monkeypatch):
    """A Kubernetes profile on the pinned Boutique source, a school profile on its own tunnel, and a Bare Metal profile
    that points at the same URL (it must never be linked: only Kubernetes profiles are)."""
    from chaosgen.config import settings as config
    from tests.test_host_evidence import plan12_host
    from tests.test_k8s_profile_evidence import monolith

    document = config.ChaosGenSettings.model_validate({"connect": {
        "kubernetes_profiles": [{"profile_id": "boutiq01aaaa", "name": "kube boutique", "kubeconfig": "unused",
                                 "context": "fake", "prometheus_url": PINNED + "/"}, monolith()],
        "host_profiles": [{**plan12_host(), "hostname": "10.50.1.231", "user": "vagrant", "prometheus_url": PINNED}]}})
    monkeypatch.setattr(config, "load_settings", lambda: document)
    monkeypatch.setattr(telemetry, "_pinned_boutique_origin", lambda: PINNED)
    return document


def test_a_kubernetes_profile_on_the_pinned_source_is_the_boutique_lab_and_nothing_else_is(client, linked):
    from tests.test_host_evidence import PROFILE as HOST
    from tests.test_k8s_profile_evidence import PROFILE as SCHOOL

    rows = {row["id"]: row for row in client.get("/v1/telemetry/systems", headers=HEADERS).json()["systems"]}
    assert rows["boutiq01aaaa"]["collector"] == "builtin_boutique" and rows["boutiq01aaaa"]["status"] == "ready"
    assert "adservice" in rows["boutiq01aaaa"]["units"]                       # its telemetry is off: not needed
    assert "collector" not in rows[SCHOOL] and "collector" not in rows[HOST]  # other URL / Bare Metal: profile path


def test_analyzing_the_linked_profile_runs_the_built_in_collector_unchanged(client, monkeypatch, linked, tmp_path):
    calls = []
    monkeypatch.setattr(telemetry, "_collect_live_payload",
                        lambda m, h, s=None, b=None: (calls.append((m, h)), _payload(tmp_path))[1])
    async def profile_path(*a, **k):
        pytest.fail("profile path used")
    monkeypatch.setattr(telemetry, "_analyze_system_live", profile_path)
    response = client.post(URL + "?system=boutiq01aaaa&observation_minutes=30", headers=HEADERS)
    assert response.status_code == 200, response.text
    assert calls == [(30, 2)] and response.json()["analysis_mode"] == "evidence"


def test_without_the_pin_nothing_is_linked(client, monkeypatch, linked):
    monkeypatch.setattr(telemetry, "_pinned_boutique_origin", lambda: None)
    rows = client.get("/v1/telemetry/systems", headers=HEADERS).json()["systems"]
    assert all("collector" not in row for row in rows) and "boutiq01aaaa" not in {row["id"] for row in rows}
    monkeypatch.setattr(telemetry, "_collect_live_payload", lambda *a, **k: pytest.fail("Boutique path used"))
    assert client.post(URL + "?system=boutiq01aaaa", headers=HEADERS).status_code == 404
