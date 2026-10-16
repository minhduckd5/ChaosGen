"""Main Analyze integration with synthetic numeric source responses."""

import json

import pytest

from chaosgen.gui import analysis_pipeline as pipeline
from chaosgen.config.settings import ChaosGenSettings
from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ingestion.lab_candidate_smoke import sequence_windows, plan_queries, TOTAL_SUPPORT
from chaosgen.ingestion.lab_candidate_live import capture_window, source_proof
from chaosgen.ingestion.lab_candidate_live import NumericTransport
from chaosgen.ml import lab_candidate_analysis as analysis
from tests.test_lab_domain_candidate import artifacts, candidate
from tests.test_lab_domain_window import fixture_registration, fixture_response


def test_main_analyze_uses_candidate_transform_and_no_fit(tmp_path, monkeypatch, artifacts):
    reg = fixture_registration()
    planned = b.plan_requests(reg)
    capture = {"schema": "lab-candidate-numeric-capture/1", "registration": reg,
               "items": [{"request": q, "response": fixture_response(q)} for q in planned],
               "analysis_start": reg["support_start"] + TOTAL_SUPPORT,
               "analysis_end": reg["support_end"], "source_label": "synthetic numeric capture"}
    path = tmp_path / "capture.json"
    path.write_text(json.dumps(capture))
    monkeypatch.setattr(pipeline, "load_settings", lambda _: ChaosGenSettings())
    monkeypatch.setattr(analysis, "load_candidate", lambda *args: candidate(artifacts))

    def forbidden(*args, **kwargs):
        pytest.fail("Frozen path must not fit, collect again, or call provider")

    monkeypatch.setattr(pipeline.AnomalyDetector, "fit", forbidden)
    monkeypatch.setattr(pipeline, "build_telemetry_collector", forbidden)
    monkeypatch.setattr(pipeline, "run_advisor_pipeline", forbidden)
    ref, _ = artifacts
    selected = candidate(artifacts)
    scaler = next(iter(selected["scalers"].values()))
    # Bind the fabricated candidate to the fabricated source UID, never a real UID.
    selected["scalers"] = {'["cluster","default","duid"]': scaler}
    monkeypatch.setattr(analysis, "load_candidate", lambda *args: selected)
    result = pipeline.run_analysis(pipeline.AnalysisRequest(
        source="export", prom_url="", loki_url="", export_path=str(path),
        model_path=ref["path"], candidate_manifest_sha256=ref["sha256"],
        generate_scenarios=False))
    assert result.model_effective == ref["path"]
    assert result.model_fallback_reason is None
    assert result.candidate_details["source_elapsed"] is True
    assert result.feature_rows > 0
    assert result.candidate_details["unknown_entities"] == []
    assert result.report.generated_experiments == []


def test_window_support_and_single_session_exception():
    now = 1792137990.0
    first, second = sequence_windows(now)
    assert first.start - first.earliest_support == 660
    assert not first.holdout_overlap
    assert second.holdout_overlap
    assert second.end - second.start == 168 * 3600
    queries = [{"role": "fixture", "lookback_seconds": 300}]
    with pytest.raises(PermissionError):
        plan_queries(second, queries)
    assert plan_queries(second, queries, holdout_exception_session=2)
    requests = plan_queries(first, queries)
    assert min(q["support_start"] for q in requests) == first.earliest_support
    assert max((q["end"] - q["start"]) / 60 + 1 for q in requests) <= 360
    assert all(q["step"] == 60 for q in requests)


def test_source_error_stops_capture_without_retry():
    first, _ = sequence_windows(1792137990.0)
    calls = []

    def failed(request):
        calls.append(request)
        raise TimeoutError("synthetic source timeout")

    with pytest.raises(TimeoutError):
        capture_window(first, {}, [{"role": "fixture", "lookback_seconds": 300}], failed)
    assert len(calls) == 1


def test_changed_live_uid_is_not_replaced_with_training_uid():
    entries = {'["cluster","default","old-uid"]': {"entity": "frontend"}}
    metadata = {"deployments": [{"name": "frontend", "uid": "new-uid"}]}
    with pytest.raises(ValueError, match="UID missing or changed"):
        source_proof(metadata, entries, {}, {})


def test_unexpected_label_diagnostic_records_names_without_values():
    transport = NumericTransport({"prometheus": "http://fixture.invalid"})
    body = {"status": "success", "data": {"resultType": "matrix", "result": [
        {"metric": {"unexpected_label": "synthetic-sensitive-marker"}, "values": [[1000, "1"]]}]}}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, size):
            return json.dumps(body).encode()

    class Opener:
        calls = 0

        def open(self, *args, **kwargs):
            self.calls += 1
            return Response()

    transport.opener = Opener()
    request = {"service": "prometheus", "role": "resource_raw", "query": "fixture",
               "start": 1000, "end": 1000, "step": 60, "allowed_labels": []}
    with pytest.raises(ValueError, match="unexpected_label") as error:
        transport(request)
    assert "synthetic-sensitive-marker" not in str(error.value)
    assert "synthetic-sensitive-marker" not in json.dumps(transport.attempts)
    assert transport.attempts[0]["unexpected_label_names"] == ["unexpected_label"]
    assert transport.opener.calls == 1
