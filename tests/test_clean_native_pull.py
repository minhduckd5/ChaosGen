"""Counter resets and log-query gaps must never turn into healthy zeros."""

from scripts.pull_clean_native import counter_delta, resolve_log_error


# MODIFIED: Validate only same-series, adjacent-interval counter arithmetic.
def test_reset_interval_stays_missing():
    assert counter_delta(100, 3, 60) is None
    assert counter_delta(3, 9, 60) == .1


def test_gap_or_invalid_counter_stays_missing():
    assert counter_delta(1, 9, 120) is None
    assert counter_delta(None, 9, 60) is None
    assert counter_delta(1, float('nan'), 60) is None


def test_absent_log_error_needs_positive_same_slot_volume():
    assert resolve_log_error(None, 1, True) == 0
    assert resolve_log_error(None, None, True) is None
    assert resolve_log_error(None, 0, True) is None
    assert resolve_log_error(None, 1, False) is None


def test_existing_log_error_is_not_dropped():
    assert resolve_log_error(.2, 1, True) == .2
