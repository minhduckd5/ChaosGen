"""GAIA labels do not justify invented entities, units or timestamps."""

import pytest

from chaosgen.evaluation.gaia_adapter import parse_rows


# MODIFIED: Preserve documented timestamp/label semantics before any Entity v2 mapping.
def test_real_millisecond_epoch_and_labels():
    rows = parse_rows(b'timestamp,value,label\n1573912800000,99,0.0\n1573913100000,120,1.0\n')
    assert rows[0].timestamp_seconds == 1573912800
    assert rows[1].anomaly_label == 1


def test_reject_fake_or_second_epoch_in_millisecond_schema():
    with pytest.raises(ValueError, match="millisecond"):
        parse_rows(b'timestamp,value,label\n1,99,0\n')


def test_reject_nonfinite_values():
    with pytest.raises(ValueError, match="Invalid"):
        parse_rows(b'timestamp,value,label\n1573912800000,nan,0\n')


def test_reject_duplicate_time_support():
    with pytest.raises(ValueError, match="increase"):
        parse_rows(b'timestamp,value,label\n1573912800000,99,0\n1573912800000,100,1\n')
