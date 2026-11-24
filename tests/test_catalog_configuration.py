"""Library configuration: inventory, overrides and what the approver sees. No cluster is contacted."""

import threading

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from chaosgen.advisor.scenario_catalog import ScenarioCatalog
from chaosgen.api.routes import catalog, connect
from chaosgen.api.routes.pending import _fault_details
from chaosgen.config.settings import ChaosGenSettings, KubernetesConnectProfile
from chaosgen.schemas.faults import TargetType


def _build(name):
    return next(e for e in ScenarioCatalog().iter_all() if e.name == name).build()


def test_override_configures_script_and_retypes_pod_template():
    exp = _build("Partial network partition between pods")
    exp.steady_state_check = {"http_health": "http://old-target/health"}
    catalog._apply_override(exp, catalog.QueueTargetOverride(
        target="cartservice", name="cart-loss", duration="2m", params={"loss_percentage": 25}), "active")
    assert (exp.target.type, exp.target.name, exp.name) == (TargetType.SERVICE, "cartservice", "cart-loss")
    assert (exp.faults[0].duration, exp.faults[0].loss_percentage) == ("2m", 25)
    assert exp.steady_state_check is None
    assert "loss_percentage=25.0" in _fault_details(exp)[0]


@pytest.mark.parametrize("change", [
    {"duration": "3m"}, {"profile": "other"}, {"params": {"cpu_percent": 50}},
])
def test_override_rejects_what_would_not_run_as_shown(change):
    exp = _build("Partial network partition between pods")
    with pytest.raises(HTTPException) as caught:
        catalog._apply_override(exp, catalog.QueueTargetOverride(**change), "active")
    assert caught.value.status_code == 422


@pytest.mark.parametrize("change", [
    {"namespace": "default\n  evil: true"}, {"target": 'cart"'}, {"name": "Bad Name"},
    {"params": {"latency": "fast"}}, {"params": {"signal": "SIGTERM"}},
])
def test_override_rejects_values_unsafe_for_yaml(change):
    with pytest.raises(ValidationError):
        catalog.QueueTargetOverride(**change)


def test_every_default_is_accepted_back():
    for entry in ScenarioCatalog().iter_all():
        if entry.source != "builtin" or entry.unavailable_reason:
            continue
        defaults = catalog._form_defaults(entry)
        catalog._apply_override(entry.build(), catalog.QueueTargetOverride(**defaults), None)


def _orch():
    settings = ChaosGenSettings()
    settings.connect.kubernetes_profiles = [
        KubernetesConnectProfile(profile_id="aaaaaaaaaaaa", profile_name="synthetic", kubeconfig="unused", context="fake")]
    settings.safety.target_roles = {"connect-kubernetes:aaaaaaaaaaaa|default/loadgen": "traffic_source"}
    return type("Orch", (), {"_cg_settings": settings})()


def test_inventory_hides_blocked_namespaces_and_marks_roles(monkeypatch):
    rows = [("default", "loadgen"), ("default", "cart"), ("kube-system", "coredns")]
    monkeypatch.setattr(connect, "list_profile_workloads", lambda profile: (rows, "cluster"))
    result = connect.kubernetes_inventory(_orch(), {"profile": "connect-kubernetes:aaaaaaaaaaaa"}, "tester", None)
    assert result["namespaces"] == {"default": [
        {"name": "cart", "role": None, "blocked": False, "has_check": False, "containers": [], "has_abort": False},
        {"name": "loadgen", "role": "traffic_source", "blocked": True, "has_check": False, "containers": [],
         "has_abort": False}]}


@pytest.mark.parametrize("body", [{"profile": "connect-kubernetes:unknown"}, {"kubeconfig": "C:/caller/kube"}])
def test_inventory_accepts_saved_profiles_only(monkeypatch, body):
    monkeypatch.setattr(connect, "list_profile_workloads", lambda profile: pytest.fail("cluster was contacted"))
    with pytest.raises(HTTPException) as caught:
        connect.kubernetes_inventory(_orch(), body, "tester", None)
    assert caught.value.status_code == 422


def test_inventory_route_requires_operator():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(connect.router)
    app.state.orchestrator, app.state.mutating_lock = _orch(), threading.Lock()
    assert TestClient(app).post("/v1/connect/kubernetes/inventory", json={}).status_code == 401


def test_inventory_falls_back_to_default_namespace_when_rbac_denies(monkeypatch):
    from types import SimpleNamespace as NS

    from kubernetes import client, config
    from kubernetes.client.rest import ApiException

    class Apps:
        def __init__(self, api):
            pass

        def list_deployment_for_all_namespaces(self, **options):
            raise ApiException(status=403)

        def list_namespaced_deployment(self, namespace, **options):
            return NS(items=[NS(metadata=NS(namespace=namespace, name="cart"))])

        def list_namespaced_stateful_set(self, namespace, **options):
            return NS(items=[])

    monkeypatch.setattr(config, "new_client_from_config", lambda **kwargs: NS(configuration=NS()))
    monkeypatch.setattr(client, "AppsV1Api", Apps)
    profile = NS(kubeconfig="unused", context="fake", default_namespace="default")
    assert connect.list_profile_workloads(profile) == ([("default", "cart", ())], "namespace")
