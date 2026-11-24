"""Unit tests for web Step 3 review payload serialization."""

from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd

from chaosgen.api.telemetry_review import build_review_payload
from chaosgen.gui.analysis_pipeline import AnalysisResult
from chaosgen.schemas.scenarios import (
    AdvisorReport,
    AnomalyCluster,
    AnomalySeverity,
    AnomalySummary,
)


def test_build_review_payload_includes_timeline_and_anomalies():
    idx = pd.date_range("2024-01-01", periods=4, freq="15min", tz="UTC")
    timeline = pd.DataFrame(
        {"score": [0.1, 0.8, 0.2, 0.9], "anomaly_cluster": [-1, 0, -1, 0]},
        index=idx,
    )
    report = AdvisorReport(
        anomalies_found=1,
        clusters=[
            AnomalyCluster(
                cluster_id=0,
                severity=AnomalySeverity.HIGH,
                affected_services=["frontend"],
                dominant_features=[("http_errors", 3.2)],
                sample_count=2,
            )
        ],
        summaries=[
            AnomalySummary(
                service_name="frontend",
                top_features=[("http_errors", 3.2)],
                severity=0.8,
                time_window="2024-01-01 00:15-00:45 UTC",
                source_cluster_id=0,
            )
        ],
    )
    result = AnalysisResult(
        source_label="live (1.0h)",
        model_requested="models/unified.joblib",
        model_effective="dynamic_fit",
        model_fallback_reason="feature layout mismatch",
        ingest_mode="custom",
        metric_series=10,
        total_samples=100,
        log_streams=2,
        feature_rows=4,
        lookback_hours=1.0,
        clustering_label="auto-k=2",
        window_start=datetime(2024, 1, 1, tzinfo=timezone.utc),
        window_end=datetime(2024, 1, 1, 1, tzinfo=timezone.utc),
        clusters=report.clusters,
        summaries=report.summaries,
        report=report,
        timeline_df=timeline,
    )

    payload = build_review_payload(result)

    assert payload["summary"]["model_requested"] == "models/unified.joblib"
    assert payload["summary"]["model_effective"] == "dynamic_fit"
    assert payload["summary"]["model_fallback_reason"] == "feature layout mismatch"
    assert payload["summary"]["ingest_mode"] == "custom"
    assert payload["summary"]["metric_series"] == 10
    assert "Gatekeeper:" in payload["summary"]["gatekeeper_line"]
    assert len(payload["timeline"]) == 4
    assert payload["timeline"][1]["anomalous"] is True
    assert payload["anomalies"][0]["service_name"] == "frontend"
    assert payload["anomalies"][0]["top_features"][0]["name"] == "http_errors"
    assert payload["clusters"][0]["cluster_id"] == 0
    assert payload["summary"]["telemetry_quality"]["policy_id"] == "unassessed"
