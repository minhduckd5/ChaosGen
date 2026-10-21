"""Inference entry points stop instead of replacing a selected model."""

from threading import Lock
from types import SimpleNamespace

from click.testing import CliRunner
from fastapi import HTTPException
import pandas as pd
import pytest

from chaosgen import cli
from chaosgen.config.settings import ChaosGenSettings
from chaosgen.ingestion.analysis import analyze_dataset
from chaosgen.ml.anomaly_detector import AnomalyDetector
from chaosgen.ml.feature_engineering import FeatureLayoutMismatchError
from tests.test_adaptive_feature_contract import dataset


def forbidden(*args, **kwargs):
    pytest.fail("Selected-model failure must not fit or invoke Advisor")


def test_shared_helper_requires_existing_selected_model(tmp_path, monkeypatch):
    monkeypatch.setattr(AnomalyDetector, "fit", forbidden)
    with pytest.raises(ValueError, match="never fits"):
        analyze_dataset(dataset([0] * 8), settings=ChaosGenSettings())
    with pytest.raises(FileNotFoundError, match="Requested model"):
        analyze_dataset(dataset([0] * 8), model_path=str(tmp_path / "missing.joblib"))


def test_cli_plot_rejects_layout_without_refitting(tmp_path, monkeypatch):
    import chaosgen.config.settings as settings_module
    from chaosgen.ingestion.export_loader import ExportLoader
    from chaosgen.ml.feature_engineering import FeatureEngineer
    monkeypatch.setattr(settings_module, "load_settings", lambda _: ChaosGenSettings())
    monkeypatch.setattr(ExportLoader, "resolve_bundle", lambda _: SimpleNamespace(load=lambda: dataset([0] * 8)))
    monkeypatch.setattr(FeatureEngineer, "transform", lambda *args: pd.DataFrame({"a": [0., 1., 2.]}))
    def incompatible(*args, **kwargs):
        raise FeatureLayoutMismatchError("incompatible synthetic model")
    monkeypatch.setattr(AnomalyDetector, "load_model", incompatible)
    monkeypatch.setattr(AnomalyDetector, "fit", forbidden)
    model = tmp_path / "model.joblib"
    model.write_bytes(b"synthetic loader is replaced")
    result = CliRunner().invoke(cli.main, ["plot-anomalies", "--export", str(tmp_path),
                                "--model-path", str(model),
                                "--output-plot", str(tmp_path / "plot.png")])
    assert result.exit_code != 0
    assert "incompatible synthetic model" in result.output
    assert not (tmp_path / "plot.png").exists()


@pytest.mark.parametrize("error", [FileNotFoundError("requested model missing"),
                                   FeatureLayoutMismatchError("incompatible model")])
def test_api_model_failure_never_stages_or_fits(monkeypatch, error):
    from chaosgen.api.routes import telemetry
    monkeypatch.setattr(telemetry, "load_settings", lambda: ChaosGenSettings())
    monkeypatch.setattr(telemetry, "resolve_llm_provider", lambda *a, **k: ("fixture", "fixture"))
    monkeypatch.setattr(telemetry, "resolve_llm_model", lambda *a, **k: "fixture")
    monkeypatch.setattr(telemetry, "resolve_prometheus_url", lambda: "")
    monkeypatch.setattr(telemetry, "resolve_loki_url", lambda: "")
    def failure(*args, **kwargs):
        raise error
    monkeypatch.setattr(telemetry, "run_gui_analysis_pipeline", failure)
    monkeypatch.setattr(AnomalyDetector, "fit", forbidden)
    orch = SimpleNamespace(pending_experiments=[], set_audit_context=lambda **k: None,
                           run_ai_experiment=forbidden)
    with pytest.raises(HTTPException) as caught:
        telemetry.telemetry_analyze(telemetry.TelemetryAnalyzeRequest(model_path="selected.joblib"),
                                    force=False, orch=orch, lock=Lock(), operator="synthetic", _=None)
    assert caught.value.status_code == 422


def test_verdict_alignment_cannot_train_on_evaluation(monkeypatch):
    from chaosgen.evaluation.verdict_alignment import score_features_window
    monkeypatch.setattr(AnomalyDetector, "fit", forbidden)
    frame = pd.DataFrame({"a": [0., 1., 2.]})
    with pytest.raises(RuntimeError, match="never fits"):
        score_features_window(AnomalyDetector(), frame)
    with pytest.raises(ValueError, match="not permitted"):
        score_features_window(AnomalyDetector(), frame, refit_if_unfitted=True)
