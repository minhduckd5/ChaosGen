"""Tests for GUI analysis pipeline."""

from pathlib import Path

import pytest

from chaosgen.gui.analysis_pipeline import AnalysisRequest, run_analysis
from chaosgen.gui import analysis_pipeline as pipeline
from chaosgen.config.settings import ChaosGenSettings
from chaosgen.ml.feature_engineering import FeatureLayoutMismatchError

FIXTURE = Path(__file__).parent / "fixtures" / "export_bundle"


def test_explicit_live_fit_ignores_configured_model_without_mutating_settings(monkeypatch, tmp_path):
    settings = ChaosGenSettings()
    settings.anomaly.default_model_path = str(tmp_path / "absent-configured.joblib")
    monkeypatch.setattr(pipeline, "load_settings", lambda _: settings)
    def collector(*args, **kwargs):
        raise RuntimeError("Reached synthetic collector")
    monkeypatch.setattr(pipeline, "build_telemetry_collector", collector)
    req = AnalysisRequest(source="live", prom_url="http://fixture.invalid", loki_url="",
                          generate_scenarios=False, fit_on_this_run=True)
    with pytest.raises(RuntimeError, match="synthetic collector"):
        run_analysis(req)
    assert settings.anomaly.default_model_path.endswith("absent-configured.joblib")
    req.source = "export"
    with pytest.raises(ValueError, match="exploratory live"):
        run_analysis(req)


def test_missing_requested_model_stops_before_collection(monkeypatch, tmp_path):
    monkeypatch.setattr(pipeline, "load_settings", lambda _: ChaosGenSettings())

    def forbidden(*args, **kwargs):
        pytest.fail("Missing requested model must stop before collection or fit")

    monkeypatch.setattr(pipeline, "build_telemetry_collector", forbidden)
    monkeypatch.setattr(pipeline.AnomalyDetector, "fit", forbidden)
    request = AnalysisRequest(source="live", prom_url="http://fixture.invalid",
                              loki_url="", generate_scenarios=False,
                              model_path=str(tmp_path / "absent.joblib"))
    with pytest.raises(FileNotFoundError, match="Requested model"):
        run_analysis(request)


def test_incompatible_requested_model_never_refits(monkeypatch, tmp_path):
    monkeypatch.setattr(pipeline, "load_settings", lambda _: ChaosGenSettings())
    model = tmp_path / "synthetic-model.joblib"
    model.write_bytes(b"synthetic placeholder; loader is replaced")

    def incompatible(*args, **kwargs):
        raise FeatureLayoutMismatchError("Synthetic incompatible layout")

    def forbidden(*args, **kwargs):
        pytest.fail("Requested model failure must not refit or call Advisor")

    monkeypatch.setattr(pipeline.AnomalyDetector, "load_model", incompatible)
    monkeypatch.setattr(pipeline.AnomalyDetector, "fit", forbidden)
    monkeypatch.setattr(pipeline, "run_advisor_pipeline", forbidden)
    request = AnalysisRequest(source="export", prom_url="", loki_url="",
                              export_path=str(FIXTURE), generate_scenarios=False,
                              model_path=str(model))
    with pytest.raises(FeatureLayoutMismatchError, match="incompatible"):
        run_analysis(request)


class TestGuiAnalysisPipeline:
    def test_export_analysis_without_llm(self):
        req = AnalysisRequest(
            source="export",
            prom_url="http://127.0.0.1:9090",
            loki_url="http://127.0.0.1:3100",
            export_path=str(FIXTURE),
            generate_scenarios=False,
        )
        result = run_analysis(req)
        assert result.metric_series >= 1
        assert result.source_label.startswith("export:")

    def test_export_analysis_generates_timeline_plot(self):
        req = AnalysisRequest(
            source="export",
            prom_url="http://127.0.0.1:9090",
            loki_url="http://127.0.0.1:3100",
            export_path=str(FIXTURE),
            generate_scenarios=False,
        )
        result = run_analysis(req)
        assert result.plot_path is not None
        assert Path(result.plot_path).exists()
        
        # Verify timeline dataframe is returned
        assert result.timeline_df is not None
        assert not result.timeline_df.empty
        assert "score" in result.timeline_df.columns
        assert "anomaly_cluster" in result.timeline_df.columns

        # Clean up generated plot if exists
        if Path(result.plot_path).exists():
            Path(result.plot_path).unlink()
