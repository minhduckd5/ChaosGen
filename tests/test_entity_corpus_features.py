from datetime import datetime, timezone

import pytest

from chaosgen.ml.entity_corpus_features import EntityCorpusTransformer, SignalMapping, FEATURE_COLUMNS
from chaosgen.schemas.telemetry import TelemetryDataset, TimeSeries, MetricSample


def dataset(namespace="a"):
    return TelemetryDataset(collection_start=datetime.fromtimestamp(0, timezone.utc),
                            collection_end=datetime.fromtimestamp(300, timezone.utc), metrics=[
        TimeSeries(metric_name="cpu_seconds", labels={"service": "cart", "namespace": namespace},
                   samples=[MetricSample(timestamp=t, value=0) for t in (0, 60, 120, 180, 240, 300)])])


def test_missing_signal_is_not_zero_and_healthy_zero_rows_remain():
    transformer = EntityCorpusTransformer({"cpu_seconds": SignalMapping("cpu", "seconds")})
    matrix, report = transformer.transform(dataset())
    assert tuple(matrix.columns) == FEATURE_COLUMNS
    assert matrix["memory__mean"].isna().all()
    assert matrix["memory__mean__missing"].eq(1).all()
    assert matrix["cpu__mean"].dropna().eq(0).all()
    assert len(matrix) == 6
    assert not report["training_started"]


def test_identity_is_outside_features_and_namespace_is_preserved():
    transformer = EntityCorpusTransformer({"cpu_seconds": SignalMapping("cpu", "seconds")})
    a, _ = transformer.transform(dataset("a"))
    b, _ = transformer.transform(dataset("b"))
    assert set(a.index.get_level_values("entity")) != set(b.index.get_level_values("entity"))
    assert not any("cart" in column for column in a.columns)
    assert transformer.contract["dependency_horizon_seconds"] == 300
    assert transformer.contract["log_signal_contract"]["window_seconds"] == 60
    assert transformer.contract["log_signal_contract"]["log_error_rate_unit"] == "error_lines_per_second"


def test_unmapped_signals_are_reported_and_mixed_units_rejected():
    matrix, report = EntityCorpusTransformer({}).transform(dataset())
    assert matrix.empty
    assert report["excluded"][0]["reason"] == "unmapped_signal_or_unit"
    with pytest.raises(ValueError, match="units"):
        EntityCorpusTransformer({"a": SignalMapping("memory", "bytes"), "b": SignalMapping("memory", "percent")})
