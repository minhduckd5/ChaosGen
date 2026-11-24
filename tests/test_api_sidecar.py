"""Phase 1 & Phase 2A FastAPI sidecar — honesty, auth, lock, anti-reapprove, catalog, settings, experiments."""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from chaosgen.api.app import create_app
from chaosgen.orchestrator import ChaosOrchestrator
from chaosgen.schemas.faults import (
    ChaosExperiment,
    FaultType,
    ProcessFaultSpec,
    TargetSpec,
    TargetType,
    scenario_content_id,
)
from chaosgen.schemas.scenarios import AdvisorReport
from chaosgen.storage.atomic_io import append_jsonl_line
from chaosgen.storage.audit import AuditStore


pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402


@pytest.mark.parametrize("payload, message", [
    ({"live_model_mode": "configured"}, "No configured default model"),
    ({"live_model_mode": "fit", "source": "export"}, "cannot be combined"),
])
def test_explicit_live_mode_refuses_missing_default_or_capture(client, monkeypatch, payload, message):
    from chaosgen.api.routes import telemetry
    from chaosgen.config.settings import ChaosGenSettings
    monkeypatch.setattr(telemetry, "load_settings", lambda: ChaosGenSettings())
    response = client.post("/v1/telemetry/analyze", json={"lookback_hours": 1, **payload},
                           headers={"X-Operator-Name": "synthetic"})
    assert response.status_code == 422 and message in response.json()["detail"]


@pytest.fixture(autouse=True)
def _stub_target_selector_ready(monkeypatch):
    """API sidecar unit tests do not require live pod selector matches."""
    import chaosgen.ucal.capability as cap

    monkeypatch.setattr(
        cap,
        "default_target_probe_from_settings",
        lambda _settings, _target: (lambda: True),
    )
    monkeypatch.setattr(cap, "default_crd_lister_from_settings",
                        lambda _settings: (lambda: ["podchaos.chaos-mesh.org"]))
    monkeypatch.setattr(cap, "default_controller_probe_from_settings",
                        lambda _settings: (lambda: True))
    monkeypatch.setattr(cap, "default_run_rbac_probe_from_settings",
                        lambda _settings, **_kwargs: (lambda: True))


def _arm(client: TestClient, orch: ChaosOrchestrator, index: int = 0):
    items = orch.pending_experiments
    identity = scenario_content_id(items[index]) if index < len(items) else "0" * 64
    return client.post(f"/v1/pending/{index}/arm", params={"expected_scenario_id": identity},
                       headers={"X-Operator-Name": "api-tester"})


def _make_experiment(name: str = "api-exp-0", namespace: str = "default") -> ChaosExperiment:
    return ChaosExperiment(
        name=name,
        target=TargetSpec(type=TargetType.SERVICE, name="test-svc", namespace=namespace),
        faults=[
            ProcessFaultSpec(fault_type=FaultType.PROCESS_KILL, duration="10s"),
        ],
    )


def _stub_fast_inject(orch: ChaosOrchestrator) -> None:
    orch.validator.validate = lambda _c: True
    orch._start_dead_mans_switch = lambda: None
    # Steady-state pod inventory is invented; no kubectl invocation is admitted.
    orch.get_module("kubectl-chaos").execute = lambda action, params: {"success": True, "count": 1}

    def _fast_inject():
        orch.last_outcome = "PASS"
        orch.injection_complete()

    def _fast_verify():
        orch.verification_complete()

    orch._execute_injection = _fast_inject
    orch._run_verification = _fast_verify


@pytest.fixture
def orch() -> ChaosOrchestrator:
    return ChaosOrchestrator()


@pytest.fixture
def client(orch: ChaosOrchestrator, tmp_path, monkeypatch) -> TestClient:
    # Test static mounting with generated assets, independently of a Vite build.
    import importlib
    api_module = importlib.import_module("chaosgen.api.app")
    monkeypatch.setattr(api_module, "__file__", str(tmp_path / "chaosgen/api/app.py"))
    (tmp_path / "web/dist/assets").mkdir(parents=True)
    (tmp_path / "web/dist/index.html").write_text("<title>ChaosGen synthetic SPA fixture</title>", encoding="utf-8")
    app = create_app(orchestrator=orch, mutating_lock=threading.Lock(), serve_frontend=True)
    with TestClient(app) as test_client:
        yield test_client


class TestApiHealthAndAuth:
    def test_module_exports_asgi_app_for_uvicorn(self):
        import chaosgen.api.app as api_app

        assert getattr(api_app, "app", None) is not None

    def test_health_ok(self, client: TestClient):
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok"}

    def test_status_idle_has_null_active_run(self, client: TestClient):
        resp = client.get("/v1/status")
        assert resp.status_code == 200
        data = resp.json()
        assert data["state"] == "idle"
        assert data.get("active_run") is None
        assert data.get("pending_count") == 0

    def test_status_reports_a_held_run_claim_between_batch_stages(self, client: TestClient, orch: ChaosOrchestrator):
        assert client.get("/v1/status").json()["run_in_progress"] is False
        orch.claim_api_run()
        try:
            assert client.get("/v1/status").json()["run_in_progress"] is True
        finally:
            orch.release_api_run()

    def test_status_active_run_cleared_when_returning_to_idle(
        self, client: TestClient, orch: ChaosOrchestrator
    ):
        """Stale clock must not leak into active_run after idle (Claude 2c review)."""
        exp = _make_experiment("dash-stale")
        orch.current_experiment = exp
        orch.state = "injecting"
        orch._run_id = "run-stale"
        orch._active_run_started_at = __import__("time").time() - 47
        assert client.get("/v1/status").json()["active_run"]["elapsed_seconds"] >= 40

        orch.halt_active_experiment()
        assert orch._active_run_started_at is None
        # After HALT FSM is typically rollback (still active-display), but clock cleared
        mid = client.get("/v1/status").json()
        if mid["state"] in ("injecting", "verifying", "rollback", "steady_state_check"):
            assert mid["active_run"] is not None
            assert mid["active_run"]["elapsed_seconds"] is None

        orch.state = "idle"
        idle = client.get("/v1/status").json()
        assert idle["state"] == "idle"
        assert idle["active_run"] is None

    def test_status_rollback_keeps_target_clears_elapsed(
        self, client: TestClient, orch: ChaosOrchestrator
    ):
        """Claude backlog: rollback after HALT must keep target/faults, elapsed=None."""
        exp = _make_experiment("dash-rollback")
        orch.current_experiment = exp
        orch.state = "rollback"
        orch._run_id = "run-rb-1"
        orch._active_run_started_at = None  # post-HALT clock clear
        data = client.get("/v1/status").json()
        assert data["state"] == "rollback"
        ar = data["active_run"]
        assert ar is not None
        assert ar["name"] == "dash-rollback"
        assert ar["target"] == "test-svc"
        assert "process_kill" in ar["fault_types"]
        assert ar["elapsed_seconds"] is None

    def test_status_active_run_metadata(self, client: TestClient, orch: ChaosOrchestrator):
        exp = _make_experiment("dash-active")
        orch.current_experiment = exp
        orch.state = "injecting"
        orch._run_id = "run-dash-1"
        orch._active_run_started_at = __import__("time").time() - 12
        resp = client.get("/v1/status")
        assert resp.status_code == 200
        data = resp.json()
        assert data["state"] == "injecting"
        ar = data["active_run"]
        assert ar["name"] == "dash-active"
        assert ar["target"] == "test-svc"
        assert "process_kill" in ar["fault_types"]
        assert ar["elapsed_seconds"] >= 10
        assert ar["run_id"] == "run-dash-1"

    def test_spa_static_serving(self, client: TestClient):
        resp = client.get("/")
        assert resp.status_code == 200
        assert "ChaosGen" in resp.text

    def test_mutating_requires_operator_header(self, client: TestClient):
        for path in (
            "/v1/pending/0/approve-script?expected_scenario_id=0000000000000000000000000000000000000000000000000000000000000000",
            "/v1/pending/0/arm?expected_scenario_id=0000000000000000000000000000000000000000000000000000000000000000",
            "/v1/pending/reject-all",
            "/v1/halt",
            "/v1/catalog/dns-resolution-failure/queue",
            "/v1/experiments/run",
            "/v1/settings",
            "/v1/orphan-sweep",
            "/v1/telemetry/analyze",
            "/v1/telemetry/guided-discover",
        ):
            resp = client.post(path) if path != "/v1/settings" else client.put(path, json={})
            assert resp.status_code == 401, path


class TestApiApproveHonesty:
    def test_approve_empty_pending(self, client: TestClient, orch: ChaosOrchestrator):
        resp = _arm(client, orch)
        assert resp.status_code == 200
        body = resp.json()
        assert body.get("ran") is False
        assert "no pending" in str(body.get("reason") or "")

    def test_approve_invalid_index(self, client: TestClient, orch: ChaosOrchestrator):
        orch.run_ai_experiment(
            AdvisorReport(
                anomalies_found=1,
                generated_experiments=[_make_experiment()],
            )
        )
        resp = _arm(client, orch, 99)
        assert resp.status_code == 200
        body = resp.json()
        assert body.get("ran") is False
        assert "invalid experiment index" in str(body.get("reason") or "")

    def test_approve_sets_api_hitl_and_runs(self, client: TestClient, orch: ChaosOrchestrator):
        # MODIFIED: successful Arm fixtures provide a target-specific baseline.
        from chaosgen.config.infra_id import resolve_infra_id_from_settings

        infra_id = resolve_infra_id_from_settings(orch._cg_settings)
        orch._cg_settings.safety.target_roles[f"{infra_id}|default/test-svc" if infra_id else "default/test-svc"] = "application"
        orch._cg_settings.evaluation.target_criteria["default/test-svc"] = {
            "http_health": {"url": "http://test-svc.default.svc.cluster.local/health"}
        }
        orch.run_ai_experiment(
            AdvisorReport(
                anomalies_found=1,
                generated_experiments=[_make_experiment("hitl-ok")],
            ),
            approved=True,
        )
        _stub_fast_inject(orch)
        resp = _arm(client, orch)
        assert resp.status_code == 200
        body = resp.json()
        assert body.get("ran") is True
        assert orch._audit_path_override == "api_hitl"
        assert orch._audit_actor == "api-tester"

    def test_concurrent_double_approve_one_winner(self, orch: ChaosOrchestrator):
        # MODIFIED: concurrency behavior is tested behind a valid Arm contract.
        from chaosgen.config.infra_id import resolve_infra_id_from_settings

        infra_id = resolve_infra_id_from_settings(orch._cg_settings)
        orch._cg_settings.safety.target_roles[f"{infra_id}|default/test-svc" if infra_id else "default/test-svc"] = "application"
        orch._cg_settings.evaluation.target_criteria["default/test-svc"] = {
            "http_health": {"url": "http://test-svc.default.svc.cluster.local/health"}
        }
        orch.run_ai_experiment(
            AdvisorReport(
                anomalies_found=1,
                generated_experiments=[_make_experiment("once-only")],
            ),
            approved=True,
        )
        identity = scenario_content_id(orch.pending_experiments[0])
        _stub_fast_inject(orch)
        app = create_app(orchestrator=orch, mutating_lock=threading.Lock())
        barrier = threading.Barrier(2)

        def _approve() -> dict:
            with TestClient(app) as c:
                barrier.wait(timeout=5)
                r = c.post(
                    "/v1/pending/0/arm",
                    params={"expected_scenario_id": identity},
                    headers={"X-Operator-Name": "api-tester"},
                )
                if r.status_code == 409:
                    # G2 mutating claim: loser of in-flight API run.
                    detail = ""
                    try:
                        detail = str(r.json().get("detail") or "")
                    except Exception:
                        detail = r.text
                    return {"ran": False, "reason": detail}
                assert r.status_code == 200
                return r.json()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(_approve), pool.submit(_approve)]
            results = [f.result(timeout=60) for f in futures]

        winners = [r for r in results if r.get("ran") is True]
        losers = [r for r in results if r.get("ran") is False]
        assert len(winners) == 1
        assert len(losers) == 1
        loser_reason = str(losers[0].get("reason") or "").lower()
        assert (
            "already approved this queue" in loser_reason
            or "already in progress" in loser_reason
            or "run claim" in loser_reason
            or "arm blocked" in loser_reason
            or "no pending" in loser_reason  # the winner finished and the queue emptied
        )

    def test_direct_approve_rejects_missing_target_baseline(self, client: TestClient, orch: ChaosOrchestrator):
        # MODIFIED: direct API approval must enforce the UI's steady-state gate.
        orch.run_ai_experiment(
            AdvisorReport(anomalies_found=1, generated_experiments=[_make_experiment("no-baseline")]),
            approved=True,
        )
        response = _arm(client, orch)
        assert response.status_code == 200
        assert response.json()["ran"] is False
        assert "steady-state criteria missing" in response.json()["reason"]


class TestApiRejectHalt:
    def test_reject_all(self, client: TestClient, orch: ChaosOrchestrator):
        orch.run_ai_experiment(
            AdvisorReport(
                anomalies_found=2,
                generated_experiments=[
                    _make_experiment("a"),
                    _make_experiment("b"),
                ],
            )
        )
        resp = client.post(
            "/v1/pending/reject-all",
            headers={"X-Operator-Name": "api-tester"},
        )
        assert resp.status_code == 200
        assert resp.json().get("ok") is True
        assert resp.json().get("state") == "idle"
        assert orch.get_pending_experiments() == []

    def test_reject_single_post_and_delete(self, client: TestClient, orch: ChaosOrchestrator):
        orch.run_ai_experiment(
            AdvisorReport(
                anomalies_found=2,
                generated_experiments=[
                    _make_experiment("exp-1"),
                    _make_experiment("exp-2"),
                ],
            )
        )
        # Auth check
        unauth = client.post("/v1/pending/0/reject")
        assert unauth.status_code == 401
        unauth_del = client.delete("/v1/pending/0")
        assert unauth_del.status_code == 401

        # Reject index 0 via POST
        resp = client.post(
            "/v1/pending/0/reject",
            headers={"X-Operator-Name": "api-tester"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data.get("ok") is True
        assert data.get("remaining") == 1
        assert data.get("state") == "pending_approval"

        # Reject remaining via DELETE
        resp_del = client.delete(
            "/v1/pending/0",
            headers={"X-Operator-Name": "api-tester"},
        )
        assert resp_del.status_code == 200
        data_del = resp_del.json()
        assert data_del.get("ok") is True
        assert data_del.get("remaining") == 0
        assert data_del.get("state") == "idle"

        # Reject from empty queue
        resp_empty = client.post(
            "/v1/pending/0/reject",
            headers={"X-Operator-Name": "api-tester"},
        )
        assert resp_empty.status_code == 200
        assert resp_empty.json().get("ok") is False

    def test_halt(self, client: TestClient, orch: ChaosOrchestrator):
        resp = client.post(
            "/v1/halt",
            headers={"X-Operator-Name": "api-tester"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert "ctk_aborted" in body
        assert body.get("path_used") == "api_halt"
        assert body.get("target_scope") == "global"

    def test_halt_target_scope_query(self, client: TestClient):
        resp = client.post(
            "/v1/halt?target_scope=k8s-prod",
            headers={"X-Operator-Name": "api-tester"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body.get("path_used") == "api_halt"
        assert body.get("target_scope") == "k8s-prod"

    def test_gateway_secret_optional_when_unset(self, client: TestClient, monkeypatch):
        monkeypatch.delenv("CHAOSGEN_GATEWAY_SECRET", raising=False)
        resp = client.post(
            "/v1/halt",
            headers={"X-Operator-Name": "api-tester"},
        )
        assert resp.status_code == 200

    def test_gateway_secret_required_when_configured(self, client: TestClient, monkeypatch):
        monkeypatch.setenv("CHAOSGEN_GATEWAY_SECRET", "stage2a-secret")
        denied = client.post(
            "/v1/halt",
            headers={"X-Operator-Name": "api-tester"},
        )
        assert denied.status_code == 401
        wrong = client.post(
            "/v1/halt",
            headers={
                "X-Operator-Name": "api-tester",
                "X-Gateway-Secret": "wrong",
            },
        )
        assert wrong.status_code == 401
        ok = client.post(
            "/v1/halt",
            headers={
                "X-Operator-Name": "api-tester",
                "X-Gateway-Secret": "stage2a-secret",
            },
        )
        assert ok.status_code == 200
        assert ok.json().get("path_used") == "api_halt"


class TestApiAuditVerdict:
    def test_audit_recent_skips_corrupt_tail(self, client: TestClient, tmp_path: Path, monkeypatch):
        path = tmp_path / "audit.jsonl"
        append_jsonl_line(path, {"schema_version": 1, "event_id": "00000000-0000-4000-8000-000000000001",
                                 "timestamp": "2026-01-01T00:00:00Z", "actor": "t",
                                 "event_type": "queued", "path_used": "ai_hitl"})
        path.write_text(path.read_text(encoding="utf-8") + "{not-json\n", encoding="utf-8")
        monkeypatch.setenv("CHAOSGEN_AUDIT_LOG", str(path))
        resp = client.get("/v1/audit/recent")
        assert resp.status_code == 200
        assert resp.json()["count"] >= 1

    def test_verdict_last_404(self, client: TestClient, monkeypatch, tmp_path: Path):
        monkeypatch.setattr(
            "chaosgen.api.routes.verdict.load_verdict_report",
            lambda path=None: (_ for _ in ()).throw(FileNotFoundError("No expectation verdict")),
        )
        resp = client.get("/v1/verdict/last")
        assert resp.status_code == 404

    # MODIFIED: the API must preserve the report and expose truthful legacy GUI labels.
    def test_verdict_last_presentation_and_inconclusive(self, client: TestClient, monkeypatch):
        from chaosgen.evaluation.expectation_verdict import (
            ExpectationCheckResult,
            ExpectationVerdictReport,
        )

        from chaosgen.schemas.scenarios import ExperimentVerdict

        report = ExpectationVerdictReport(
            claim="Checkout recovers after latency",
            verdict=ExperimentVerdict.FAIL,
            rationale="Required health check failed",
            checks=[ExpectationCheckResult(
                id="http_health", check_type="http_health", passed=False,
                message="health endpoint failed",
            )],
            experiment_name="checkout-latency",
        )
        monkeypatch.setattr("chaosgen.api.routes.verdict.load_verdict_report", lambda: report)

        failure = client.get("/v1/verdict/last")
        assert failure.status_code == 200
        assert failure.json()["verdict"] == "fail"
        assert failure.json()["checks"][0]["id"] == "http_health"
        assert failure.json()["presentation"]["status_label"] == "FAILED — IMPROVE"
        assert failure.json()["presentation"]["improvement_notes"]

        report.verdict = ExperimentVerdict.PARTIAL
        report.metadata["run_outcome"] = "INCONCLUSIVE"
        inconclusive = client.get("/v1/verdict/last")
        assert inconclusive.status_code == 200
        assert inconclusive.json()["presentation"]["status_label"] == "INCONCLUSIVE"
        assert "partly met" not in inconclusive.json()["presentation"]["headline"]

        report.verdict = ExperimentVerdict.PASS
        report.metadata.clear()
        report.checks.clear()
        unverified = client.get("/v1/verdict/last")
        assert unverified.status_code == 200
        assert unverified.json()["presentation"]["status_label"] == "UNVERIFIED"

    def test_audit_summary_aggregation(self, client: TestClient, tmp_path: Path, monkeypatch):
        path = tmp_path / "audit_summary.jsonl"
        store = AuditStore(path=path)
        store.emit(event_type="queued", actor="tester", path_used="ai_hitl")
        store.emit(event_type="inject_finished", actor="tester", path_used="ai_hitl", outcome="success")
        store.emit(event_type="rollback", actor="tester", path_used="ai_hitl", outcome="failure")
        store.emit(event_type="inject_finished", actor="tester", path_used="ai_hitl", outcome="aborted")
        store.emit(event_type="approved", actor="tester", path_used="ai_hitl", outcome="success",
                   notes="bypass failover")
        store.emit(event_type="verdict", actor="tester", path_used="ai_hitl", outcome="pass")
        store.emit(event_type="verdict", actor="tester", path_used="ai_hitl", outcome="inconclusive")

        monkeypatch.setenv("CHAOSGEN_AUDIT_LOG", str(path))
        resp = client.get("/v1/audit/summary")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 7
        assert (data["pass"], data["fail"], data["partial"], data["inconclusive"]) == (1, 0, 0, 1)
        assert (data["success"], data["failure"], data["aborted"], data["blocked"]) == (2, 1, 1, 0)


class TestApiPendingEnrichment:
    def test_pending_enriched_fields(self, client: TestClient, orch: ChaosOrchestrator):
        exp = _make_experiment("enriched-exp")
        exp.description = "Downstream service recovers under retry"
        orch.run_ai_experiment(
            AdvisorReport(
                anomalies_found=1,
                generated_experiments=[exp],
            )
        )
        resp = client.get("/v1/pending")
        assert resp.status_code == 200
        data = resp.json()
        assert data["count"] == 1
        item = data["pending"][0]
        assert item["name"] == "enriched-exp"
        assert item["origin"] == "ai_advisor"
        assert item["hypothesis"] == "Downstream service recovers under retry"
        assert item["target"] == "test-svc"
        assert item["consumed"] is False


class TestApiCatalogRoutes:
    def test_catalog_list(self, client: TestClient):
        resp = client.get("/v1/catalog")
        assert resp.status_code == 200
        data = resp.json()
        assert data["count"] > 0
        names = [s["name"] for s in data["scenarios"]]
        assert any("DNS resolution failure" in n for n in names)

    def test_catalog_queue_404(self, client: TestClient):
        resp = client.post(
            "/v1/catalog/non-existent-scenario-xyz/queue",
            headers={"X-Operator-Name": "api-tester"},
        )
        assert resp.status_code == 404

    def test_dns_template_is_refused_not_run_as_latency(self, client: TestClient, orch: ChaosOrchestrator):
        resp = client.post("/v1/catalog/dns-resolution-failure/queue", headers={"X-Operator-Name": "api-tester"})
        assert resp.status_code == 422
        assert "DNS" in resp.json()["detail"]
        assert orch.pending_experiments == []

    def test_catalog_queue_appends_without_overwriting(self, client: TestClient, orch: ChaosOrchestrator):
        # 1. Queue first scenario
        resp1 = client.post(
            "/v1/catalog/upstream-timeout-cascade/queue",
            headers={"X-Operator-Name": "api-tester"},
        )
        assert resp1.status_code == 200
        assert resp1.json()["queued"] is True
        assert len(orch.pending_experiments) == 1

        # 2. The same script again refreshes its entry
        resp2 = client.post(
            "/v1/catalog/upstream-timeout-cascade/queue",
            headers={"X-Operator-Name": "api-tester"},
        )
        assert resp2.status_code == 200
        assert len(orch.pending_experiments) == 1

        # 3. A different script appends; nothing waiting is lost
        first = orch.pending_experiments[0]
        orch.run_ai_experiment(AdvisorReport(anomalies_found=1, generated_experiments=[_make_experiment("other")]))
        assert orch.pending_experiments[0] is first
        rows = client.get("/v1/pending").json()
        assert [row["queue"] for row in rows["pending"]] == ["queued", "approval"]
        assert (rows["approval_count"], rows["queued_count"]) == (1, 1)


class TestApiBatchCheck:
    BATCH = {"name": "two-stage", "stages": [
        {"steps": [{"name": "a", "target": {"type": "service", "name": "cart", "namespace": "default"},
                    "faults": [{"fault_type": "process_kill", "duration": "30s"}]}]},
        {"steps": [{"name": "b", "target": {"type": "service", "name": "checkout", "namespace": "default"},
                    "faults": [{"fault_type": "process_kill", "duration": "30s"}]}]}]}

    def test_requires_operator(self, client: TestClient):
        assert client.post("/v1/batch/check", json=self.BATCH).status_code == 401

    def test_schema_error_is_a_report_not_a_422(self, client: TestClient):
        resp = client.post("/v1/batch/check", json={"name": "x", "stages": []},
                           headers={"X-Operator-Name": "api-tester"})
        assert resp.status_code == 200
        assert resp.json()["valid"] is False and resp.json()["checks"][0]["check"] == "schema"

    def test_valid_batch_uses_the_arm_gate_and_changes_nothing(self, client: TestClient, orch: ChaosOrchestrator,
                                                               monkeypatch):
        seen = []

        def gate(experiment):
            seen.append(experiment.target.name)
            experiment.steady_state_check = {"http_health": "http://synthetic.invalid", "abort_if": {"query": "q"}}
        monkeypatch.setattr(orch, "_direct_run_block_reason", gate)
        state, pending = orch.state, list(orch.pending_experiments)
        resp = client.post("/v1/batch/check", json=self.BATCH, headers={"X-Operator-Name": "api-tester"})
        assert resp.status_code == 200 and resp.json()["valid"] is True
        assert seen == ["cart", "checkout"]
        assert (orch.state, orch.pending_experiments) == (state, pending)

    def _send(self, client, orch, monkeypatch, batch=None, expected=None):
        def gate(experiment):
            experiment.steady_state_check = {"http_health": "http://synthetic.invalid", "abort_if": {"query": "q"}}
            experiment.readiness_state = "ready"
        monkeypatch.setattr(orch, "_direct_run_block_reason", gate)
        headers = {"X-Operator-Name": "api-tester"}
        batch = batch or self.BATCH
        if expected is None:
            expected = client.post("/v1/batch/check", json=batch, headers=headers).json()["content_id"]
        return client.post("/v1/batch/queue", json={"batch": batch, "expected_content_id": expected}, headers=headers)

    def test_send_queues_approved_steps_that_cannot_be_armed_alone(self, client, orch, monkeypatch):
        resp = self._send(client, orch, monkeypatch)
        assert resp.status_code == 200 and resp.json()["injected"] is False
        rows = client.get("/v1/pending").json()["pending"]
        assert [(r["name"], r["queue"], r["batch"]["stage"], r["arm_allowed"]) for r in rows] == [
            ("a", "queued", 1, False), ("b", "queued", 2, False)]
        assert rows[0]["batch"]["content_id"] == resp.json()["content_id"]
        refused = orch.arm_and_run(0, expected_scenario_id=rows[0]["scenario_id"])
        assert refused["ran"] is False and "Arm the batch" in refused["reason"]

    def test_sending_again_queues_a_second_copy_with_its_own_queue_id(self, client, orch, monkeypatch):
        first = self._send(client, orch, monkeypatch).json()
        second = self._send(client, orch, monkeypatch).json()
        # a copy waiting (or running) is never replaced: the same batch can run again later
        assert first["queue_id"] != second["queue_id"] and first["content_id"] == second["content_id"]
        assert len(orch.pending_experiments) == 4
        assert first["names"] == ["a", "b"] and not set(second["names"]) & {"a", "b"}

    def test_a_batch_changed_since_check_is_refused(self, client, orch, monkeypatch):
        resp = self._send(client, orch, monkeypatch, expected="0" * 64)
        assert resp.status_code == 409 and orch.pending_experiments == []

    def test_an_invalid_batch_is_refused_with_its_report(self, client, orch, monkeypatch):
        broken = {**self.BATCH, "gap_seconds": 900}
        resp = self._send(client, orch, monkeypatch, batch=broken, expected="0" * 64)
        assert resp.status_code == 422 and resp.json()["detail"]["report"]["valid"] is False
        assert orch.pending_experiments == []


class TestApiExperimentsRoutes:
    def test_experiments_history(self, client: TestClient, tmp_path: Path, monkeypatch):
        from chaosgen.storage.audit import TargetClusterContext
        path = tmp_path / "exp_hist_audit.jsonl"
        store = AuditStore(path=path)
        ctx = TargetClusterContext(kube_context="minikube", kube_namespace="default")
        store.emit(event_type="inject_started", actor="tester", path_used="operator_direct", run_id="run-123", experiment_name="exp-1", target_cluster_context=ctx)
        store.emit(event_type="inject_finished", actor="tester", path_used="operator_direct", run_id="run-123", outcome="success", target_cluster_context=ctx)

        monkeypatch.setenv("CHAOSGEN_AUDIT_LOG", str(path))
        resp = client.get("/v1/experiments/history")
        assert resp.status_code == 200
        data = resp.json()
        assert data["count"] == 1
        assert data["runs"][0]["run_id"] == "run-123"
        assert data["runs"][0]["outcome"] == "NOT_JUDGED"  # injection finished, nothing judged it
        assert data["runs"][0]["target_namespace"] == "default"

    def test_experiments_run_409_when_not_idle(self, client: TestClient, orch: ChaosOrchestrator):
        orch.state = "injecting"
        payload = _make_experiment("direct-run").model_dump(mode="json")
        resp = client.post(
            "/v1/experiments/run",
            json=payload,
            headers={"X-Operator-Name": "api-tester"},
        )
        assert resp.status_code == 409
        assert "not idle" in resp.json()["detail"]

    def test_experiments_run_422_blast_radius(self, client: TestClient, orch: ChaosOrchestrator):
        # Target in blocked namespace kube-system
        exp = _make_experiment("unsafe-exp", namespace="kube-system")
        payload = exp.model_dump(mode="json")
        resp = client.post(
            "/v1/experiments/run",
            json=payload,
            headers={"X-Operator-Name": "api-tester"},
        )
        assert resp.status_code == 422
        assert "Blast radius validation failed" in resp.json()["detail"]

    def test_experiments_run_blocked_by_gate(self, client: TestClient, orch: ChaosOrchestrator):
        orch._cg_settings.inject.enabled = True
        orch._cg_settings.safety.target_roles = {}
        orch.start_experiment = lambda: pytest.fail("injection was reached")
        resp = client.post(
            "/v1/experiments/run",
            json=_make_experiment("unclassified").model_dump(mode="json"),
            headers={"X-Operator-Name": "api-tester"},
        )
        assert resp.status_code == 422
        assert "no verified workload role" in resp.json()["detail"]
        assert orch.state == "idle"

    def test_experiments_run_success(self, client: TestClient, orch: ChaosOrchestrator):
        from chaosgen.config.infra_id import resolve_infra_id_from_settings

        infra_id = resolve_infra_id_from_settings(orch._cg_settings)
        orch._cg_settings.safety.target_roles[f"{infra_id}|default/test-svc" if infra_id else "default/test-svc"] = "application"
        orch._cg_settings.evaluation.target_criteria["default/test-svc"] = {
            "http_health": {"url": "http://test-svc.default.svc.cluster.local/health"}
        }
        orch._claim_mesh_run = lambda: (False, None)
        _stub_fast_inject(orch)
        exp = _make_experiment("safe-direct-exp")
        payload = exp.model_dump(mode="json")
        resp = client.post(
            "/v1/experiments/run",
            json=payload,
            headers={"X-Operator-Name": "api-tester"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "started"
        assert orch._audit_path == "operator_direct"


class TestApiSettingsRoutes:
    def test_settings_get_masked(self, client: TestClient):
        resp = client.get("/v1/settings")
        assert resp.status_code == 200
        data = resp.json()
        assert "settings" in data

    def test_settings_put_409_when_active(self, client: TestClient, orch: ChaosOrchestrator):
        orch.state = "injecting"
        resp = client.put(
            "/v1/settings",
            json={"developer_mode": True},
            headers={"X-Operator-Name": "api-tester"},
        )
        assert resp.status_code == 409

    def test_settings_put_success(self, client: TestClient, orch: ChaosOrchestrator, tmp_path: Path, monkeypatch):
        settings_file = tmp_path / "settings.yaml"
        monkeypatch.setattr("chaosgen.config.settings.SETTINGS_FILE", settings_file)
        resp = client.put(
            "/v1/settings",
            json={"developer_mode": True},
            headers={"X-Operator-Name": "api-tester"},
        )
        assert resp.status_code == 200
        assert resp.json()["saved"] is True
        # --- START MODIFICATION ---
        # Assert settings mutation sets api_config, never api_hitl
        assert orch._audit_actor == "api-tester"
        assert orch._audit_path_override == "api_config"
        assert orch._audit_path_override != "api_hitl"
        # --- END MODIFICATION ---


class TestApiControlOrphanSweep:
    def test_orphan_sweep(self, client: TestClient, orch: ChaosOrchestrator):
        resp = client.post(
            "/v1/orphan-sweep?older_than_seconds=0",
            headers={"X-Operator-Name": "api-tester"},
        )
        assert resp.status_code == 200
        body = resp.json()
        # G3: honest unsupported — ledger retained
        assert body["swept"] is False
        assert body.get("cleanup_supported") is False
        assert body.get("removed_count") == 0


class TestApiTelemetryRoutes:
    def test_telemetry_ready(self, client: TestClient):
        resp = client.get("/v1/telemetry/ready")
        assert resp.status_code == 200
        assert "ready" in resp.json()

    def test_telemetry_check(self, client: TestClient):
        resp = client.post(
            "/v1/telemetry/check",
            json={"prom_url": "http://127.0.0.1:9090", "loki_url": "http://127.0.0.1:3100"},
        )
        assert resp.status_code == 200
        assert "prometheus" in resp.json()
        assert "loki" in resp.json()

    def test_waiting_queue_does_not_block_analysis(self, client: TestClient, orch: ChaosOrchestrator, monkeypatch):
        from chaosgen.api.routes import telemetry
        from chaosgen.config.settings import ChaosGenSettings

        monkeypatch.setattr(telemetry, "load_settings", lambda: ChaosGenSettings())
        waiting = _make_experiment("unapproved-1")
        orch.pending_experiments = [waiting]
        resp = client.post(
            "/v1/telemetry/analyze",
            json={"lookback_hours": 1, "live_model_mode": "configured"},
            headers={"X-Operator-Name": "api-tester"},
        )
        # it reaches validation (no telemetry is read) instead of the old queue conflict
        assert resp.status_code == 422
        assert orch.pending_experiments == [waiting]

    def test_telemetry_guided_discover_serializes_catalog(self, client: TestClient, monkeypatch):
        from chaosgen.telemetry.guided_discovery import DiscoveredQuery, GuidedCatalog

        catalog = GuidedCatalog(
            queries=[
                DiscoveredQuery(
                    id="traffic:http_requests_total",
                    bucket="traffic",
                    metric="http_requests_total",
                    query='sum(rate(http_requests_total{namespace="default"}[5m]))',
                    source="prometheus",
                    suggested=True,
                    service_label="service",
                    display_name="http_requests_total",
                ),
                DiscoveredQuery(
                    id="errors:http_errors_total",
                    bucket="errors",
                    metric="http_errors_total",
                    query='sum(rate(http_errors_total{namespace="default"}[5m]))',
                    source="prometheus",
                    suggested=False,
                    service_label="service",
                ),
            ],
            service_label="service",
            stack_summary="HTTP/RPC + cAdvisor",
            warnings=[],
        )

        def _fake_probe(prom_url, loki_url, namespace="default"):
            return {"ok": True, "catalog": catalog, "namespace": namespace}

        monkeypatch.setattr(
            "chaosgen.api.routes.telemetry.probe_guided_catalog_endpoints",
            _fake_probe,
        )
        resp = client.post(
            "/v1/telemetry/guided-discover",
            json={"namespace": "default"},
            headers={"X-Operator-Name": "api-tester"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        assert body["query_count"] == 2
        assert body["suggested_count"] == 1
        assert body["queries"][0]["bucket"] == "traffic"
        assert "http_requests_total" in body["queries"][0]["query"]

    def test_telemetry_analyze_custom_requires_queries(self, client: TestClient, orch: ChaosOrchestrator):
        orch.pending_experiments = []
        resp = client.post(
            "/v1/telemetry/analyze",
            json={"lookback_hours": 1, "ingest_mode": "custom", "custom_queries": []},
            headers={"X-Operator-Name": "api-tester"},
        )
        assert resp.status_code == 422
        assert "Select at least one metric" in resp.json()["detail"]


class TestApiEventsStream:
    @pytest.mark.anyio
    async def test_events_stream_handshake(self, orch: ChaosOrchestrator):
        from chaosgen.api.routes.events import event_stream
        resp = await event_stream(orch=orch)
        assert resp.media_type == "text/event-stream"
        gen = resp.body_iterator
        first_chunk = await anext(gen)
        assert "connected" in first_chunk
        assert "idle" in first_chunk
        await gen.aclose()
