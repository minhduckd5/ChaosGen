"""Target setup. No cluster, Prometheus or real settings file is used."""

import threading
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from chaosgen.api.routes import settings as routes
from chaosgen.api.routes.pending import _pending_summary
from chaosgen.config.settings import ChaosGenSettings, KubernetesConnectProfile
from chaosgen.evaluation.target_contract import has_target_verification
from chaosgen.schemas.faults import ChaosExperiment

PROFILE = "connect-kubernetes:aaaaaaaaaaaa"


@pytest.fixture
def setup(monkeypatch):
    settings = ChaosGenSettings()
    settings.connect.kubernetes_profiles = [
        KubernetesConnectProfile(profile_id="aaaaaaaaaaaa", name="synthetic", kubeconfig="unused", context="fake"),
        KubernetesConnectProfile(profile_id="bbbbbbbbbbbb", name="second", kubeconfig="unused2", context="fake2")]
    settings.connect.active_kubernetes_profile_id = "aaaaaaaaaaaa"
    saved = []
    monkeypatch.setattr(routes, "load_settings", lambda: settings)
    monkeypatch.setattr(routes, "save_settings", saved.append)
    monkeypatch.setattr(routes, "resolve_prometheus_url", lambda s: f"http://{s.connect.active_kubernetes_profile_id}.invalid")
    orch = SimpleNamespace(state="pending_approval", reload_cg_settings=lambda: None, set_audit_context=lambda **k: None)

    def call(**body):
        request = routes.TargetSetup(**{"profile": PROFILE, "namespace": "default", "name": "cart", **body})
        return routes.set_up_target(request, orch, threading.Lock(), "tester", None)

    return call, settings, saved, orch


def test_setup_writes_a_scoped_role_and_a_check_that_passes_the_gate(setup):
    call, settings, saved, _ = setup
    assert call(role="application", min_ready=2)["has_check"] is True
    assert settings.safety.target_roles[f"{PROFILE}|default/cart"] == "application"
    check = settings.evaluation.criteria_for(namespace="default", name="cart")
    assert has_target_verification(check)
    assert check["expectations"][0]["threshold"] == 2
    ChaosGenSettings.model_validate(settings.model_dump(mode="json"))
    assert saved == [settings]


def test_setup_on_a_non_active_profile_reads_that_profiles_observer(setup):
    call, settings, saved, _ = setup
    assert call(role="application", profile="connect-kubernetes:bbbbbbbbbbbb")["has_check"] is True
    check = settings.evaluation.criteria_for(namespace="default", name="cart")
    assert {check["expectations"][0]["url"], check["abort_if"]["url"]} == {"http://bbbbbbbbbbbb.invalid"}
    assert settings.safety.target_roles["connect-kubernetes:bbbbbbbbbbbb|default/cart"] == "application"
    assert settings.connect.active_kubernetes_profile_id == "aaaaaaaaaaaa"
    assert saved == [settings]


def test_checks_fall_back_to_scrape_health_without_kube_state_metrics(setup):
    call, settings, _, _ = setup
    call(role="application")
    check = settings.evaluation.criteria_for(namespace="default", name="cart")
    ready, others = check["expectations"][0]["query"], check["abort_if"]["query"]
    assert ready.startswith("max(kube_deployment_status_replicas_ready")
    assert 'count(up{namespace="default",pod=~"cart-([a-z0-9]+-[a-z0-9]{5}|[0-9]+)"} == 1)' in ready
    assert 'pod!~"cart-' in others


def test_scrape_fallbacks_read_zero_while_the_observer_still_scrapes(setup):
    # An unready pod drops out of the scrape: without the observer-wide floor a down target read as no data,
    # so the readiness check could not fail and the abort guard went blind (school, 2026-12-12).
    call, settings, _, _ = setup
    call(role="application")
    check = settings.evaluation.criteria_for(namespace="default", name="cart")
    assert check["expectations"][0]["query"].endswith(" or 0 * count(up)")
    assert check["abort_if"]["query"].endswith(" or 0 * count(up)")
    # With the range reader's 1 s lookback the floor read 0 wherever another target was scraped (false FAIL, 12-12).
    assert check["expectations"][0]["lookback_delta"] == "5m"
    assert has_target_verification(check, "cart")


def test_protective_role_gets_no_check(setup):
    call, settings, _, _ = setup
    assert call(name="loadgen", role="traffic_source")["has_check"] is False
    assert settings.evaluation.target_criteria == {}


@pytest.mark.parametrize("body", [
    {}, {"role": "application", "profile": "connect-kubernetes:other"},
    {"role": "application", "namespace": "kube-system"}, {"role": "application", "name": "coredns"},
    {"role": "application", "name": "database-master"},
])
def test_setup_refuses_unsafe_requests(setup, body):
    call, _, saved, _ = setup
    with pytest.raises(HTTPException) as caught:
        call(**body)
    assert (caught.value.status_code, saved) == (422, [])


def test_setup_cannot_turn_a_protected_role_into_a_target(setup):
    call, settings, saved, _ = setup
    settings.safety.target_roles[f"{PROFILE}|default/cart"] = "traffic_source"
    with pytest.raises(HTTPException):
        call(role="application")
    assert saved == []


def test_setup_is_refused_during_a_run(setup):
    call, _, saved, orch = setup
    orch.state = "injecting"
    with pytest.raises(HTTPException) as caught:
        call(role="application")
    assert (caught.value.status_code, saved) == (409, [])


def test_promql_injection_is_rejected(setup):
    call, _, _, _ = setup
    with pytest.raises(ValidationError):
        call(role="application", name='cart"} or vector(1) #')


def _experiment(check=None):
    return ChaosExperiment(name="baseline", target={"type": "service", "name": "cart", "namespace": "default"},
                           faults=[{"fault_type": "process_kill"}], steady_state_check=check)


def test_approvals_list_both_blockers_at_once():
    experiment = _experiment()
    experiment.readiness_state = "requires_setup"
    experiment.readiness_reasons = ["no verified workload role"]
    reasons = _pending_summary(SimpleNamespace(get_pending_experiments=lambda: [experiment]))[0]["readiness_reasons"]
    assert len(reasons) == 2 and "criteria missing" in reasons[1]


def test_a_traffic_source_stops_counting_as_collateral_both_ways(setup):
    # School 12-12: the lab's load client crashes when the app is down, so every outage run was aborted.
    call, settings, _, _ = setup
    call(role="application")
    call(name="loadgen", role="traffic_source")
    later = call(name="worker", role="application")
    for name in ("cart", "worker"):
        query = settings.evaluation.criteria_for(namespace="default", name=name)["abort_if"]["query"]
        assert 'deployment!="loadgen"' in query and "loadgen-([a-z0-9]+" in query
        assert f'deployment!="{name}"' in query
    assert later["has_abort"] is True


def test_a_traffic_source_of_another_namespace_or_profile_is_not_left_out(setup):
    call, settings, _, _ = setup
    call(role="application")
    call(name="loadgen", namespace="other", role="traffic_source")
    call(name="loadgen", role="traffic_source", profile="connect-kubernetes:bbbbbbbbbbbb")
    assert "loadgen" not in settings.evaluation.criteria_for(namespace="default", name="cart")["abort_if"]["query"]
