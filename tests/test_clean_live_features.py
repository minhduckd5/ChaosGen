import math

import numpy as np
import pandas as pd
import pytest

from chaosgen.ml.entity_corpus_features import FEATURE_COLUMNS, SIGNALS
from scripts.build_clean_live_features import (
    pooled_segment,
    rolling_features,
    strict_sum,
)


def test_six_bins_and_schema_preserve_masks_without_filling():
    raw = pd.DataFrame(np.nan, index=np.arange(8)*60.0, columns=SIGNALS)
    raw["cpu"] = range(8)
    feature = rolling_features(raw)
    assert list(feature) == list(FEATURE_COLUMNS)
    assert len(feature.columns) == 88
    assert feature.loc[360, "cpu__mean"] == 3.5
    assert feature.loc[360, "cpu__roc"] == 1
    assert feature["latency__mean"].isna().all()
    assert feature["latency__mean__missing"].eq(1).all()
    assert feature.loc[0, "cpu__mean__missing"] == 1


@pytest.mark.parametrize("stamps", ([0, 60, 180], [0, 60, 60], [60, 0]))
def test_rolling_rejects_gaps_duplicates_or_backwards_history(stamps):
    with pytest.raises(ValueError):
        rolling_features(pd.DataFrame(1.0, index=stamps, columns=SIGNALS))


def test_new_segment_cannot_inherit_previous_segment_history():
    first = pd.DataFrame(100.0, index=np.arange(6)*60.0, columns=SIGNALS)
    second = pd.DataFrame(1.0, index=1000+np.arange(6)*60.0, columns=SIGNALS)
    rolling_features(first)
    feature = rolling_features(second)
    assert math.isnan(feature.iloc[0]["cpu__mean"])
    assert feature.iloc[-1]["cpu__mean"] == 1


def test_missing_runtime_member_is_not_partial_sum():
    assert strict_sum([1, 2]) == 3
    assert math.isnan(strict_sum([1, math.nan]))
    assert math.isnan(strict_sum([]))


def test_log_clock_join_is_completed_bin_and_never_future_or_unknown_prefix():
    frame = pd.DataFrame([
        {"entity": "productcatalogservice", "metric": signal, "timestamp": time,
         "runtime_identity": "productcatalogservice", "value": value}
        for signal in ("log_volume", "log_error_rate")
        for time, value in ((0.0, 1.0), (60.0, 2.0), (120.0, 99.0))])
    segment = {"id": "s", "start": 36.324, "duration_seconds": 120, "end": 156.324}
    raw = pooled_segment(frame, segment, ["productcatalogservice"], {}, {}, {}, {})["productcatalogservice"]
    assert len(raw) == 2
    assert math.isnan(raw.iloc[0]["log_volume"])
    # Bin ending60 starts0, which is outside CLEAN start36.324; cannot salvage prefix.
    assert math.isnan(raw.iloc[1]["log_volume"])


def test_cpu_named_container_policy_rejects_pod_totals():
    import json
    frame = pd.DataFrame([{"entity": "frontend", "metric": "container_cpu_usage_seconds_total",
                           "timestamp": 60.0, "runtime_identity": json.dumps({"pod": "p", "container": "POD"}),
                           "value": 1.0}])
    with pytest.raises(ValueError, match="Unnamed container"):
        pooled_segment(frame, {"id": "s", "start": 60, "end": 120, "duration_seconds": 60},
                       ["frontend"], {}, {}, {}, {})


@pytest.mark.parametrize("missing_memory_limit", (False, True))
def test_saturation_needs_both_denominators_and_preserves_unit_ratio(missing_memory_limit):
    import json
    runtime = json.dumps({"pod": "p", "container": "main"})
    frame = pd.DataFrame([
        {"entity": "frontend", "metric": metric, "timestamp": 60.0,
         "runtime_identity": runtime, "value": value}
        for metric, value in (("container_cpu_usage_seconds_total", .5),
                              ("container_memory_working_set_bytes", 100))])
    limits = {("p", "main", "cpu"): 2.0}
    if not missing_memory_limit:
        limits[("p", "main", "memory")] = 200.0
    raw = pooled_segment(frame, {"id": "s", "start": 60, "end": 120, "duration_seconds": 60},
                         ["frontend"], {("s", 60000, "frontend"): limits}, {},
                         {"p": {"deployment": "frontend"}}, {})["frontend"]
    if missing_memory_limit:
        assert math.isnan(raw.iloc[0]["saturation"])
    else:
        assert raw.iloc[0]["saturation"] == .5
    assert math.isnan(raw.iloc[0]["availability"])
