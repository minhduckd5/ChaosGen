"""A run pinned to a non-active Kubernetes profile runs on that profile's cluster. Synthetic settings, fakes only."""

from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

import chaosgen.ucal.capability as cap
from chaosgen.config.infra_id import profile_infra_id, resolve_infra_id_from_settings
from chaosgen.config.run_target import RunTargetError, settings_for_target
from chaosgen.config.settings import ChaosGenSettings, KubernetesConnectProfile
from chaosgen.modules import k8s_native
from chaosgen.modules.k8s_native import NativeK8sBackend, routed_server, set_api_route
from chaosgen.modules.kubectl_chaos import KubectlChaosModule
from chaosgen.orchestrator import ChaosOrchestrator
from chaosgen.schemas.faults import ChaosExperiment

LAB = "boutiq01aaaa"
SCHOOL = "2efacf687ddc"
SCHOOL_PIN = profile_infra_id("kubernetes", SCHOOL)
CRITERIA = {"http_health": "http://synthetic.invalid/health"}


@pytest.fixture(autouse=True)
def _no_routes():
    k8s_native.replace_api_routes({})
    yield
    k8s_native.replace_api_routes({})


def _settings(tmp_path: Path) -> ChaosGenSettings:
    lab_kc, school_kc = tmp_path / "lab.yaml", tmp_path / "school.yaml"
    for path in (lab_kc, school_kc):
        path.write_text("apiVersion: v1\nkind: Config\n", encoding="utf-8")
    settings = ChaosGenSettings()
    settings.connect.kubernetes_profiles = [
        KubernetesConnectProfile(profile_id=LAB, name="lab", kubeconfig=str(lab_kc), context="lab",
                                 default_namespace="default"),
        KubernetesConnectProfile(profile_id=SCHOOL, name="school", kubeconfig=str(school_kc), context="school",
                                 default_namespace="lab-monolith"),
    ]
    settings.connect.active_kubernetes_profile_id = LAB
    settings = ChaosGenSettings.model_validate(settings.model_dump())
    settings.inject.enabled = True
    # Roles are kept per system: a role set for the lab is not a role on the school cluster.
    settings.safety.target_roles = {f"connect-kubernetes:{LAB}|default/cart": "application",
                                    f"{SCHOOL_PIN}|lab-monolith/application": "application"}
    settings.evaluation.target_criteria = {"cart": CRITERIA, "application": CRITERIA}
    return settings


def test_view_makes_the_pinned_profile_active_and_leaves_the_settings_alone(tmp_path: Path):
    settings = _settings(tmp_path)
    view = settings_for_target(settings, SCHOOL_PIN)
    assert resolve_infra_id_from_settings(view) == SCHOOL_PIN
    assert view.inject.kubeconfig.endswith("school.yaml") and view.inject.context == "school"
    assert view.inject.default_namespace == "lab-monolith"
    assert resolve_infra_id_from_settings(settings) == profile_infra_id("kubernetes", LAB)
    assert settings.inject.context != "school"
    with pytest.raises(RunTargetError, match="no Kubernetes Connect profile"):
        settings_for_target(settings, "connect-kubernetes:missing00000")
    with pytest.raises(RunTargetError, match="only a Kubernetes profile"):
        settings_for_target(settings, "connect-host:abc")


def test_api_route_reaches_kubectl_and_follows_a_reopened_tunnel(tmp_path: Path):
    kc = tmp_path / "school.yaml"
    kc.write_text("x", encoding="utf-8")
    port = {"n": 40001}
    set_api_route(str(kc), "school", lambda: (f"https://127.0.0.1:{port['n']}", "kubernetes"))
    assert routed_server(str(tmp_path / "." / "school.yaml"), "school") == ("https://127.0.0.1:40001", "kubernetes")
    assert routed_server(str(kc), "other") is None
    module = KubectlChaosModule({"kubeconfig": str(kc), "context": "school"})
    assert module._base_cmd()[-4:] == ["--server", "https://127.0.0.1:40001", "--tls-server-name", "kubernetes"]
    port["n"] = 40002
    assert "https://127.0.0.1:40002" in module._base_cmd()


def test_a_tunnel_that_cannot_open_fails_the_command_instead_of_reaching_the_kubeconfig_server(tmp_path: Path):
    kc = tmp_path / "school.yaml"
    kc.write_text("x", encoding="utf-8")

    def broken():
        raise RuntimeError("The tunnel could not open.")

    set_api_route(str(kc), "school", broken)
    result = KubectlChaosModule({"kubeconfig": str(kc), "context": "school"})._run(["get", "ns"], check_dry=False)
    assert result["success"] is False and "profile tunnel" in result["error"]
    with pytest.raises(k8s_native.NativeUnavailable, match="profile tunnel"):
        NativeK8sBackend(kubeconfig=str(kc), context="school")._client()


def test_injected_test_client_is_never_replaced_by_a_route(tmp_path: Path):
    kc = tmp_path / "school.yaml"
    kc.write_text("x", encoding="utf-8")
    set_api_route(str(kc), "school", lambda: ("https://127.0.0.1:1", None))
    fake = object()
    assert NativeK8sBackend(kubeconfig=str(kc), context="school", api_client=fake)._client() is fake


class _Session:
    def __init__(self):
        self.claims = 0
        self.binding_assessment = SimpleNamespace(available=True, reasons=[])

    def try_claim_run(self):
        self.claims += 1
        return True

    def release_run_claim(self):
        self.claims -= 1


@pytest.fixture
def orch(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(cap, "default_target_probe_from_settings", lambda s, t: (lambda: True))
    monkeypatch.setattr(cap, "default_crd_lister_from_settings", lambda s: (
        lambda: ["podchaos.chaos-mesh.org", "networkchaos.chaos-mesh.org", "stresschaos.chaos-mesh.org"]))
    monkeypatch.setattr(cap, "default_controller_probe_from_settings", lambda s: (lambda: True))
    monkeypatch.setattr(cap, "default_run_rbac_probe_from_settings", lambda s, **k: (lambda: True))
    session = _Session()
    bound: list[str] = []

    def fake_session(o, profile_id, **_):
        bound.append(profile_id)
        return session, session.binding_assessment

    monkeypatch.setattr("chaosgen.lab.live_bind.profile_mesh_session", fake_session)
    o = ChaosOrchestrator()
    o._cg_settings = _settings(tmp_path)
    o.reload_cg_settings = lambda *a, **k: None
    from chaosgen.config.connect_routing import apply_connect_profile_to_orchestrator

    apply_connect_profile_to_orchestrator(o)
    o._mesh_lab_session = None
    o._session, o._bound = session, bound
    return o


def _experiment(pin: str | None, namespace: str = "lab-monolith", name: str = "application") -> ChaosExperiment:
    return ChaosExperiment(name="t", target={"type": "service", "name": name, "namespace": namespace},
                           faults=[{"fault_type": "process_kill", "duration": "30s"}], pinned_infra_id=pin)


def test_run_on_a_pinned_profile_uses_its_cluster_and_claims_its_lab_then_restores(orch):
    seen = {}

    def start():
        settings = orch._cg_settings
        seen["active"] = resolve_infra_id_from_settings(settings)
        seen["kubectl"] = orch.modules["kubectl-chaos"].context
        seen["claims"] = orch._session.claims
        seen["gate"] = orch._mesh_gate()

    orch.start_experiment = start
    result = orch.run_experiment(_experiment(SCHOOL_PIN))
    assert result["ran"] is True, result
    assert seen == {"active": SCHOOL_PIN, "kubectl": "school", "claims": 1, "gate": orch._session}
    assert orch._bound == [SCHOOL]
    assert resolve_infra_id_from_settings(orch._cg_settings) == profile_infra_id("kubernetes", LAB)
    assert orch.modules["kubectl-chaos"].context == "lab"
    assert orch._cg_settings_base is None and orch._mesh_gate() is None and orch._session.claims == 0


def test_run_on_the_active_profile_binds_nothing(orch):
    orch.start_experiment = lambda: None
    orch._claim_mesh_run = lambda: (False, None)
    assert orch.run_experiment(_experiment(profile_infra_id("kubernetes", LAB), "default", "cart"))["ran"] is True
    assert orch._bound == []


def test_settings_are_restored_when_the_run_raises(orch):
    orch.start_experiment = lambda: (_ for _ in ()).throw(RuntimeError("boom"))
    with pytest.raises(RuntimeError):
        orch.run_experiment(_experiment(SCHOOL_PIN))
    assert orch._cg_settings_base is None
    assert orch.modules["kubectl-chaos"].context == "lab"


def test_unbindable_lab_blocks_the_run_before_anything_starts(orch, monkeypatch):
    monkeypatch.setattr("chaosgen.lab.live_bind.profile_mesh_session",
                        lambda o, pid, **_: (None, SimpleNamespace(reasons=["fingerprint unavailable"])))
    started = []
    orch.start_experiment = lambda: started.append(True)
    result = orch.run_experiment(_experiment(SCHOOL_PIN))
    assert (result["ran"], result["outcome"], started) == (False, "BLOCKED", [])
    assert "fingerprint unavailable" in result["reason"]


def test_a_second_target_cannot_bind_while_one_is_held(orch):
    held, release = threading.Event(), threading.Event()

    def hold():
        with orch.run_target(SCHOOL_PIN):
            held.set()
            release.wait(5)

    worker = threading.Thread(target=hold)
    worker.start()
    assert held.wait(5)
    try:
        with pytest.raises(RunTargetError, match="another run or Check"):
            with orch.run_target(None, wait_s=0):
                pass
    finally:
        release.set()
        worker.join(5)


def test_a_queued_batch_is_pinned_to_the_system_it_was_checked_for(orch):
    with orch.run_target(SCHOOL_PIN):
        orch.queue_batch(name="b", content_id="c" * 64,
                         steps=[{"experiment": _experiment(None), "stage": 1, "step": 1, "mode": "serial"}])
    assert [exp.pinned_infra_id for exp in orch.pending_experiments] == [SCHOOL_PIN]


def test_tunnel_routes_cover_only_tunnelled_profiles_with_a_kubeconfig(tmp_path: Path, monkeypatch):
    from chaosgen.config.connect_routing import tunnel_api_routes

    settings = _settings(tmp_path)
    school = settings.connect.kubernetes_profiles[1]
    school.prometheus_url = "https://127.0.0.1:19443"
    school.tunnel.enabled = True
    school.tunnel.login_file = str(tmp_path / "login.json")
    school.tunnel.observer_namespace = "lab-obs-monolith"
    monkeypatch.setattr("chaosgen.modules.profile_tunnel.kubeconfig_tls_name", lambda kc, ctx: "kubernetes")
    routes = tunnel_api_routes(settings)
    assert list(routes) == [k8s_native._route_key(school.kubeconfig, "school")]
    school.tunnel.observer_namespace = ""  # half set up: skipped, never routed blind
    assert tunnel_api_routes(settings) == {}


def test_batch_check_binds_the_system_its_steps_are_pinned_to(orch, monkeypatch):
    from fastapi.testclient import TestClient

    from chaosgen.api.app import create_app

    monkeypatch.delenv("CHAOSGEN_GATEWAY_SECRET", raising=False)
    with TestClient(create_app(orchestrator=orch, mutating_lock=threading.Lock())) as client:
        step = {"name": "b-s1", "target": {"type": "service", "name": "application", "namespace": "lab-monolith"},
                "faults": [{"fault_type": "process_kill", "duration": "30s"}]}
        unknown = {"name": "b", "stages": [{"steps": [{**step, "pinned_infra_id": "connect-kubernetes:missing00000"}]}]}
        resp = client.post("/v1/batch/check", json=unknown, headers={"X-Operator-Name": "lab-op"})
        mixed = {"name": "b", "stages": [{"steps": [{**step, "pinned_infra_id": SCHOOL_PIN}]},
                                         {"steps": [{**step, "pinned_infra_id": profile_infra_id("kubernetes", LAB)}]}]}
        mixed_resp = client.post("/v1/batch/check", json=mixed, headers={"X-Operator-Name": "lab-op"})
    assert resp.status_code == 409
    assert "no Kubernetes Connect profile" in resp.json()["detail"]
    assert mixed_resp.status_code == 422
    assert orch._bound == [] and orch._cg_settings_base is None


def test_batch_pinned_to_another_profile_is_checked_on_that_cluster(orch, monkeypatch):
    from fastapi.testclient import TestClient

    from chaosgen.api.app import create_app

    monkeypatch.delenv("CHAOSGEN_GATEWAY_SECRET", raising=False)
    seen = []
    real_gate = orch._direct_run_block_reason

    def gate(experiment):
        seen.append(resolve_infra_id_from_settings(orch._cg_settings))
        return real_gate(experiment)

    orch._direct_run_block_reason = gate
    step = {"name": "b-s1", "target": {"type": "service", "name": "application", "namespace": "lab-monolith"},
            "faults": [{"fault_type": "process_kill", "duration": "30s"}], "pinned_infra_id": SCHOOL_PIN}
    with TestClient(create_app(orchestrator=orch, mutating_lock=threading.Lock())) as client:
        resp = client.post("/v1/batch/check", json={"name": "b", "stages": [{"steps": [step]}]},
                           headers={"X-Operator-Name": "lab-op"})
    assert resp.status_code == 200, resp.text
    report = resp.json()
    assert not [c for c in report["checks"] if "pin mismatch" in c.get("detail", "")]
    assert seen and set(seen) == {SCHOOL_PIN}
    assert orch._bound == [SCHOOL] and orch._cg_settings_base is None
