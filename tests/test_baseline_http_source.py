"""Native HTTP completeness, source isolation and approved classification boundaries."""
from copy import deepcopy
import importlib.util
from pathlib import Path
import sys

import pytest


# --- START MODIFICATION ---
script_dir = str(Path(__file__).parents[1] / "scripts")
sys.path.insert(0, script_dir)
try:
    spec = importlib.util.spec_from_file_location("http_source", Path(script_dir) / "pull_baseline_http.py")
    http = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(http)
finally:
    sys.path.remove(script_dir)


def point():
    return {"request_count": 500, "error_count": None, "p95": 0.1,
            "inf_bucket_ratio": 1, "up": 1, "refused": 0, "export_failed": 0,
            "client_4xx_count": None}


def test_missing_numerator_zero_requires_all_completeness_proofs():
    result = http.resolve_point(point(), unsampled=True, matching_source=True)
    assert result == {"complete": True, "error_ratio": 0, "missing_numerator_zero": True}


@pytest.mark.parametrize("key,value", [("up", 0), ("refused", 1), ("export_failed", 1),
                                      ("inf_bucket_ratio", 0.9), ("request_count", None),
                                      ("refused", None), ("client_4xx_count", 1)])
def test_incomplete_pipeline_never_imputes_zero(key, value):
    values = point()
    values[key] = value
    result = http.resolve_point(values, unsampled=True, matching_source=True)
    assert not result["complete"]
    assert result["error_ratio"] is None
    assert not result["missing_numerator_zero"]


@pytest.mark.parametrize("unsampled,matching", [(False, True), (True, False)])
def test_sampling_or_mixed_source_remains_unknown(unsampled, matching):
    assert not http.resolve_point(point(), unsampled=unsampled, matching_source=matching)["complete"]


def test_error_count_and_denominator_are_same_population():
    values = point()
    values["error_count"] = 5
    assert http.resolve_point(values, unsampled=True, matching_source=True)["error_ratio"] == 0.01
    values["error_count"] = 600
    assert not http.resolve_point(values, unsampled=True, matching_source=True)["complete"]


def test_query_set_does_not_fall_back_to_sampled_spanmetrics():
    policy = {"source": {"metric": "http_server_request_duration_seconds", "labels": {"service_name": "frontend"},
                         "http_status_label": "http_response_status_code"}}
    query_set = http.queries(policy)
    assert all("traces_spanmetrics" not in q and " or " not in q for q in query_set.values())
    assert all('service_name="frontend"' in query_set[name] for name in ("request_count", "error_count", "p95"))
# --- END MODIFICATION ---
