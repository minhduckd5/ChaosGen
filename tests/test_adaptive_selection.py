"""Invented registry/evidence and numeric captures only; no lab or real models."""
import hashlib
import json
from pathlib import Path
from threading import Lock
from types import SimpleNamespace

import pytest

from chaosgen.config.settings import ChaosGenSettings
from chaosgen.gui import analysis_pipeline as pipeline
from chaosgen.ml import adaptive_selection as selection
from tests.test_lab_domain_candidate import artifacts, candidate


def save(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")
    return {"path": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def validation(manifest_hash, spec_hash, hits=2):
    return {"schema": "adaptive-bundle-validation/1", "profile": selection.PROFILE,
            "split": "validation", "final_data_used": False,
            "bundle_manifest_sha256": manifest_hash, "feature_contract_sha256": spec_hash,
            "episode_ids": [f"synthetic-{i}" for i in range(8)],
            "final_episode_ids": ["synthetic-final"], "cpu_episodes": 4, "memory_episodes": 4,
            "right_service_hits_5min": hits, "healthy_incidents": 3, "healthy_hours": 2,
            "coverage": 1, "coincidence_any_hits": 100, "coincidence_assigned_hits": 50,
            "coincidence_windows": 5000, "median_delay_seconds": 150,
            "healthy_cohort_sha256": "a" * 64, "coincidence_plan_sha256": "b" * 64,
            "validation_protocol_sha256": "c" * 64}


@pytest.fixture
def registry(tmp_path, monkeypatch):
    path = tmp_path / "adaptive-registry.json"
    monkeypatch.setattr(selection, "REGISTRY_PATH", path)
    entries = []
    for name, hits in (("reference", 2), ("alternative", 6)):
        manifest = save(tmp_path / f"{name}-manifest.json", {
            "schema": "lab-domain-fitted-validation-artifact/1",
            "prefit_spec": {"sha256": "d" * 64}, "synthetic_id": name})
        evidence = save(tmp_path / f"{name}-validation.json", validation(manifest["sha256"], "d" * 64, hits))
        entries.append({"bundle_id": name, "profile": selection.PROFILE, "owner_approved": True,
                        "manifest": manifest, "validation": evidence})
    value = {"schema": "adaptive-model-registry/1", "reference_bundle_id": "reference", "bundles": entries}
    save(path, value)
    return path, value


def change_validation(registry, mutate, index=1):
    path, value = registry
    entry = value["bundles"][index]
    evidence_path = path.parent / entry["validation"]["path"]
    evidence = json.loads(evidence_path.read_bytes())
    mutate(evidence)
    entry["validation"] = save(evidence_path, evidence)
    save(path, value)


def test_selection_is_fixed_by_validation_and_does_not_promote_defaults(registry):
    result = selection.select_adaptive_bundle()
    assert result["bundle_id"] == "alternative"
    assert result["reason"] == "VALIDATION_ONLY_DOMINANCE_RULE"
    assert not result["refit"] and not result["runtime_default_changed"]
    assert selection.select_adaptive_bundle() == result
    change_validation(registry, lambda e: e.update(healthy_incidents=4))
    assert selection.select_adaptive_bundle()["bundle_id"] == "reference"
    assert selection.select_adaptive_bundle()["reason"] == "KEEP_CURRENT"


@pytest.mark.parametrize("case", ["seven", "final", "overlap", "nan", "boolean", "cohort", "contract", "exposure", "empty"])
def test_insufficient_final_or_incompatible_evidence_cannot_route(registry, case):
    if case == "empty":
        path, value = registry
        value["bundles"] = []
        save(path, value)
    else:
        def mutate(e):
            if case == "seven":
                e["episode_ids"].pop(); e["memory_episodes"] = 3
            elif case == "final": e["final_data_used"] = True
            elif case == "overlap": e["final_episode_ids"] = e["episode_ids"][:1]
            elif case == "nan": e["coverage"] = float("nan")
            elif case == "boolean": e["healthy_incidents"] = True
            elif case == "cohort": e["healthy_cohort_sha256"] = "e" * 64
            elif case == "contract": e["feature_contract_sha256"] = "e" * 64
            elif case == "exposure": e["healthy_hours"] = 3
        change_validation(registry, mutate)
        if case == "seven":
            change_validation(registry, mutate, index=0)
    with pytest.raises(ValueError):
        selection.select_adaptive_bundle()


@pytest.mark.parametrize("case", ["hash", "escape", "unapproved", "manifest", "malformed"])
def test_registry_trust_boundary_rejects_tampering(registry, case):
    path, value = registry
    entry = value["bundles"][1]
    if case == "hash": entry["manifest"]["sha256"] = "0" * 64
    elif case == "escape": entry["manifest"]["path"] = "../outside.json"
    elif case == "unapproved": entry["owner_approved"] = False
    elif case == "manifest":
        entry["manifest"] = save(path.parent / entry["manifest"]["path"], {"schema": "lab-local-bundle/1"})
    else: value = {"schema": "adaptive-model-registry/1"}
    save(path, value)
    with pytest.raises(ValueError):
        selection.select_adaptive_bundle()


def forbidden(*args, **kwargs):
    pytest.fail("Adaptive Analyze must not collect, zero-fill, fit, or call Advisor")


def test_no_compatible_bundle_stops_before_legacy_features_or_fit(tmp_path, monkeypatch):
    monkeypatch.setattr(selection, "REGISTRY_PATH", tmp_path / "missing.json")
    monkeypatch.setattr(pipeline, "load_settings", forbidden)
    monkeypatch.setattr(pipeline, "build_telemetry_collector", forbidden)
    monkeypatch.setattr(pipeline.FeatureEngineer, "transform", forbidden)
    monkeypatch.setattr(pipeline.AnomalyDetector, "fit", forbidden)
    monkeypatch.setattr(pipeline, "run_advisor_pipeline", forbidden)
    request = pipeline.AnalysisRequest(source="export", prom_url="", loki_url="",
        export_path="unread-synthetic-capture.json", generate_scenarios=False, analysis_mode="adaptive")
    with pytest.raises(ValueError, match="UNSUPPORTED_PROFILE"):
        pipeline.run_analysis(request)


@pytest.mark.parametrize("kwargs", [{"source": "live"}, {"generate_scenarios": True},
                                    {"model_path": "explicit.joblib"}, {"candidate_manifest_sha256": "a" * 64}])
def test_adaptive_rejects_ambiguous_or_mutating_requests(monkeypatch, kwargs):
    monkeypatch.setattr(selection, "select_adaptive_bundle", forbidden)
    args = dict(source="export", prom_url="", loki_url="", export_path="synthetic.json",
                generate_scenarios=False, analysis_mode="adaptive")
    args.update(kwargs)
    with pytest.raises(ValueError):
        pipeline.run_analysis(pipeline.AnalysisRequest(**args))


def test_adaptive_runs_real_candidate_transform_once_without_legacy_path(tmp_path, monkeypatch, artifacts):
    from chaosgen.ingestion import lab_domain_bundle as bundle
    from chaosgen.ingestion.lab_candidate_smoke import TOTAL_SUPPORT
    from chaosgen.ml import lab_candidate_analysis as analysis
    from tests.test_lab_domain_window import fixture_registration, fixture_response

    manifest, _ = artifacts
    spec_hash = json.loads(Path(manifest["path"]).read_bytes())["prefit_spec"]["sha256"]
    evidence = save(tmp_path / "validation.json", validation(manifest["sha256"], spec_hash))
    registry_path = tmp_path / "adaptive-registry.json"
    save(registry_path, {"schema": "adaptive-model-registry/1", "reference_bundle_id": "reference",
        "bundles": [{"bundle_id": "reference", "profile": selection.PROFILE, "owner_approved": True,
            "manifest": {"path": Path(manifest["path"]).name, "sha256": manifest["sha256"]}, "validation": evidence}]})
    monkeypatch.setattr(selection, "REGISTRY_PATH", registry_path)
    reg = fixture_registration()
    capture = {"schema": "lab-candidate-numeric-capture/1", "registration": reg,
        "items": [{"request": q, "response": fixture_response(q)} for q in bundle.plan_requests(reg)],
        "analysis_start": reg["support_start"] + TOTAL_SUPPORT, "analysis_end": reg["support_end"],
        "source_label": "synthetic adaptive capture"}
    capture_path = tmp_path / "capture.json"
    save(capture_path, capture)
    fitted = candidate(artifacts)
    scaler = next(iter(fitted["scalers"].values()))
    fitted["scalers"] = {'["cluster","default","duid"]': scaler}
    calls = []
    def load(path, digest):
        calls.append((path, digest))
        return fitted
    monkeypatch.setattr(analysis, "load_candidate", load)
    monkeypatch.setattr(pipeline, "load_settings", forbidden)
    monkeypatch.setattr(pipeline.FeatureEngineer, "transform", forbidden)
    monkeypatch.setattr(pipeline.AnomalyDetector, "fit", forbidden)
    monkeypatch.setattr(pipeline, "run_advisor_pipeline", forbidden)
    request = pipeline.AnalysisRequest(source="export", prom_url="", loki_url="",
        export_path=str(capture_path), generate_scenarios=False, analysis_mode="adaptive")
    result = pipeline.run_analysis(request)
    assert len(calls) == 1 and calls[0][1] == manifest["sha256"]
    assert result.candidate_details["selection"]["bundle_id"] == "reference"
    assert result.candidate_details["source_elapsed"] is True
    assert result.feature_rows > 0 and not result.report.generated_experiments
    assert request.model_path is None


def test_api_adaptive_failure_is_422_without_llm_or_staging(monkeypatch, tmp_path):
    from fastapi import HTTPException
    from chaosgen.api.routes import telemetry

    monkeypatch.setattr(selection, "REGISTRY_PATH", tmp_path / "missing.json")
    monkeypatch.setattr(telemetry, "load_settings", lambda: ChaosGenSettings())
    monkeypatch.setattr(telemetry, "resolve_llm_provider", forbidden)
    monkeypatch.setattr(telemetry, "resolve_llm_model", forbidden)
    monkeypatch.setattr(telemetry, "resolve_prometheus_url", lambda: "")
    monkeypatch.setattr(telemetry, "resolve_loki_url", lambda: "")
    monkeypatch.setattr(pipeline.FeatureEngineer, "transform", forbidden)
    monkeypatch.setattr(pipeline.AnomalyDetector, "fit", forbidden)
    orch = SimpleNamespace(pending_experiments=[], set_audit_context=lambda **k: None,
                           run_ai_experiment=forbidden)
    with pytest.raises(HTTPException) as caught:
        telemetry.telemetry_analyze(telemetry.TelemetryAnalyzeRequest(source="export",
            export_path="unread-synthetic.json", generate_scenarios=False, analysis_mode="adaptive"),
            force=False, orch=orch, lock=Lock(), operator="synthetic", _=None)
    assert caught.value.status_code == 422
    assert "UNSUPPORTED_PROFILE" in caught.value.detail


def test_selected_remains_default_and_invalid_mode_is_rejected():
    from pydantic import ValidationError
    from chaosgen.api.routes.telemetry import TelemetryAnalyzeRequest

    assert TelemetryAnalyzeRequest().analysis_mode == "selected"
    with pytest.raises(ValidationError):
        TelemetryAnalyzeRequest(analysis_mode="unrecognized")


def test_api_returns_selection_and_does_not_resolve_or_audit_an_llm(monkeypatch):
    from chaosgen.api.routes import telemetry
    from chaosgen.schemas.scenarios import AdvisorReport
    import chaosgen.advisor.report_store as store

    monkeypatch.setattr(telemetry, "load_settings", lambda: ChaosGenSettings())
    monkeypatch.setattr(telemetry, "resolve_llm_provider", forbidden)
    monkeypatch.setattr(telemetry, "resolve_llm_model", forbidden)
    monkeypatch.setattr(telemetry, "resolve_prometheus_url", lambda: "")
    monkeypatch.setattr(telemetry, "resolve_loki_url", lambda: "")
    monkeypatch.setattr(store, "save_report", lambda *a: None)
    decision = {"bundle_id": "synthetic", "reason": "KEEP_CURRENT", "registry_sha256": "a" * 64}
    seen = []
    def analyze(request, **kwargs):
        assert request.analysis_mode == "adaptive" and request.llm_provider == ""
        return pipeline.AnalysisResult(source_label="synthetic", metric_series=0, total_samples=0,
            log_streams=0, feature_rows=0, report=AdvisorReport(anomalies_found=0),
            candidate_details={"selection": decision})
    monkeypatch.setattr(telemetry, "run_gui_analysis_pipeline", analyze)
    monkeypatch.setattr(telemetry, "build_review_payload", lambda result: {})
    orch = SimpleNamespace(pending_experiments=[], set_audit_context=lambda **k: None,
                           run_ai_experiment=forbidden, _audit_emit=lambda event, **k: seen.append(event))
    result = telemetry.telemetry_analyze(telemetry.TelemetryAnalyzeRequest(source="export",
        export_path="synthetic.json", generate_scenarios=False, analysis_mode="adaptive"),
        force=False, orch=orch, lock=Lock(), operator="synthetic", _=None)
    assert result["analysis_mode"] == "adaptive"
    assert result["candidate_details"]["selection"] == decision
    assert seen == ["model_selection"]
