"""Contract tests with synthetic source evidence only; never historical test data."""

import json
from collections import defaultdict

import numpy as np
import pandas as pd
import pytest

from chaosgen.ml import lab_domain_transform as t
from scripts.replay_lab_domain_v2 import ReplayBoundary, capacities, frozen_projection


# MODIFIED: Boundary tests exercise missingness, clock support and UID isolation.
@pytest.mark.parametrize(
    "previous,current,lower",
    [
        ((60, 10, 55), (120, 9, 115), 0),
        ((60, 10, 55), (180, 12, 175), 0),
        ((60, 10, 55), (120, 12, 55), 0),
        ((60, 10, 55), (120, 12, 54), 0),
        ((60, 10, 55), (120, 12, 121), 0),
        ((60, 10, 61), (120, 12, 115), 0),
        ((60, 10, 55), (120, 12, 115), 56),
        ((60, np.nan, 55), (120, 12, 115), 0),
    ],
)
def test_invalid_counter_or_clock_is_missing(previous, current, lower):
    assert t.actual_rate(previous, current, lower) is None


def test_actual_elapsed_and_float32_conversion():
    assert t.actual_rate((60, 10, 55), (120, 12, 105), 0) == float(np.float32(2 / 50))


def test_statistics_masks_and_population_std():
    raw = pd.DataFrame(
        {s: [1.0, 2.0, 3.0, np.nan, 5.0, 6.0] for s in t.SIGNALS},
        index=np.arange(6) * 60.0,
    )
    f = t.rolling_features(raw)
    assert f.loc[120, "cpu__std"] == np.std([1.0, 2.0, 3.0], ddof=0)
    assert f.loc[120, "cpu__roc"] == 1
    assert f.loc[180, "cpu__roc__missing"] == 1
    assert f.loc[0, "cpu__mean__missing"] == 1
    assert list(f.columns) == list(t.FEATURE_COLUMNS)
    assert np.isnan(f.loc[0, "cpu__mean"])


@pytest.mark.parametrize("index", [[0, 60, 180], [0, 60, 60], [60, 0, 120]])
def test_no_gap_or_duplicate_rolling(index):
    with pytest.raises(ValueError):
        t.rolling_features(
            pd.DataFrame({s: [1.0, 2.0, 3.0] for s in t.SIGNALS}, index=index)
        )


def test_log_absence_requires_observed_positive_stream():
    assert t.resolve_log_error(None, 1.0, True) == 0
    assert t.resolve_log_error(None, 0.0, True) is None
    assert t.resolve_log_error(None, None, True) is None
    assert t.resolve_log_error(None, 1.0, False) is None


def test_histogram_censored_or_nonmonotonic_is_missing():
    assert t.quantile95({1.0: 1.0, float("inf"): 10.0}, 10.0) is None
    assert t.quantile95({1.0: 5.0, 2.0: 4.0, float("inf"): 10.0}, 10.0) is None
    assert t.quantile95({1.0: 10.0, float("inf"): 10.0}, 10.0) == 0.95


def test_capacity_uid_and_unit_are_required():
    owner = {"p": {"deployment": "svc", "binding": {"pod_uid": "known"}}}
    labels = {
        "__name__": "kube_pod_container_resource_limits",
        "namespace": "default",
        "pod": "p",
        "uid": "wrong",
        "container": "c",
        "resource": "cpu",
        "unit": "core",
    }
    ref = {"request": {"query_id": "capacity_raw", "segment_id": "s"}}
    item = {
        "response": {"data": {"result": [{"metric": labels, "values": [[60, "1"]]}]}}
    }
    with pytest.raises(ValueError, match="UID"):
        capacities([(ref, item)], owner)
    labels.update(uid="known", unit="byte")
    with pytest.raises(ValueError, match="unit"):
        capacities([(ref, item)], owner)


def test_resource_clock_requires_matching_counter():
    labels = {
        "source_metric": "container_cpu_usage_seconds_total",
        "cpu": "total",
        "pod": "p",
    }
    response = {
        "response": {"data": {"result": [{"metric": labels, "values": [[60, "10"]]}]}}
    }
    with pytest.raises(ValueError, match="matching clock"):
        t.resource_observations(
            [({"segment": "s", "kind": "raw"}, response)],
            {"s": {"start": 0}},
            {"p": {"deployment": "svc"}},
        )


def test_duplicate_source_conflict_blocks():
    labels = {
        "source_metric": "container_cpu_usage_seconds_total",
        "cpu": "total",
        "pod": "p",
    }
    responses = [
        (
            {"segment": "s", "kind": "raw"},
            {
                "response": {
                    "data": {
                        "result": [
                            {"metric": labels, "values": [[60, "10"], [60, "11"]]}
                        ]
                    }
                }
            },
        )
    ]
    with pytest.raises(ValueError, match="duplicate"):
        t.resource_observations(
            responses, {"s": {"start": 0}}, {"p": {"deployment": "svc"}}
        )


def test_missing_runtime_member_not_partial_sum():
    base = pd.DataFrame(
        {
            "timestamp": [60.0],
            "cpu": [99.0],
            "network": [99.0],
            "memory": [99.0],
            "saturation": [99.0],
        }
    )
    expected = defaultdict(set)
    expected[("s", "svc", "cpu")] = {
        json.dumps({"pod": "p", "container": "c"}),
        json.dumps({"pod": "q", "container": "c"}),
    }
    resource = {
        ("s", "svc", "cpu", 60.0): {
            next(iter(expected[("s", "svc", "cpu")])): (1.0, 0.0)
        }
    }
    corrected, _ = t.correct_resource_frame(base, "s", "svc", resource, expected, {})
    assert np.isnan(corrected.loc[60.0, "cpu"])
    assert np.isnan(corrected.loc[60.0, "saturation"])


def test_cross_uid_or_closed_split_blocks():
    base = pd.DataFrame(
        {
            "segment_id": ["s", "s"],
            "entity_uid": ["a", "b"],
            "split": ["train", "train"],
        }
    )
    with pytest.raises(ValueError, match="UID"):
        t.segment_features(base, pd.DataFrame(), 0)
    base["entity_uid"] = "a"
    base["split"] = "test"
    with pytest.raises(ValueError, match="train/validation"):
        t.segment_features(base, pd.DataFrame(), 0)


@pytest.mark.parametrize(
    "path",
    [
        "scratch/live-clock-features-v2-20261008/test-features.parquet",
        "scratch/prospective-holdout-20261009/data.json",
        "scratch/entity-v2-baseline-attestation/observations.jsonl",
    ],
)
def test_replay_boundary_closed_inputs(tmp_path, path):
    with pytest.raises(PermissionError):
        ReplayBoundary(tmp_path).hook("open", (path, "r", 0))


def test_replay_boundary_denies_network_and_external_write(tmp_path):
    guard = ReplayBoundary(tmp_path)
    with pytest.raises(PermissionError):
        guard.hook("socket.connect", ())
    with pytest.raises(PermissionError):
        guard.hook("open", ("scratch/lab-domain-fit-A-20261008/scalers.json", "w", 0))


def test_unknown_uid_has_no_scaler_fallback():
    frame = pd.DataFrame(
        {
            "entity": ["svc"],
            "entity_uid": ["new"],
            "cluster_fingerprint": ["cluster"],
            "namespace": ["ns"],
            "segment_id": ["s"],
            "timestamp": [60.0],
            "x": [1.0],
            "mask": [0.0],
        }
    )
    group = {
        "entities": ["svc"],
        "required_input_columns": ["x"],
        "required_missing_masks": ["mask"],
        "ml_columns": ["x"],
    }
    with pytest.raises(ValueError, match="UID/projection"):
        frozen_projection(frame, group, {})
