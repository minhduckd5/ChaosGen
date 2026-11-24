import math

import pytest

from scripts.audit_gaia_cycle3 import canonical_metric, parse_runs


def test_canonical_order_and_agreeing_duplicates_are_one_observation():
    rows, review = canonical_metric(b"timestamp,value\n1625097660000,2\n1625097600000,1\n1625097600000,1\n")
    assert [r["value"] for r in rows] == [1, 2]
    assert review["agreeing_duplicate_rows"] == 1
    assert review["out_of_order_transitions"] == 1


def test_every_conflicting_timestamp_is_quarantined_not_averaged():
    rows, review = canonical_metric(b"timestamp,value\n1625097600000,1\n1625097600000,2\n1625097600000,2\n")
    assert rows == []
    assert review["conflicting_timestamps_quarantined"] == [1625097600]
    assert review["agreeing_duplicate_rows"] == 1


@pytest.mark.parametrize("value", ("nan", "inf"))
def test_invalid_metric_cannot_count_as_healthy(value):
    with pytest.raises(ValueError):
        canonical_metric(f"timestamp,value\n1625097600000,{value}\n".encode())


def test_fractional_cpu_duration_is_preserved_but_not_certified_or_timezone_guessed():
    raw = (b"datetime,service,message\n2021-07-26,webservice2,"
           b"2021-07-26 03:31:34 | WARNING | 0.0.0.3 | 172.17.0.4 | webservice2 | "
           b"[cpu_anomalies] start at 2021-07-26 03:31:34.257418 and lasts 1631517.6494772434 seconds\n")
    result = parse_runs(raw)
    event = result["events"][0]
    assert math.isclose(event["duration_seconds"], 1631517.6494772434)
    assert event["epoch_start"] is None and event["timezone"] is None
    assert not event["certified_episode"] and not event["duration_verified"]
    assert result["service_ip_evidence"][0]["node_ip"] == "0.0.0.3"
    assert "message" not in event
