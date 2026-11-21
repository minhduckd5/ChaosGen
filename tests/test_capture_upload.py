"""Bounded synthetic upload transport; no lab data or model deserialization."""
import json
import hashlib
from pathlib import Path
from threading import Lock
from types import SimpleNamespace

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest

from chaosgen.api.routes import telemetry
from chaosgen.config.settings import ChaosGenSettings
from chaosgen.ml import adaptive_selection
from tests.test_telemetry_evidence import write_capture

BODY = json.dumps({"schema": "lab-candidate-numeric-capture/1"})
HEADERS = {"Content-Type": "application/json", "X-Operator-Name": "synthetic",
           "X-Capture-Provenance": "synthetic-lab-aggregates"}


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(telemetry.tempfile, "tempdir", str(tmp_path))
    monkeypatch.delenv("CHAOSGEN_GATEWAY_SECRET", raising=False)
    app = FastAPI()
    app.include_router(telemetry.router)
    app.state.orchestrator = SimpleNamespace(pending_experiments=[], set_audit_context=lambda **k: None)
    app.state.mutating_lock = Lock()
    with TestClient(app) as client:
        yield client
    assert not list(tmp_path.glob("chaosgen-capture-*"))


@pytest.mark.parametrize("refuse", [False, True])
def test_upload_reuses_adaptive_analyze_and_always_removes_capture(client, monkeypatch, refuse):
    paths = []
    def analyze(payload, **kwargs):
        path = Path(payload.export_path); paths.append(path)
        assert path.read_text() == BODY
        assert payload.analysis_mode == "adaptive" and payload.source == "export"
        assert not payload.generate_scenarios and kwargs["force"] is False
        if refuse:
            raise HTTPException(422, "UNSUPPORTED_PROFILE: NO_REGISTERED_BUNDLES")
        return {"analyzed": True, "candidate_details": {"selection": {"reason": "KEEP_CURRENT"}}}
    monkeypatch.setattr(telemetry, "telemetry_analyze", analyze)
    result = client.post("/v1/telemetry/analyze-capture", content=BODY, headers=HEADERS)
    assert result.status_code == (422 if refuse else 200)
    assert len(paths) == 1 and not paths[0].exists()


@pytest.mark.parametrize("case,status", [("operator", 401), ("gateway", 401), ("provenance", 422),
    ("mime", 415), ("json", 422), ("schema", 422), ("size", 413)])
def test_upload_rejects_unsafe_or_invalid_requests(client, monkeypatch, case, status):
    headers = HEADERS.copy(); body = BODY
    if case == "operator": headers.pop("X-Operator-Name")
    elif case == "gateway": monkeypatch.setenv("CHAOSGEN_GATEWAY_SECRET", "synthetic-secret")
    elif case == "provenance": headers.pop("X-Capture-Provenance")
    elif case == "mime": headers["Content-Type"] = "text/plain"
    elif case == "json": body = "not-json"
    elif case == "schema": body = '{}'
    elif case == "size": monkeypatch.setattr(telemetry, "MAX_CAPTURE_UPLOAD_BYTES", 8)
    def forbidden(*args, **kwargs):
        pytest.fail("Rejected uploads must not reach Analyze")
    monkeypatch.setattr(telemetry, "telemetry_analyze", forbidden)
    result = client.post("/v1/telemetry/analyze-capture", content=body, headers=headers)
    assert result.status_code == status


def test_real_empty_registry_refusal_survives_upload(client, monkeypatch, tmp_path):
    monkeypatch.setattr(adaptive_selection, "REGISTRY_PATH", tmp_path / "missing-registry.json")
    monkeypatch.setattr(telemetry, "load_settings", lambda: ChaosGenSettings())
    monkeypatch.setattr(telemetry, "resolve_prometheus_url", lambda: "")
    monkeypatch.setattr(telemetry, "resolve_loki_url", lambda: "")
    result = client.post("/v1/telemetry/analyze-capture", content=BODY, headers=HEADERS)
    assert result.status_code == 422
    assert result.json()["detail"] == "UNSUPPORTED_PROFILE: NO_REGISTERED_BUNDLES"


def test_concurrent_capture_is_rejected_without_reading_or_queueing(client):
    assert telemetry._CAPTURE_UPLOAD_LOCK.acquire(blocking=False)
    try:
        response = client.post("/v1/telemetry/analyze-capture", content=BODY, headers=HEADERS)
        assert response.status_code == 429
    finally:
        telemetry._CAPTURE_UPLOAD_LOCK.release()


def evidence_envelope(tmp_path):
    baseline = write_capture(tmp_path / "baseline.json", 360, 60, services=("adservice",))
    observed = write_capture(tmp_path / "observed.json", 3960, 5, peak_ticks=[4080, 4140], services=("adservice",))
    return {"observations": [json.loads(observed.read_bytes())],
            "baseline": [json.loads(baseline.read_bytes())]}


def test_evidence_upload_compares_baseline_without_provider_or_legacy_review(client, monkeypatch, tmp_path):
    from chaosgen.evaluation import openai_inspection

    def forbidden(*args, **kwargs):
        pytest.fail("Deterministic evidence must not contact a provider or stage a frozen Review")

    monkeypatch.setattr(telemetry, "telemetry_analyze", forbidden)
    monkeypatch.setattr(openai_inspection, "OpenAIInspectionTransport", forbidden)
    body = evidence_envelope(tmp_path)
    response = client.post("/v1/telemetry/analyze-capture?analysis_mode=evidence", json=body, headers=HEADERS)
    assert response.status_code == 200
    result = response.json()
    assert result["inspection_status"] == "not_requested" and result["inspection"] is None
    memory = result["report"]["services"][0]["signals"]["memory_working_set"]
    assert memory["peak"] == {"value": 140, "minute_end": 4080}
    assert memory["baseline_comparison"]["outside_minutes"] == 2
    triage = result["report"]["services"][0]["triage"]
    assert triage["verdict"] == "transient" and not triage["experiment_eligible"]
    assert triage["deviations"][0]["longest_episode_minutes"] == 2
    assert "review_id" not in result and client.app.state.orchestrator.pending_experiments == []

    response = client.post("/v1/telemetry/analyze-capture?analysis_mode=evidence&inspect_model=true",
                           json=body, headers=HEADERS)
    assert response.status_code == 200 and response.json()["inspection_status"] == "unconfigured"
    assert response.json()["report"] == result["report"]


def test_evidence_upload_uses_http_evidence_and_rejects_a_mismatched_file(client, monkeypatch, tmp_path):
    from tests.test_http_evidence import BASE_START, OBS_START, evidence

    monkeypatch.setattr(telemetry, "telemetry_analyze", lambda *a, **k: pytest.fail("No legacy review"))
    body = evidence_envelope(tmp_path)
    body["http"] = evidence(OBS_START, 5, errors={4080: 0.5, 4140: 0.5})
    body["http_baseline"] = [evidence(BASE_START, 60)]
    response = client.post("/v1/telemetry/analyze-capture?analysis_mode=evidence", json=body, headers=HEADERS)
    assert response.status_code == 200, response.text
    report = response.json()["report"]
    triage = report["services"][0]["triage"]
    assert (triage["verdict"], triage["impact"]) == ("eligible", "observed")
    assert report["user_impact"]["status"] == "evaluated"
    assert client.app.state.orchestrator.pending_experiments == []

    body["http"] = evidence(OBS_START, 4)
    assert client.post("/v1/telemetry/analyze-capture?analysis_mode=evidence", json=body,
                       headers=HEADERS).status_code == 422


def test_evidence_upload_with_authenticated_provider_retains_rejected_assessment(client, monkeypatch, tmp_path):
    from chaosgen.config import secrets
    from chaosgen.evaluation import openai_inspection

    class Inspection:
        receipts = []

        def __init__(self, client, base_url, key, model, *, reserve_full_input, combo_models):
            assert base_url == "https://provider.invalid/v1" and key == "synthetic-provider-secret"
            assert model == "synthetic-model" and reserve_full_input
            assert combo_models == ""

        def count_input_tokens(self, system, data):
            assert "adservice" not in data and "synthetic-provider-secret" not in data
            return 128

        async def complete(self, system, data, *, max_output_tokens):
            assert max_output_tokens == 512
            return '{"action":"assess","assessment":"unusual","citations":["memory_working_set@4020"]}'

    monkeypatch.setenv("CHAOSGEN_GATEWAY_SECRET", "synthetic-gateway-secret")
    monkeypatch.setenv("CHAOSGEN_INSPECTION_BASE_URL", "https://provider.invalid/v1")
    monkeypatch.setenv("CHAOSGEN_INSPECTION_MODEL", "synthetic-model")
    monkeypatch.delenv(secrets.INSPECTION_API_KEY, raising=False)
    credentials = tmp_path / "synthetic-credentials.env"
    credentials.write_text(f"{secrets.INSPECTION_API_KEY}=synthetic-provider-secret\n", encoding="utf-8")
    credentials.chmod(0o600)
    monkeypatch.setattr(secrets, "_ENV_FILE", credentials)
    monkeypatch.setenv("CHAOSGEN_INSPECTION_RESERVE_FULL_INPUT", "1")
    monkeypatch.delenv("CHAOSGEN_INSPECTION_COMBO_MODELS", raising=False)
    monkeypatch.setattr(openai_inspection, "OpenAIInspectionTransport", Inspection)
    body = evidence_envelope(tmp_path)
    path = "/v1/telemetry/analyze-capture?analysis_mode=evidence&inspect_model=true"
    assert client.post(path, json=body, headers=HEADERS).status_code == 401
    response = client.post(path, json=body, headers={**HEADERS, "X-Gateway-Secret": "synthetic-gateway-secret"})
    assert response.status_code == 200 and "synthetic-provider-secret" not in response.text
    result = response.json()
    assert result["inspection_status"] == "partial"
    service, = result["inspection"]["services"]
    assert service["rejected_assessment"]["evidence"][0]["value"] == 110
    assert service["baseline_deviations"][0]["value"] == 140


@pytest.mark.parametrize(("case", "status"), [("provenance", 422), ("overlap", 422), ("count", 422), ("size", 413)])
def test_evidence_upload_rejects_invalid_capture_batches(client, monkeypatch, tmp_path, case, status):
    body = evidence_envelope(tmp_path)
    headers = HEADERS.copy()
    if case == "provenance":
        headers.pop("X-Capture-Provenance")
    elif case == "overlap":
        body["baseline"] = body["observations"]
    elif case == "count":
        body["observations"] *= 8
    else:
        monkeypatch.setattr(telemetry, "MAX_CAPTURE_UPLOAD_BYTES", 16)
    response = client.post("/v1/telemetry/analyze-capture?analysis_mode=evidence", json=body, headers=headers)
    assert response.status_code == status


def test_upload_timeout_removes_temp_capture_and_releases_slot(client, monkeypatch):
    async def timeout(self):
        raise TimeoutError("synthetic upload timeout")
        yield b""
    monkeypatch.setattr(telemetry.Request, "stream", timeout)
    response = client.post("/v1/telemetry/analyze-capture", content=BODY, headers=HEADERS)
    assert response.status_code == 408
    assert not telemetry._CAPTURE_UPLOAD_LOCK.locked()


def test_selected_upload_pins_the_configured_manifest_and_preserves_the_capture(client, monkeypatch, tmp_path):
    model = tmp_path / "synthetic-current.json"
    model.write_text(json.dumps({"schema": "lab-domain-fitted-validation-artifact/1"}), encoding="utf-8")
    settings = ChaosGenSettings()
    settings.anomaly.default_model_path = str(model)
    monkeypatch.setattr(telemetry, "load_settings", lambda: settings)
    def analyze(payload, **kwargs):
        assert payload.analysis_mode == "selected"
        assert payload.model_path == str(model)
        assert payload.candidate_manifest_sha256 == hashlib.sha256(model.read_bytes()).hexdigest()
        assert Path(payload.export_path).read_text() == BODY
        assert payload.generate_scenarios is False and kwargs["force"] is False
        return {"analyzed": True, "analysis_mode": "selected"}
    monkeypatch.setattr(telemetry, "telemetry_analyze", analyze)
    result = client.post("/v1/telemetry/analyze-capture?analysis_mode=selected", content=BODY, headers=HEADERS)
    assert result.status_code == 200 and result.json()["analysis_mode"] == "selected"


@pytest.mark.parametrize("kind", ["unset", "joblib", "wrong-schema", "oversized", "missing"])
def test_selected_upload_refuses_an_unconfigured_or_incompatible_model_before_analysis(client, monkeypatch, tmp_path, kind):
    model = tmp_path / ("synthetic.joblib" if kind == "joblib" else "synthetic.json")
    model.write_text('x' * (2**20 + 1) if kind == "oversized" else '{}', encoding="utf-8")
    settings = ChaosGenSettings()
    settings.anomaly.default_model_path = None if kind == "unset" else str(model.with_name("absent.json") if kind == "missing" else model)
    monkeypatch.setattr(telemetry, "load_settings", lambda: settings)
    monkeypatch.setattr(telemetry, "telemetry_analyze", lambda *a, **k: pytest.fail("Unsupported model must not run"))
    result = client.post("/v1/telemetry/analyze-capture?analysis_mode=selected", content=BODY, headers=HEADERS)
    assert result.status_code == 422 and "No analysis was run" in result.json()["detail"]


def test_selected_upload_reaches_the_existing_selected_capture_pipeline_without_llm_or_fit(client, monkeypatch, tmp_path):
    from chaosgen.gui import analysis_pipeline as pipeline
    from chaosgen.ml import lab_candidate_analysis
    model = tmp_path / "synthetic-current.json"
    model.write_text(json.dumps({"schema": "lab-domain-fitted-validation-artifact/1"}), encoding="utf-8")
    settings = ChaosGenSettings()
    settings.anomaly.default_model_path = str(model)
    monkeypatch.setattr(telemetry, "load_settings", lambda: settings)
    monkeypatch.setattr(pipeline, "load_settings", lambda _: settings)
    monkeypatch.setattr(telemetry, "resolve_prometheus_url", lambda: "")
    monkeypatch.setattr(telemetry, "resolve_loki_url", lambda: "")
    monkeypatch.setattr(telemetry, "resolve_llm_provider", lambda *a, **k: pytest.fail("Selected numeric capture needs no LLM"))
    monkeypatch.setattr(pipeline.AnomalyDetector, "fit", lambda *a, **k: pytest.fail("Current capture model must not refit"))
    audits = []
    client.app.state.orchestrator._audit_emit = lambda *a, **k: audits.append((a, k))
    def analyze(request, **kwargs):
        assert request.analysis_mode == "selected" and request.model_path == str(model)
        assert Path(request.export_path).read_text() == BODY
        return pipeline.AnalysisResult(source_label="synthetic", metric_series=1,
            total_samples=1, log_streams=0, feature_rows=1, report=None, model_effective="synthetic-current")
    monkeypatch.setattr(lab_candidate_analysis, "analyze_capture", analyze)
    response = client.post("/v1/telemetry/analyze-capture?analysis_mode=selected", content=BODY, headers=HEADERS)
    assert response.status_code == 200
    assert response.json()["analysis_mode"] == "selected"
    assert response.json()["review"]["summary"]["model_effective"] == "synthetic-current"
    assert audits[0][0] == ("model_selection",)
