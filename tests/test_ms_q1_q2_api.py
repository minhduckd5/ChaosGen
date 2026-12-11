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


def test_active_run_log_traces_target_events_timing_and_verdict(tmp_path, monkeypatch):
    import json

    from chaosgen.advisor import report_store
    from chaosgen.storage.audit import AuditEvent, TargetClusterContext

    run_id = "4172a5b9-ad8e-4c9d-b858-a8ed2ecb3abb"
    monkeypatch.setenv("CHAOSGEN_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setattr(report_store, "LAST_VERDICT_FILE", tmp_path / "last_verdict.json")
    log = tmp_path / "audit.jsonl"
    ctx = TargetClusterContext(kube_context="lab", kube_namespace="default")
    for at, event, outcome in (
        ("2026-11-24T04:00:34+00:00", "approved", None),
        ("2026-11-24T04:00:35+00:00", "inject_started", None),
        ("2026-11-24T04:01:05+00:00", "inject_finished", "success"),
        ("2026-11-24T04:02:35+00:00", "verdict", "pass"),
    ):
        event_row = AuditEvent(actor="tester", event_type=event, outcome=outcome, path_used="api_hitl",
                               run_id=run_id, target_cluster_context=ctx, timestamp=at)
        with log.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(event_row.model_dump(mode="json")) + "\n")
    verdict_file = report_store.run_verdict_path(run_id)
    verdict_file.parent.mkdir(parents=True)
    verdict_file.write_text(json.dumps({
        "claim": "checkoutservice stays ready", "verdict": "pass", "rationale": "all checks held",
        "checks": [{"id": "ready", "check_type": "prometheus_threshold", "passed": True,
                    "observed": 1.0, "threshold": 1.0, "op": ">=", "message": "no breach (query=up)"}],
        "metadata": {"run_outcome": "PASS", "hypothesis_outcome": "PASS", "cleanup_status": "pass",
                     "recovery_status": "pass", "effect": {"status": "observed", "detail": "traffic dropped"}},
    }), encoding="utf-8")

    orch = ChaosOrchestrator()
    orch._run_id = run_id
    orch.current_experiment = ChaosExperiment(
        name="live-partition",
        target=TargetSpec(type=TargetType.SERVICE, name="checkoutservice", namespace="default"),
        faults=[ProcessFaultSpec(fault_type=FaultType.PROCESS_KILL, duration="30s")],
    )
    app = create_app(orchestrator=orch, mutating_lock=threading.Lock())
    with TestClient(app) as client:
        body = client.get("/v1/runs/active/log").json()

    joined = "\n".join(body["lines"])
    assert {"experiment", "audit", "verdict"} <= set(body["sources"])
    assert "target: service default/checkoutservice" in joined
    assert "fault 1: process_kill for 30s" in joined
    assert "[inject_finished] outcome=success actor=tester path=api_hitl ctx=lab ns=default" in joined
    assert "+   31.0s [inject_finished]" in joined
    assert "timing: approve -> inject 1.0s | fault active 30.0s | verification 90.0s | total 121.0s" in joined
    assert "cleanup: pass | recovery: pass" in joined
    assert "check [PASS] ready prometheus_threshold observed 1 (needs >= 1)" in joined
    assert "effect: observed - traffic dropped" in joined


def test_active_run_log_lists_every_parallel_step():
    from chaosgen.schemas.faults import NetworkFaultSpec

    main = ChaosExperiment(
        name="s2a", target=TargetSpec(type=TargetType.SERVICE, name="cartservice", namespace="default"),
        faults=[ProcessFaultSpec(fault_type=FaultType.PROCESS_KILL, duration="30s")],
    )
    peer = ChaosExperiment(
        name="s2b", target=TargetSpec(type=TargetType.SERVICE, name="emailservice", namespace="default"),
        faults=[NetworkFaultSpec(fault_type=FaultType.NETWORK_LATENCY, duration="30s", latency="100ms")],
    )
    orch = ChaosOrchestrator()
    orch.current_experiment, orch._run_steps = main, [main, peer]
    app = create_app(orchestrator=orch, mutating_lock=threading.Lock())
    with TestClient(app) as client:
        lines = client.get("/v1/runs/active/log").json()["lines"]
    assert "2 steps in parallel, one run" in lines
    assert lines.index("step 1 s2a (main)") < lines.index("  target: service default/cartservice")
    assert "step 2 s2b (parallel)" in lines and "  target: service default/emailservice" in lines
    assert any(line.startswith("  fault 1: network_latency for 30s") and "latency=100ms" in line for line in lines)

    orch.current_experiment = peer  # a later run must not reuse the earlier stage's steps
    with TestClient(app) as client:
        lines = client.get("/v1/runs/active/log").json()["lines"]
    assert "target: service default/emailservice" in lines and not any("parallel" in line for line in lines)


def test_inconclusive_verdict_names_its_reasons_in_the_card_and_the_log(tmp_path, monkeypatch):
    import json

    from chaosgen.advisor import report_store
    from chaosgen.api.routes.verdict import _presented
    from chaosgen.evaluation.expectation_verdict import ExpectationVerdictReport

    run_id = "78e55144-c979-4983-9da2-3108dbb106ff"
    monkeypatch.setenv("CHAOSGEN_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setattr(report_store, "LAST_VERDICT_FILE", tmp_path / "last_verdict.json")
    reason = "parallel step s2b on default/emailservice was INCONCLUSIVE (no change in callers' latency)"
    body = {"claim": "cart ready", "verdict": "inconclusive", "rationale": f"held; run inconclusive: {reason}", "checks": [],
            "metadata": {"run_id": run_id, "run_outcome": "INCONCLUSIVE", "cleanup_status": "pass",
                         "recovery_status": "pass", "effect": {"status": "observed", "detail": "pod replaced"},
                         "inconclusive_reasons": [reason],
                         "peers": [{"name": "s2b", "target": "default/emailservice", "outcome": "INCONCLUSIVE",
                                    "hypothesis": "PASS", "recovery": "pass",
                                    "effect": {"status": "none", "detail": "no change in callers' latency"}}]}}
    notes = _presented(ExpectationVerdictReport.model_validate(body))["presentation"]["improvement_notes"]
    assert notes == [f"{reason[0].upper()}{reason[1:]}.",
                     "Address these and repeat the run before accepting the resilience claim."]
    path = report_store.run_verdict_path(run_id)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(body), encoding="utf-8")

    orch = ChaosOrchestrator()
    orch._run_id = run_id
    app = create_app(orchestrator=orch, mutating_lock=threading.Lock())
    with TestClient(app) as client:
        lines = client.get("/v1/runs/active/log").json()["lines"]
    assert ("parallel step s2b on default/emailservice: INCONCLUSIVE | hypothesis PASS | recovery pass"
            " | effect: no change in callers' latency") in lines
    assert f"inconclusive because: {reason}" in lines
