"""Contract tests for telemetry quality, typed identity, and post-compile verdicts."""

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from chaosgen.ingestion.collector import TelemetryCollector
from chaosgen.ml.gatekeeper import IncidentGatekeeper
from chaosgen.schemas.entities import EntityKind, identity_from_labels
from chaosgen.schemas.incidents import IncidentVerdict
from chaosgen.schemas.scenarios import (
    AnomalyCluster,
    AnomalySeverity,
    FaultHypothesis,
    UnknownScenarioDescription,
)
from chaosgen.schemas.telemetry import (
    MetricSample,
    TelemetryDataset,
    TelemetryQueryProvenance,
    TelemetryQueryStatus,
    TelemetrySource,
    TimeSeries,
)
from chaosgen.telemetry.pack_loader import resolve_packs


def _window() -> tuple[datetime, datetime]:
    return (
        datetime.fromtimestamp(1_700_000_000, tz=timezone.utc),
        datetime.fromtimestamp(1_700_000_600, tz=timezone.utc),
    )


def test_failed_query_is_provenance_not_zero_series() -> None:
    prom = MagicMock()
    prom.query_range.return_value = []
    prom.last_query_error = "connection timeout"
    collector = TelemetryCollector(prometheus=prom, loki=None)
    collector.pack_queries = resolve_packs("boutique", namespace="default")
    collector.allow_legacy_golden = False
    collector.include_raw_logs = False

    start, end = _window()
    dataset = collector.collect_range(start, end, step="60s")

    assert dataset.metrics == []
    assert dataset.quality.passed is False
    assert dataset.quality.failed_queries == len(dataset.provenance)
    assert all(p.status == TelemetryQueryStatus.FAILED for p in dataset.provenance)
    assert "timeout" in dataset.provenance[0].error


def test_truncated_raw_log_sample_does_not_block_metric_analysis() -> None:
    collector = TelemetryCollector(prometheus=None, loki=None)
    collector._provenance = [
        TelemetryQueryProvenance(
            source=TelemetrySource.PROMETHEUS,
            query_id="request_rate",
            query_hash="metric",
            status=TelemetryQueryStatus.SUCCESS,
            sample_count=100,
            expected_samples=100,
            coverage_ratio=1.0,
        ),
        TelemetryQueryProvenance(
            source=TelemetrySource.LOKI,
            query_id="raw_logs",
            query_hash="logs",
            status=TelemetryQueryStatus.PARTIAL,
            sample_count=5000,
            truncated=True,
        ),
    ]
    dataset = TelemetryDataset(
        collection_start=datetime.now(timezone.utc),
        collection_end=datetime.now(timezone.utc),
        provenance=list(collector._provenance),
    )

    quality = collector._assess_quality(dataset)

    assert quality.passed is True
    assert quality.raw_log_sample_truncated is True
    assert quality.truncated_queries == 1
    assert "excluded from causal evidence" in quality.reason


def test_complete_query_passes_quality_and_carries_typed_entity() -> None:
    start, end = _window()
    samples = [
        MetricSample(timestamp=start.timestamp() + offset * 60, value=1.0)
        for offset in range(11)
    ]
    prom = MagicMock()
    prom.last_query_error = None
    prom.query_range.return_value = [
        TimeSeries(metric_name="raw", labels={"service_name": "cartservice"}, samples=samples)
    ]
    collector = TelemetryCollector(prometheus=prom, loki=None)
    collector.pack_queries = resolve_packs("boutique", namespace="default")
    collector.allow_legacy_golden = False
    collector.include_raw_logs = False

    dataset = collector.collect_range(start, end, step="60s")

    assert dataset.quality.passed is True
    assert dataset.metrics[0].entity_kind == EntityKind.SERVICE.value
    assert dataset.metrics[0].entity_name == "cartservice"


def test_system_identity_is_observable_but_never_targetable() -> None:
    identity = identity_from_labels({}, source="prometheus")
    assert identity.kind == EntityKind.SYSTEM
    assert identity.name == "_system"
    assert identity.targetable is False


def test_gatekeeper_emits_eligible_with_provisional_chronicity() -> None:
    cluster = AnomalyCluster(
        cluster_id=7,
        severity=AnomalySeverity.CRITICAL,
        affected_services=["cartservice"],
        dominant_features=[("error_rate", 4.0)],
        sample_count=50,
    )
    candidates, _ = IncidentGatekeeper().filter([cluster], 10.0)
    assert candidates[0].verdict == IncidentVerdict.ELIGIBLE
    assert candidates[0].metadata["provisional_chronic"] is True


def test_describe_contract_rejects_concrete_runtime_fields() -> None:
    with pytest.raises(ValidationError):
        UnknownScenarioDescription(
            title="Cart latency anomaly",
            root_cause_hypothesis="Cart upstream latency exceeds the observed service baseline",
            repro_steps=["Replay cart traffic", "Observe the latency SLI"],
            blast_radius_estimate="cartservice request path",
            suggested_fault_type="network_latency",
            confidence=0.8,
            source_incident_id=1,
            selector={"app": "cartservice"},
        )


def test_hypothesis_contract_rejects_duration_and_fault_parameters() -> None:
    with pytest.raises(ValidationError):
        FaultHypothesis(
            fault_type="network_latency",
            target_hint="cartservice",
            rationale="Latency evidence maps to a dependency delay hypothesis",
            confidence=0.8,
            source_cluster_id=1,
            suggested_duration="5m",
            suggested_parameters={"latency": "5s"},
        )
