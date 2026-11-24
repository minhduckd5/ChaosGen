"""MicroSS evidence preserves real clocks without inventing fault mappings."""
import zipfile

import pytest

from scripts.audit_gaia_micross import metric_rows, run_events, select_members


# MODIFIED: Validate incompatible clocks, true injection timing and bounded sampling.
def test_metric_real_clock_and_cadence():
    assert metric_rows(b"timestamp,value\n1625133601000,2\n1625133661000,3\n")["median_cadence_seconds"] == 60


@pytest.mark.parametrize("value", ["nan", "inf"])
def test_metric_nonfinite_quarantined(value):
    with pytest.raises(ValueError):
        metric_rows(f"timestamp,value\n1625133601000,{value}\n".encode())


def test_duplicate_clock_conflict_reported_without_transform():
    report = metric_rows(b"timestamp,value\n1625133601000,2\n1625133601000,3\n")
    assert report["duplicate_timestamp_rows"] == 1
    assert report["conflicting_duplicate_rows"] == 1
    assert report["transform_applied"] is False


def test_out_of_order_preserves_real_clock_evidence():
    report = metric_rows(b"timestamp,value\n1625133661000,2\n1625133601000,3\n")
    assert report["out_of_order_transitions"] == 1
    assert report["median_cadence_seconds"] == 60
    assert report["transform_applied"] is False


def test_injection_time_not_day_or_warning_time():
    raw = b'datetime,service,message\n2021-07-01,dbservice1,"[memory_anomalies] start at 2021-07-01 11:44:26.882752 and lasts 600 seconds"\n'
    event = run_events(raw)["parsed_injections"][0]
    assert event["start_civil_time"] == "2021-07-01 11:44:26.882752"
    assert event["timezone"] is None
    assert event["entity_v2_fault_family"] is None


def test_sampling_stratifies_and_bounds():
    names = ["metric/db1_cpu_a.csv", "metric/db1_cpu_b.csv", "metric/db1_memory_a.csv"]
    items = [zipfile.ZipInfo(n) for n in names]
    selected = select_members(items, 2)
    assert len(selected) == 2
    assert any("memory" in i.filename for i in selected)
