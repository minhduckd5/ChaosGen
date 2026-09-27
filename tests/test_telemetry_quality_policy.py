"""Quality floors, per-entity continuity, and audit-preserving collection."""

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from chaosgen.ingestion.collector import TelemetryCollector
from chaosgen.schemas.telemetry import MetricSample, TimeSeries
from chaosgen.telemetry.quality import resolve_quality_policy, series_continuity


def series(times):
    return TimeSeries(metric_name="latency", samples=[MetricSample(timestamp=t, value=1) for t in times])


def test_dense_neighbour_and_duplicates_do_not_hide_missing_entity_samples():
    stats = series_continuity([series(range(0, 601, 60)), series([0] * 11)], 0, 600, 60)
    assert stats["coverage_ratio"] == pytest.approx(1 / 11)
    assert stats["max_gap_seconds"] == 600
    assert stats["freshness_seconds"] == 600


@pytest.mark.parametrize("override", [{"min_coverage": 0.1}, {"max_gap_cadences": 99}, {"cadence_seconds": float("nan")}, {"unknown": 1}])
def test_operator_cannot_relax_global_floors(override):
    with pytest.raises(ValidationError):
        resolve_quality_policy("host", override)


def test_runtime_presets_and_policy_drift():
    k8s = resolve_quality_policy("kubernetes")
    host = resolve_quality_policy("host")
    assert host.cadence_seconds > k8s.cadence_seconds
    assert resolve_quality_policy("kubernetes", {"version": "2"}).fingerprint != k8s.fingerprint


def test_exception_query_has_provenance_and_cannot_be_causal():
    client = MagicMock()
    client.query_range.side_effect = TimeoutError("credential-containing error must not persist")
    collector = TelemetryCollector(client)
    collector.allow_legacy_golden = False
    collector.include_raw_logs = False
    dataset = collector.collect_range(datetime.fromtimestamp(0, timezone.utc), datetime.fromtimestamp(600, timezone.utc), custom_queries={"latency": "some_query"})
    assert len(dataset.provenance) == 1
    assert dataset.provenance[0].error == "TimeoutError"
    assert not dataset.quality.causal_passed
    assert dataset.quality.envelope_id


def test_complete_bound_collection_has_reproducible_quality_envelope():
    client = MagicMock()
    client.last_query_error = None
    client.query_range.return_value = [series(range(0, 601, 60))]
    collector = TelemetryCollector(client)
    collector.allow_legacy_golden = False
    collector.include_raw_logs = False
    collector.connect_profile_id = "lab"
    collector.source_fingerprint = "source"
    start, end = datetime.fromtimestamp(0, timezone.utc), datetime.fromtimestamp(600, timezone.utc)
    first = collector.collect_range(start, end, custom_queries={"latency": "latency"})
    second = collector.collect_range(start, end, custom_queries={"latency": "latency"})
    # Endpoint/profile names alone cannot attest an actual source-to-cluster binding.
    assert not first.quality.causal_passed
    assert first.quality.causal_reasons == ["unbound telemetry source"]
    assert first.quality.envelope_id == second.quality.envelope_id
