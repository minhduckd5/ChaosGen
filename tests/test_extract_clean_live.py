"""Contract checks for offline CLEAN extraction and rejected source semantics."""

import pytest

from scripts.extract_clean_live import rule, selected


# --- START MODIFICATION ---
# Reject sampled, anonymous or conflicting observations before feature preparation.
def test_half_open_segments_do_not_duplicate_shared_boundary():
    samples = [{"timestamp": t, "value": 1} for t in (0, 60, 120)]
    assert selected(samples, 0, 60) == samples[:1]
    assert selected(samples, 60, 120) == samples[1:2]


def test_duplicate_timestamps_are_not_support():
    with pytest.raises(ValueError, match="duplicate"):
        selected([{"timestamp": 0}, {"timestamp": 0}], 0, 60)


def test_sampled_recording_rule_stays_unmapped():
    result = rule({"query_id": "boutique_http_requests_rate5m", "entity_name": "frontend"},
                  "snapshot", {})
    assert result["signal"] is None
    assert result["sampled"]


def test_system_cpu_does_not_become_workload_cpu():
    result = rule({"query_id": "container_cpu_usage_seconds_total", "entity_name": "_system"},
                  "snapshot", {})
    assert result["signal"] is None


def test_native_requests_convert_five_minute_count_to_rate():
    result = rule({"query_id": "native_frontend_requests", "native_key": "requests"}, "http", {})
    assert result["signal"] == "request_rate"
    assert result["multiplier"] == 1 / 300


def test_log_wrong_window_not_silently_mapped():
    result = rule({"query_id": "log_volume", "entity_name": "frontend"}, "snapshot",
                  {"log_volume": {"query": 'rate({namespace="default"}[5m])'}})
    assert result["signal"] is None


def test_frontend_rpc_not_pooled_with_native_http():
    result = rule({"query_id": "rpc_server_call_duration_seconds_bucket", "entity_name": "frontend"},
                  "snapshot", {})
    assert result["signal"] is None
# --- END MODIFICATION ---
