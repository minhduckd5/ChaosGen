"""Step-one regressions with fabricated telemetry and estimators only."""

from datetime import datetime, timezone
import json

import numpy as np
import pandas as pd
import pytest

from chaosgen.ml.feature_contract import (
    FEATURE_COLUMNS, SIGNALS, VALUE_COLUMNS, FeatureContract, FeatureQualityError,
    adapt_entity_index, project_required_features, rolling_feature_frame,
)
from chaosgen.ml.entity_corpus_features import EntityCorpusTransformer, SignalMapping
from chaosgen.ml.feature_engineering import FeatureEngineer, FeatureLayoutMismatchError, detect_feature_layout
from chaosgen.ml.anomaly_detector import AnomalyDetector
from chaosgen.schemas.telemetry import MetricSample, TelemetryDataset, TimeSeries
from tests.test_lab_domain_candidate import artifacts


def dataset(values, *, namespace="a", source="source-a", ticks=None):
    ticks = list(range(0, 60 * len(values), 60)) if ticks is None else ticks
    return TelemetryDataset(
        collection_start=datetime.fromtimestamp(0, timezone.utc),
        collection_end=datetime.fromtimestamp(max(ticks), timezone.utc), source_cluster=source,
        metrics=[TimeSeries(metric_name="pack__cpu_usage", labels={"service": "same", "namespace": namespace},
                            samples=[MetricSample(timestamp=t, value=v) for t, v in zip(ticks, values)])])


@pytest.mark.parametrize("layout", ["wide", "entity_keyed"])
def test_isolated_extreme_value_reaches_generic_features(layout):
    data = dataset([1.0] * 119 + [1e9])
    frame = FeatureEngineer(layout=layout, zscore_threshold=0.5).transform(data)
    assert len(frame) == 120
    assert frame.iloc[-1].max() >= 1e8


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf")])
def test_malformed_generic_sample_is_explicit_quality_error(value):
    with pytest.raises(FeatureQualityError, match="nonfinite"):
        FeatureEngineer().transform(dataset([0, 0, value]))


def test_valid_generic_zeros_remain_observations():
    assert len(FeatureEngineer().transform(dataset([0] * 8))) == 8


def transformer(**kwargs):
    return EntityCorpusTransformer({"pack__cpu_usage": SignalMapping("cpu", "cores", **kwargs)})


def test_canonical_window_masks_index_roundtrip_and_projection():
    frame, report = transformer().transform(dataset([0] * 8))
    assert len(frame.columns) == 88
    assert report["contract"]["feature_contract"]["window_samples"] == 6
    assert report["contract"]["feature_contract"]["reset_on_missing"] is True
    adapted = adapt_entity_index(frame, target="service")
    assert detect_feature_layout(adapted) == "entity_keyed"
    pd.testing.assert_frame_equal(adapt_entity_index(adapted, target="entity"), frame, check_exact=True)
    values, quality = project_required_features(frame, ("cpu__mean",))
    assert len(values) == 6 and values.eq(0).all().all()
    assert quality.status.tolist()[:2] == ["UNKNOWN", "UNKNOWN"]
    assert "cpu__mean__missing" not in values
    absent, quality = project_required_features(frame, ("memory__mean",))
    assert absent.empty and quality.status.eq("UNKNOWN").all()


def test_identity_is_scoped_by_source_and_namespace():
    matrices = [transformer().transform(dataset([0] * 8, namespace=ns, source=source))[0]
                for ns, source in [("a", "s1"), ("b", "s1"), ("a", "s2")]]
    assert len({matrix.index.get_level_values("entity")[0] for matrix in matrices}) == 3


def test_counter_reset_and_gap_do_not_produce_healthy_zeros():
    frame, _ = transformer(temporality="counter").transform(
        dataset([0, 60, 120, 180, 240, 0, 60, 120, 180, 240]))
    assert frame["cpu__mean"].iloc[3] == 1
    assert frame["cpu__mean__missing"].iloc[5:8].eq(1).all()
    assert frame["cpu__mean"].iloc[8] == 1
    gapped, _ = transformer().transform(dataset([1] * 7, ticks=[0, 60, 120, 240, 300, 360, 420]))
    assert gapped["cpu__mean__missing"].iloc[3:6].eq(1).all()
    assert gapped["cpu__mean"].iloc[6] == 1


def test_five_and_six_bin_contracts_are_distinct():
    assert FeatureContract(window_samples=5).as_dict() != FeatureContract().as_dict()


def test_equal_columns_with_different_windows_cannot_score(tmp_path):
    mapping = {"pack__cpu_usage": SignalMapping("cpu", "cores")}
    five, _ = EntityCorpusTransformer(mapping, window_samples=5).transform(dataset(list(range(12))))
    six, _ = EntityCorpusTransformer(mapping, window_samples=6).transform(dataset(list(range(12))))
    train, _ = project_required_features(adapt_entity_index(five, target="service"), ("cpu__mean",))
    live, _ = project_required_features(adapt_entity_index(six, target="service"), ("cpu__mean",))
    path = tmp_path / "synthetic-contract.joblib"
    AnomalyDetector().fit(train).save_model(str(path))
    detector = AnomalyDetector().load_model(str(path))
    with pytest.raises(FeatureLayoutMismatchError, match="contract mismatch"):
        detector.detect(live)


def frozen_reference(raw):
    """Independent pre-refactor six-bin implementation, including missingness."""
    columns = {}
    for signal in SIGNALS:
        values = raw[signal].astype(float)
        roll = values.rolling(6, min_periods=3)
        columns.update({f"{signal}__mean": roll.mean(), f"{signal}__std": roll.std(ddof=0),
                        f"{signal}__roc": values.diff().where(roll.count() >= 3),
                        f"{signal}__p95": roll.quantile(0.95)})
    frame = pd.DataFrame(columns).reindex(columns=VALUE_COLUMNS)
    masks = frame.isna().astype(float)
    masks.columns = [f"{column}__missing" for column in masks]
    return pd.concat([frame, masks], axis=1).reindex(columns=FEATURE_COLUMNS)


def test_frozen_statistics_bit_exact_replay():
    from chaosgen.ml.lab_domain_transform import rolling_features
    raw = pd.DataFrame(np.random.default_rng(42).normal(size=(30, 11)), columns=SIGNALS,
                       index=np.arange(30) * 60.0)
    raw.loc[180, "memory"] = np.nan
    raw.loc[240, "cpu"] = 0
    raw.loc[300, "network"] = 1e12
    pd.testing.assert_frame_equal(rolling_features(raw), frozen_reference(raw), check_exact=True)


def test_source_elapsed_feature_and_score_replay_is_exact(monkeypatch, artifacts):
    from chaosgen.ingestion import lab_domain_bundle as bundle
    from chaosgen.ml import lab_domain_transform
    from chaosgen.ml.lab_domain_window import build_features
    from chaosgen.ml.lab_domain_candidate import score_frame
    from tests.test_lab_domain_window import fixture_registration, fixture_response
    from tests.test_lab_domain_candidate import candidate
    registration = fixture_registration()
    items = [{"request": query, "response": fixture_response(query)}
             for query in bundle.plan_requests(registration)]
    actual, _ = build_features(registration, items)
    with monkeypatch.context() as patch:
        patch.setattr(lab_domain_transform, "rolling_features", frozen_reference)
        expected, _ = build_features(registration, items)
    pd.testing.assert_frame_equal(actual, expected, check_exact=True)
    selected = candidate(artifacts)
    row = actual[actual.entity == "frontend"].iloc[0]
    scaler = next(iter(selected["scalers"].values()))
    key = json.dumps([row.cluster_fingerprint, row.namespace, row.entity_uid], separators=(",", ":"))
    selected["scalers"] = {key: scaler}
    pd.testing.assert_frame_equal(score_frame(actual, selected), score_frame(expected, selected), check_exact=True)


@pytest.mark.parametrize("method", ["detect", "get_timeline_data"])
def test_inference_cannot_fit_any_estimator(method, monkeypatch):
    train = pd.DataFrame({"a": np.arange(40, dtype=float), "b": np.arange(40, dtype=float)})
    detector = AnomalyDetector(clustering_mode="fixed", n_clusters=2).fit(train)
    def forbidden(*args, **kwargs):
        pytest.fail("Inference tried fitting")
    for estimator in (detector.scaler, detector.iso_forest):
        monkeypatch.setattr(estimator, "fit", forbidden)
    if detector.kmeans is not None:
        monkeypatch.setattr(detector.kmeans, "fit", forbidden)
    monkeypatch.setattr("sklearn.cluster.KMeans.fit", forbidden)
    assert getattr(detector, method)(train) is not None
    with pytest.raises(FeatureLayoutMismatchError, match="missing"):
        getattr(detector, method)(train[["a"]])
    detector._feature_names = []
    with pytest.raises(FeatureLayoutMismatchError, match="count"):
        getattr(detector, method)(train[["a"]])
    with pytest.raises(RuntimeError, match="never fits"):
        getattr(AnomalyDetector(), method)(train)


def test_masks_cannot_be_used_as_estimator_predictors():
    with pytest.raises(FeatureQualityError, match="masks"):
        AnomalyDetector().fit(pd.DataFrame({"cpu__mean": [0], "cpu__mean__missing": [0]}))
