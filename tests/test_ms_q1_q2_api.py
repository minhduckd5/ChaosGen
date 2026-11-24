"""MS-Q1/Q2 API: pending active_infra_id + active-run log."""

from __future__ import annotations

import threading

import pytest

from chaosgen.api.app import create_app
from chaosgen.config.infra_id import profile_infra_id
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


def _settings(active: str) -> ChaosGenSettings:
    return ChaosGenSettings(
        hints=UserHints(environment=EnvironmentType.KUBERNETES),
        connect=ConnectSettings(
            kubernetes_profiles=[
                KubernetesConnectProfile(
                    profile_id=BOUTIQUE_ID,
                    name="kube boutique",
                    kubeconfig="C:/kube/boutique",
                    context="boutique",
                    is_legacy_singleton=True,
                ),
                KubernetesConnectProfile(
                    profile_id=HOTEL_ID,
                    name="kube hotel",
                    kubeconfig="C:/kube/hotel",
                    context="hotel",
                ),
            ],
            active_kubernetes_profile_id=active,
        ),
    )


def test_pending_includes_active_infra_id_and_pins():
    orch = ChaosOrchestrator()
    orch._cg_settings = _settings(BOUTIQUE_ID)
    boutique = profile_infra_id("kubernetes", BOUTIQUE_ID)
    orch.run_ai_experiment(
        AdvisorReport(
            anomalies_found=1,
            generated_experiments=[
                ChaosExperiment(
                    name="q1-exp",
                    target=TargetSpec(
                        type=TargetType.SERVICE, name="frontend", namespace="default"
                    ),
                    faults=[
                        ProcessFaultSpec(
                            fault_type=FaultType.PROCESS_KILL, duration="10s"
                        )
                    ],
                )
            ],
        )
    )
    orch._cg_settings = _settings(HOTEL_ID)
    hotel = profile_infra_id("kubernetes", HOTEL_ID)

    app = create_app(orchestrator=orch, mutating_lock=threading.Lock())
    with TestClient(app) as client:
        body = client.get("/v1/pending").json()
        assert body["active_infra_id"] == hotel
        assert body["pending"][0]["infra_id"] == boutique


def test_active_run_log_endpoint_idle():
    orch = ChaosOrchestrator()
    app = create_app(orchestrator=orch, mutating_lock=threading.Lock())
    with TestClient(app) as client:
        body = client.get("/v1/runs/active/log").json()
        assert body["state"] == "idle"
        assert body["active"] is False
        assert isinstance(body["lines"], list)
        assert len(body["lines"]) >= 1


def test_active_run_log_uses_recorded_verbose():
    orch = ChaosOrchestrator()
    orch._run_id = "run-q2-test"
    orch.state = "injecting"
    orch._record_run_verbose(
        {
            "journal_path": None,
            "stdout": "ctk line one\nctk line two",
            "stderr": "",
        }
    )
    app = create_app(orchestrator=orch, mutating_lock=threading.Lock())
    with TestClient(app) as client:
        body = client.get("/v1/runs/active/log").json()
        assert body["run_id"] == "run-q2-test"
        assert body["active"] is True
        joined = "\n".join(body["lines"])
        assert "ctk line one" in joined
        assert "ctk_stdio" in body["sources"]
