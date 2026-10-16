"""API smoke windows must reach the real pipeline without rounding to hours."""
import threading

import pytest
from pydantic import ValidationError

from chaosgen.api.routes import telemetry as route
from chaosgen.config.settings import ChaosGenSettings
from chaosgen.gui.analysis_pipeline import AnalysisResult


def test_short_window_is_forwarded_to_analysis(monkeypatch, tmp_path):
    settings = ChaosGenSettings()
    settings.llm_provider = "ollama"
    monkeypatch.setattr(route, "load_settings", lambda: settings)
    monkeypatch.setattr(route, "resolve_prometheus_url", lambda: "http://fixture.invalid:9090")
    monkeypatch.setattr(route, "resolve_loki_url", lambda: "http://fixture.invalid:3100")
    seen = []

    def pipeline(request, **kwargs):
        seen.append(request)
        return AnalysisResult(source_label="synthetic", metric_series=0, total_samples=0,
                              log_streams=0, feature_rows=0)

    class NoFault:
        pending_experiments = []

        def set_audit_context(self, **kwargs):
            pass

        def _audit_emit(self, *args, **kwargs):
            pass

    monkeypatch.setattr(route, "run_gui_analysis_pipeline", pipeline)
    from chaosgen.advisor import report_store
    monkeypatch.setattr(report_store, "LAST_REPORT_FILE", tmp_path / "report.json")
    result = route.telemetry_analyze(
        route.TelemetryAnalyzeRequest(lookback_hours=1 / 6, generate_scenarios=False),
        force=False, orch=NoFault(), lock=threading.Lock(), operator="fixture", _=None)
    assert result["analyzed"] is True
    assert seen[0].lookback_hours == pytest.approx(1 / 6)
    assert seen[0].generate_scenarios is False


@pytest.mark.parametrize("hours", [0, -1, 1 / 120, 169, float("nan"), float("inf")])
def test_invalid_or_nonfinite_windows_are_rejected(hours):
    with pytest.raises(ValidationError):
        route.TelemetryAnalyzeRequest(lookback_hours=hours)


def test_existing_default_and_one_hour_remain_valid():
    assert route.TelemetryAnalyzeRequest().lookback_hours == 24
    assert route.TelemetryAnalyzeRequest(lookback_hours=1).lookback_hours == 1
