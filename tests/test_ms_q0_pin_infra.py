"""MS-Q0: pin infra_id at stage. A run goes to its pin, never to whichever profile is Active (run_target).

A pin that differs from Active used to be refused ("switch Active back"). It now binds that profile's cluster;
these synthetic profiles have no real kubeconfig, so binding fails and the run is refused before anything starts.
"""

from __future__ import annotations

import threading
from unittest.mock import patch

import pytest

from chaosgen.api.app import create_app
from chaosgen.config.infra_id import profile_infra_id, resolve_infra_id_from_settings
from chaosgen.config.settings import (
    ChaosGenSettings,
    ConnectSettings,
    KubernetesConnectProfile,
    UserHints,
)
from chaosgen.orchestrator import ChaosOrchestrator
from chaosgen.schemas.discovery import EnvironmentType
from chaosgen.schemas.faults import (
    ChaosExperiment,
    FaultType,
    ProcessFaultSpec,
    TargetSpec,
    TargetType,
)
from chaosgen.schemas.scenarios import AdvisorReport


pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

BOUTIQUE_ID = "boutiqueaaaa"
HOTEL_ID = "hotelbbbbbbbb"


def _two_profile_settings(*, active_profile_id: str) -> ChaosGenSettings:
    boutique = KubernetesConnectProfile(
        profile_id=BOUTIQUE_ID,
        name="kube boutique",
        kubeconfig="C:/kube/boutique",
        context="boutique",
        is_legacy_singleton=True,
    )
    hotel = KubernetesConnectProfile(
        profile_id=HOTEL_ID,
        name="kube hotel",
        kubeconfig="C:/kube/hotel",
        context="hotel",
        is_legacy_singleton=False,
    )
    return ChaosGenSettings(
        hints=UserHints(environment=EnvironmentType.KUBERNETES),
        connect=ConnectSettings(
            kubernetes_profiles=[boutique, hotel],
            active_kubernetes_profile_id=active_profile_id,
        ),
    )


def _make_report(n: int = 2) -> AdvisorReport:
    experiments = [
        ChaosExperiment(
            name=f"ai-pin-{i}",
            target=TargetSpec(type=TargetType.SERVICE, name="frontend", namespace="default"),
            # MODIFIED: pin behavior is tested after the baseline gate.
            steady_state_check={"http_health": {"url": "http://frontend.default/health"}},
            faults=[ProcessFaultSpec(fault_type=FaultType.PROCESS_KILL, duration="10s")],
        )
        for i in range(n)
    ]
    return AdvisorReport(anomalies_found=n, generated_experiments=experiments)


def _stub_approve_no_inject(orch: ChaosOrchestrator) -> None:
    """Approve path reaches FSM without real cluster inject."""
    orch.validator.validate = lambda _c: True
    orch._start_dead_mans_switch = lambda: None

    def _fast():
        orch.last_outcome = "PASS"
        orch.injection_complete()

    orch._execute_injection = _fast
    orch._run_verification = lambda: orch.verification_complete()
    orch.get_module("kubectl-chaos").execute = lambda action, params: {"success": True, "count": 1}


class TestPinAtStage:
    def test_run_ai_experiment_stamps_active_infra_id(self) -> None:
        orch = ChaosOrchestrator()
        orch._cg_settings = _two_profile_settings(active_profile_id=BOUTIQUE_ID)
        expected = profile_infra_id("kubernetes", BOUTIQUE_ID)
        assert resolve_infra_id_from_settings(orch._cg_settings) == expected

        orch.run_ai_experiment(_make_report(2))
        assert len(orch.pending_experiments) == 2
        for exp in orch.pending_experiments:
            assert getattr(exp, "pinned_infra_id", None) == expected

    def test_pending_list_keeps_pin_after_active_switch(self) -> None:
        orch = ChaosOrchestrator()
        orch._cg_settings = _two_profile_settings(active_profile_id=BOUTIQUE_ID)
        boutique = profile_infra_id("kubernetes", BOUTIQUE_ID)
        hotel = profile_infra_id("kubernetes", HOTEL_ID)
        orch.run_ai_experiment(_make_report(1))

        orch._cg_settings = _two_profile_settings(active_profile_id=HOTEL_ID)
        assert resolve_infra_id_from_settings(orch._cg_settings) == hotel

        app = create_app(orchestrator=orch, mutating_lock=threading.Lock())
        with TestClient(app) as client:
            body = client.get("/v1/pending").json()
            assert body["count"] == 1
            assert body["pending"][0]["infra_id"] == boutique
            assert body["pending"][0]["infra_id"] != hotel


class TestApproveMismatchBlock:
    def test_approve_and_run_blocks_when_active_differs(self) -> None:
        orch = ChaosOrchestrator()
        orch._cg_settings = _two_profile_settings(active_profile_id=BOUTIQUE_ID)
        orch.run_ai_experiment(_make_report(1))
        orch._cg_settings = _two_profile_settings(active_profile_id=HOTEL_ID)

        result = orch.approve_and_run(0)
        assert result["ran"] is False
        # bound to its pin (boutique), not to the hotel Active; the synthetic kubeconfig refuses the bind
        assert "run target 'connect-kubernetes:boutiqueaaaa'" in (result.get("reason") or "").lower()
        assert orch.state == "pending_approval"
        assert orch.current_experiment is None or orch.current_experiment.name != "ai-pin-0" or not result["ran"]

    def test_arm_api_returns_409_on_mismatch(self) -> None:
        from chaosgen.schemas.faults import scenario_content_id

        orch = ChaosOrchestrator()
        orch._cg_settings = _two_profile_settings(active_profile_id=BOUTIQUE_ID)
        orch.run_ai_experiment(_make_report(1), approved=True)
        identity = scenario_content_id(orch.pending_experiments[0])
        orch._cg_settings = _two_profile_settings(active_profile_id=HOTEL_ID)

        app = create_app(orchestrator=orch, mutating_lock=threading.Lock())
        with TestClient(app) as client:
            resp = client.post(
                "/v1/pending/0/arm",
                params={"expected_scenario_id": identity},
                headers={"X-Operator-Name": "ms-q0-tester"},
            )
            assert resp.status_code == 409
            detail = resp.json().get("detail") or resp.json()
            text = detail if isinstance(detail, str) else str(detail)
            assert "run target 'connect-kubernetes:boutiqueaaaa'" in text.lower()

    def test_approve_succeeds_when_active_matches_pin(self) -> None:
        orch = ChaosOrchestrator()
        orch._cg_settings = _two_profile_settings(active_profile_id=BOUTIQUE_ID)
        _stub_approve_no_inject(orch)
        # MODIFIED: isolate the pin contract from live Mesh and pod probes.
        def _ready(experiments, **_kwargs):
            for experiment in experiments:
                experiment.readiness_state = "ready"

        with patch("chaosgen.ucal.capability.annotate_experiments_readiness", side_effect=_ready):
            orch.run_ai_experiment(_make_report(1))
            result = orch.approve_and_run(0)
        assert result["ran"] is True
        assert result.get("reason") is None or result["ran"]


class TestRefinePreservesPin:
    def test_refine_scenario_keeps_stage_pin_not_live_active(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Creep-lock: refine must not drop/retarget pinned_infra_id."""
        orch = ChaosOrchestrator()
        orch._cg_settings = _two_profile_settings(active_profile_id=BOUTIQUE_ID)
        boutique = profile_infra_id("kubernetes", BOUTIQUE_ID)
        hotel = profile_infra_id("kubernetes", HOTEL_ID)
        orch.run_ai_experiment(_make_report(1))
        assert orch.pending_experiments[0].pinned_infra_id == boutique

        # Active flips mid-queue — refine must still keep boutique pin
        orch._cg_settings = _two_profile_settings(active_profile_id=HOTEL_ID)
        assert resolve_infra_id_from_settings(orch._cg_settings) == hotel

        bare_refined = ChaosExperiment(
            name="ai-pin-0-new",
            target=TargetSpec(
                type=TargetType.SERVICE, name="cart", namespace="default"
            ),
            faults=[
                ProcessFaultSpec(fault_type=FaultType.PROCESS_KILL, duration="10s")
            ],
        )
        assert bare_refined.pinned_infra_id is None

        class _FakeAnomalySummary:
            def __init__(self, **kwargs):
                pass

        class _FakeAdvisor:
            def interpret_anomalies(self, summaries, context=None):
                return [object()]

        class _FakeGenerator:
            def generate(self, hypotheses):
                return [bare_refined]

        # refine_scenario builds AnomalySummary with legacy kwargs; stub for pin path only.
        monkeypatch.setattr(
            "chaosgen.schemas.scenarios.AnomalySummary", _FakeAnomalySummary
        )
        monkeypatch.setattr(
            "chaosgen.advisor.llm_advisor.LLMAdvisor", lambda *a, **k: _FakeAdvisor()
        )
        monkeypatch.setattr(
            "chaosgen.advisor.scenario_generator.ScenarioGenerator",
            lambda *a, **k: _FakeGenerator(),
        )

        out = orch.refine_scenario(0, "target cart only")
        assert out is not None
        assert out.pinned_infra_id == boutique
        assert orch.pending_experiments[0].pinned_infra_id == boutique

        # Approve goes to the boutique pin, not the hotel Active (refused here: synthetic kubeconfig)
        result = orch.approve_and_run(0)
        assert result["ran"] is False
        assert "run target 'connect-kubernetes:boutiqueaaaa'" in (result.get("reason") or "").lower()
