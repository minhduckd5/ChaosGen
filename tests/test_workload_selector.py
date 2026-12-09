"""A target's pods from its workload's own selector. The Kubernetes API is a fake; no cluster."""

from types import SimpleNamespace

import pytest
from kubernetes import client
from kubernetes.client.rest import ApiException

import chaosgen.modules.k8s_native as k8s_native
from chaosgen.advisor.manifest_writer import ManifestWriter
from chaosgen.config.settings import ChaosGenSettings
from chaosgen.schemas.faults import ChaosExperiment
from chaosgen.ucal import workload_selector
from chaosgen.ucal.capability import default_target_probe_from_settings

OWN = {"app.kubernetes.io/component": "app", "app.kubernetes.io/instance": "monolith"}
READY = SimpleNamespace(metadata=SimpleNamespace(deletion_timestamp=None),
                        status=SimpleNamespace(phase="Running", conditions=[SimpleNamespace(type="Ready", status="True")]))


@pytest.fixture
def cluster(monkeypatch):
    """pods: label selector -> pods; workloads: (kind, name) -> selector spec."""
    state = {"pods": {}, "workloads": {}, "pod_queries": []}

    class Core:
        def __init__(self, api):
            pass

        def list_namespaced_pod(self, namespace, label_selector, **kwargs):
            state["pod_queries"].append(label_selector)
            return SimpleNamespace(items=state["pods"].get(label_selector, []))

    class Apps:
        def __init__(self, api):
            pass

        def _read(self, kind, name):
            if (kind, name) not in state["workloads"]:
                raise ApiException(status=404)
            return SimpleNamespace(spec=SimpleNamespace(selector=state["workloads"][(kind, name)]))

        def read_namespaced_deployment(self, name, namespace, **kwargs):
            return self._read("deployment", name)

        def read_namespaced_stateful_set(self, name, namespace, **kwargs):
            return self._read("statefulset", name)

    class Backend:
        def __init__(self, **kwargs):
            pass

        def _client(self):
            return object()

    monkeypatch.setattr(client, "CoreV1Api", Core)
    monkeypatch.setattr(client, "AppsV1Api", Apps)
    monkeypatch.setattr(k8s_native, "NativeK8sBackend", Backend)
    settings = ChaosGenSettings()
    settings.inject.enabled = True
    return state, settings


def _selector(labels, expressions=None):
    return SimpleNamespace(match_labels=labels, match_expressions=expressions)


def _experiment(name="application", selector=None, fault=None):
    return ChaosExperiment(name="probe", target={"type": "service", "name": name, "namespace": "lab-monolith",
                                                  "selector": selector},
                           faults=[fault or {"fault_type": "network_latency", "duration": "30s", "latency": "50ms"}])


def test_default_label_keeps_the_target_as_it_is(cluster):
    state, settings = cluster
    state["pods"]["app=application"] = [READY]
    exp = _experiment()
    assert default_target_probe_from_settings(settings, exp.target)() is True
    assert exp.target.selector is None and state["pod_queries"] == ["app=application"]


def test_a_workload_labelled_its_own_way_is_found_through_its_selector(cluster):
    state, settings = cluster
    state["workloads"][("deployment", "application")] = _selector(OWN)
    state["pods"]["app.kubernetes.io/component=app,app.kubernetes.io/instance=monolith"] = [READY]
    exp = _experiment()
    assert default_target_probe_from_settings(settings, exp.target)() is True
    assert exp.target.selector == OWN


def test_a_statefulset_is_read_when_no_deployment_has_the_name(cluster):
    state, settings = cluster
    state["workloads"][("statefulset", "application")] = _selector(OWN)
    state["pods"]["app.kubernetes.io/component=app,app.kubernetes.io/instance=monolith"] = [READY]
    exp = _experiment()
    assert default_target_probe_from_settings(settings, exp.target)() is True
    assert exp.target.selector == OWN


@pytest.mark.parametrize("workload, pods", [
    (None, []),                                  # no workload of that name
    (_selector(OWN, expressions=[object()]), [READY]),  # set-based: labelSelectors would widen it
    (_selector(OWN), []),                        # its pods are not ready
])
def test_no_ready_pod_of_the_named_workload_is_not_resolvable(cluster, workload, pods):
    state, settings = cluster
    if workload is not None:
        state["workloads"][("deployment", "application")] = workload
    state["pods"]["app.kubernetes.io/component=app,app.kubernetes.io/instance=monolith"] = pods
    exp = _experiment()
    assert default_target_probe_from_settings(settings, exp.target)() is False
    assert exp.target.selector is None


def test_a_pin_selector_is_never_replaced(cluster):
    state, settings = cluster
    state["workloads"][("deployment", "application")] = _selector(OWN)
    exp = _experiment(selector={"pinned_pod": "application-abc"})
    default_target_probe_from_settings(settings, exp.target)()
    assert exp.target.selector == {"pinned_pod": "application-abc"}


@pytest.mark.parametrize("selector, expected", [
    (OWN, True),
    ({**OWN, "tier": "web"}, False),
    ({"app.kubernetes.io/component": "app"}, False),
])
def test_only_the_live_workload_selector_counts_as_the_workloads(cluster, selector, expected):
    state, settings = cluster
    state["workloads"][("deployment", "application")] = _selector(OWN)
    assert workload_selector.is_workload_selector(settings, _experiment(selector=selector).target) is expected


def test_an_unreadable_workload_is_not_the_workloads(cluster, monkeypatch):
    _, settings = cluster
    monkeypatch.setattr(workload_selector, "workload_match_labels", lambda *a: (_ for _ in ()).throw(OSError("down")))
    assert workload_selector.is_workload_selector(settings, _experiment(selector=OWN).target) is False


@pytest.mark.parametrize("fault", [
    {"fault_type": "network_latency", "duration": "30s", "latency": "50ms"},
    {"fault_type": "process_kill", "duration": "30s"},
    {"fault_type": "resource_exhaustion", "duration": "30s", "cpu_percent": 20},
])
def test_every_chaos_mesh_manifest_selects_all_of_the_workloads_labels(tmp_path, fault):
    import yaml

    path = ManifestWriter(output_dir=tmp_path).write_chaosmesh_fault(_experiment(selector=OWN, fault=fault),
                                                                     _experiment(fault=fault).faults[0])
    manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert manifest["spec"]["selector"]["labelSelectors"] == OWN


def test_the_default_manifest_still_selects_label_key_equals_name(tmp_path):
    import yaml

    exp = _experiment(name="cart")
    path = ManifestWriter(output_dir=tmp_path).write_chaosmesh_fault(exp, exp.faults[0])
    assert yaml.safe_load(path.read_text(encoding="utf-8"))["spec"]["selector"]["labelSelectors"] == {"app": "cart"}


@pytest.mark.parametrize("selector", [{"bad key": "x"}, {"app": "x y"}, {"app": "a\nb"}])
def test_a_selector_that_is_not_kubernetes_labels_is_refused(tmp_path, selector):
    exp = _experiment(selector=selector)
    with pytest.raises(ValueError):
        ManifestWriter(output_dir=tmp_path).write_chaosmesh_fault(exp, exp.faults[0])
