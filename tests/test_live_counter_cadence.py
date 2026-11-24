import math

import pytest

from scripts.review_live_counter_cadence import patterns


def test_zero_then_double_motif_requires_independent_local_reference():
    values = [1, 1, 1, 1, 0, 2, 1, 1, 1, 1]
    result = patterns([i*60 for i in range(len(values))], values)
    assert result["approximately_double_after_zero"] == 1
    assert result["zero_bins"] == 1


def test_idle_zero_bins_are_not_automatically_jitter():
    result = patterns([i*60 for i in range(10)], [0]*10)
    assert result["zero_bins"] == 10
    assert result["approximately_double_after_zero"] == 0


def test_gap_and_missing_bin_cannot_supply_pair_or_reference():
    assert patterns([0, 120], [0, 2])["zero_then_positive_pairs"] == 0
    assert patterns([0, 60], [math.nan, 2])["finite_adjacent_pairs"] == 0
    assert patterns([0, 60], [0, 2])["local_reference_insufficient"] == 1


def test_distinct_runtime_segment_calls_have_no_shared_state():
    patterns([i*60 for i in range(6)], [1]*6)
    assert patterns([0, 60], [0, 2])["approximately_double_after_zero"] == 0


def test_repeated_timestamp_rejected_instead_of_double_counted():
    with pytest.raises(ValueError):
        patterns([0, 0], [0, 2])
