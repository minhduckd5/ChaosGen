"""Raw HTTP support never repairs source gaps, resets or unsupported histograms."""
import math

import pytest

from scripts.assess_clean_http_raw import delta, identity, quantile95
from scripts.audit_traintickettrace_checkpoint import resource_rate, unique_insert
from scripts.pull_clean_http_raw import checked_json


# MODIFIED: Test missing/reset clocks, histogram consistency and deterministic owner joins.
def test_raw_counter_reset_is_missing():
    assert delta((10, 20), (5, 80), 0, 100)[1] == "counter_reset"


def test_no_prefix_reuse_and_no_repeated_source_sample():
    assert delta((10, -1), (11, 60), 0, 120)[0] is None
    assert delta((10, 60), (11, 60), 0, 120)[0] is None


def test_jittered_source_interval_is_reported_not_fabricated():
    value, reason, elapsed = delta((10, 20.001), (13, 80.002), 0, 120)
    assert value == 3 and reason == "accepted"
    assert elapsed == pytest.approx(60.001)


def test_valid_histogram_and_invalid_count_or_monotonicity():
    assert quantile95({.5: 80, 1.: 100, math.inf: 100}, 100) == pytest.approx(.875)
    assert quantile95({.5: 80, 1.: 70, math.inf: 100}, 100) is None
    assert quantile95({1.: 99, math.inf: 101}, 100) is None
    assert quantile95({1.: 90, math.inf: 100}, 100) is None


def test_labels_preserve_status_identity():
    a = {"__name__": "metric", "le": "1", "http_response_status_code": "200"}
    b = {"http_response_status_code": "500"}
    assert identity(a, bucket=True) != identity(b)


def test_pinned_input_rejects_hash_mismatch(tmp_path):
    path = tmp_path / "policy.json"
    path.write_text("{}")
    with pytest.raises(ValueError, match="hash"):
        checked_json(path, "0" * 64)


def test_public_resource_units_use_elapsed_and_resets_stay_missing():
    assert resource_rate((100, 2), (114, 9)) == .5
    assert resource_rate((100, 9), (114, 2)) is None


def test_public_uid_owner_ambiguity_is_not_silently_joined():
    mapping = {}
    unique_insert(mapping, ("pod", 100), "uid-a")
    with pytest.raises(ValueError, match="Ambiguous"):
        unique_insert(mapping, ("pod", 100), "uid-b")
