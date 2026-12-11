"""A target that crashes during a fault, read from the Kubernetes API (school monolith 8ab966a46042, 2026-12-11)."""
from __future__ import annotations

from types import SimpleNamespace

from chaosgen.evaluation import observed_effect
from chaosgen.evaluation.observed_effect import container_restarts
from chaosgen.schemas.faults import ChaosExperiment

MEMORY = {"fault_type": "resource_exhaustion", "duration": "60s", "memory_bytes": "1536Mi"}
KILL = {"fault_type": "container_kill", "duration": "30s", "container_names": ["application"]}
POD = "application-6855d7f48d-zdfnk"


def state(restarts, reason=None, exit_code=None):
    return {"restarts": restarts, "reason": reason, "exit_code": exit_code}


def test_a_container_that_restarted_is_a_crash_with_its_reason():
    before = {POD: {"application": state(1, "OOMKilled", 137), "gateway": state(0)}}
    after = {POD: {"application": state(2, "OOMKilled", 137), "gateway": state(0)}}
    crash = container_restarts(before, after)
    assert crash["status"] == "observed" and crash["measured"] == ["container_status"]
    assert crash["detail"] == f"the target crashed: container application in {POD} restarted 1 -> 2 (OOMKilled, exit 137)"


def test_no_restart_a_replaced_pod_and_an_unread_pod():
    same = {POD: {"application": state(1, "OOMKilled", 137)}}
    assert container_restarts(same, same) is None  # an old OOMKill is not this step's
    assert container_restarts(same, {POD: None})["detail"] == f"the target crashed: pod {POD} was replaced"
    assert container_restarts({POD: None}, {POD: None}) is None


def _orch(monkeypatch, fault, reads, prometheus):
    from chaosgen.orchestrator import ChaosOrchestrator

    orch = ChaosOrchestrator()
    exp = ChaosExperiment(name="step", target={"type": "service", "name": "application", "namespace": "lab-monolith"},
                          faults=[fault])
    orch.current_experiment = exp
    orch._confirmed_pods = {"step": [f"lab-monolith/{POD}"]}
    orch._containers_before = {}
    orch._run_prometheus = lambda: ("http://p.invalid", None)
    calls = []

    def container_states(namespace, pods):
        calls.append((namespace, pods))
        return reads.pop(0)
    orch.get_module = lambda name: SimpleNamespace(_native=SimpleNamespace(container_states=container_states))
    monkeypatch.setattr(observed_effect, "measure_effect", lambda *a, **k: dict(prometheus))
    return orch, exp, calls


def test_a_crash_under_a_memory_fault_becomes_the_step_effect(monkeypatch):
    reads = [{POD: {"application": state(1)}}, {POD: {"application": state(2, "OOMKilled", 137)}}]
    quiet = {"status": "none", "detail": "no change in scrape, app_cpu, errors", "measured": ["scrape"]}
    orch, exp, calls = _orch(monkeypatch, MEMORY, reads, quiet)
    orch._snapshot_containers(exp)
    effect = orch._observed_effect(0.0, exp)
    assert effect["status"] == "observed" and "OOMKilled" in effect["detail"]
    assert effect["measured"] == ["container_status", "scrape"]
    assert calls == [("lab-monolith", [POD])] * 2


def test_no_crash_leaves_the_prometheus_effect_and_a_kill_fault_is_never_read(monkeypatch):
    seen = {"status": "observed", "detail": "memory rose from 330 to 1870 MiB", "measured": ["memory"]}
    reads = [{POD: {"application": state(0)}}, {POD: {"application": state(0)}}]
    orch, exp, _ = _orch(monkeypatch, MEMORY, reads, seen)
    orch._snapshot_containers(exp)
    assert orch._observed_effect(0.0, exp) == seen
    orch, exp, calls = _orch(monkeypatch, KILL, [], {"status": "none", "detail": "-", "measured": []})
    orch._snapshot_containers(exp)  # a kill restarts its target on purpose: no snapshot, no crash claimed
    assert calls == [] and orch._containers_before == {}


def test_the_native_read_lists_each_pod_by_name(monkeypatch):
    from kubernetes import client

    from chaosgen.modules import k8s_native

    terminated = SimpleNamespace(reason="OOMKilled", exit_code=137)
    statuses = [SimpleNamespace(name="application", restart_count=2, last_state=SimpleNamespace(terminated=terminated)),
                SimpleNamespace(name="gateway", restart_count=0, last_state=None)]
    selectors = []

    class Core:
        def __init__(self, api):
            pass

        def list_namespaced_pod(self, namespace, field_selector, _request_timeout):
            selectors.append((namespace, field_selector))
            found = [SimpleNamespace(status=SimpleNamespace(container_statuses=statuses))]
            return SimpleNamespace(items=found if POD in field_selector else [])
    monkeypatch.setattr(client, "CoreV1Api", Core)
    native = object.__new__(k8s_native.NativeK8sBackend)
    monkeypatch.setattr(native, "_client", lambda: None, raising=False)
    monkeypatch.setattr(native, "_timeout", lambda: 5, raising=False)
    out = native.container_states("lab-monolith", [POD, "gone-1"])
    assert out == {POD: {"application": state(2, "OOMKilled", 137), "gateway": state(0)}, "gone-1": None}
    assert selectors == [("lab-monolith", f"metadata.name={POD}"), ("lab-monolith", "metadata.name=gone-1")]
