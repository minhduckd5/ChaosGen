"""Role label policies on fabricated numeric matrices, never live fixtures."""

import copy
import io
import json
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from chaosgen.ingestion.lab_candidate_labels import project_matrix
from chaosgen.ingestion.lab_candidate_live import NumericTransport


def matrix(*labels):
    return {"status": "success", "data": {"resultType": "matrix", "result": [
        {"metric": item, "values": [[1000, "1"]]} for item in labels]}}


def resource(**extra):
    return {"source_metric": "container_cpu_usage_seconds_total", "namespace": "default",
            "pod": "fixture-pod", "container": "server", "cpu": "total", "id": "runtime-a", **extra}


def test_known_metadata_dropped_but_runtime_and_uid_preserved():
    body, info = project_matrix(matrix(resource(fleet="fixture", image="fixture-image")),
        "resource_raw", pod_uids={("default", "fixture-pod"): "fixture-uid"})
    labels = body["data"]["result"][0]["metric"]
    assert labels["uid"] == "fixture-uid"
    assert labels["id"] == "runtime-a"
    assert "fleet" not in labels and "image" not in labels
    assert info["output_series"] == 1


def test_metadata_drop_collision_rejected_even_for_equal_values():
    with pytest.raises(ValueError, match="collision"):
        project_matrix(matrix(resource(fleet="one"), resource(fleet="two")), "resource_raw")


def test_chunk_join_rejects_changed_dropped_identity():
    registry = {}
    project_matrix(matrix(resource(fleet="one")), "resource_raw", registry=registry)
    with pytest.raises(ValueError, match="collision"):
        project_matrix(matrix(resource(fleet="two")), "resource_raw", registry=registry)


def test_cpu_pod_and_pod_sandbox_filtered_but_network_is_separate():
    network = {"source_metric": "container_network_receive_bytes_total", "namespace": "default",
               "pod": "fixture-pod", "interface": "eth0", "id": "pod-network"}
    body, info = project_matrix(matrix(resource(container=""), resource(container="POD"), network), "resource_raw")
    assert info["filtered_container_series"] == 2
    assert info["pod_network_series"] == 1
    assert len(body["data"]["result"]) == 1


def test_overlapping_pod_network_ids_cannot_double_count():
    network = {"source_metric": "container_network_receive_bytes_total", "namespace": "default",
               "pod": "fixture-pod", "interface": "eth0", "id": "one"}
    other = {**network, "id": "two"}
    with pytest.raises(ValueError, match="double count"):
        project_matrix(matrix(network, other), "resource_raw")


def test_loki_is_only_app_aggregate_and_empty_remains_empty():
    original = matrix({"app": "frontend"})
    result, _ = project_matrix(original, "log_volume")
    assert result == original
    with pytest.raises(ValueError, match="filename"):
        project_matrix(matrix({"app": "frontend", "filename": "fixture"}), "log_volume")
    empty, _ = project_matrix(matrix(), "log_error_rate")
    assert not empty["data"]["result"]


def test_missing_required_container_identity_and_unknown_label_fail():
    labels = resource()
    labels.pop("pod")
    with pytest.raises(ValueError, match="identity"):
        project_matrix(matrix(labels), "resource_raw")
    with pytest.raises(ValueError, match="unexpected"):
        project_matrix(matrix(resource(unexpected="fixture")), "resource_raw")


def test_http_preserves_counter_and_bucket_identity():
    labels = {"cluster": "fixture", "instance": "collector", "job": "otel",
              "service_name": "frontend", "service_namespace": "default",
              "http_response_status_code": "200", "telemetry_sdk_name": "fixture", "le": "1"}
    original = matrix(labels)
    snapshot = copy.deepcopy(original)
    result, _ = project_matrix(original, "buckets")
    assert result == snapshot and original == snapshot


def test_capture_sink_never_receives_non_numeric_samples():
    saved = []
    transport = NumericTransport({"prometheus": "http://fixture.invalid"},
                                 response_sink=lambda *args: saved.append(args))
    body = matrix(resource())
    body["data"]["result"][0]["values"] = [[1000, "non-numeric-fixture-marker"]]
    transport.opener = SimpleNamespace(open=lambda *args, **kwargs:
        nullcontext(io.BytesIO(json.dumps(body).encode())))
    with pytest.raises(ValueError, match="Numeric samples required"):
        transport({"role": "resource_raw", "service": "prometheus", "query": "fixture",
                   "start": 1000, "end": 1000, "step": 60})
    assert saved == []
