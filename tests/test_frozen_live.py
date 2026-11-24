"""Injected numeric responses only; no HTTP client or live lab configuration."""
import copy

import pytest

from chaosgen.ingestion import frozen_live as live
from chaosgen.ml import frozen_pilot as pilot
from chaosgen.ml import frozen_capture as capture
from tests.test_frozen_capture import saved_capture, upload_client, upload
from tests.test_frozen_pilot_admission import admitted_inputs, synthetic_bundle


class SimulatedSource:
    def __init__(self, value):
        self.value = value
        self.requests = []
        self.identities = 0

    def read_identity(self, *, timeout_seconds):
        assert timeout_seconds == 5
        self.identities += 1
        return {key: copy.deepcopy(self.value[key]) for key in ("bindings", "source_provenance")}

    def query(self, request):
        self.requests.append(request)
        item = next(i for i in self.value["items"] if i["role"] == request["role"])
        response = copy.deepcopy(item["response"])
        for row in response["data"]["result"]:
            row["metric"].update(job="synthetic-job", instance="synthetic-source")
            row["values"] = [p for p in row["values"] if request["start"] <= p[0] <= request["end"]]
        return response


@pytest.mark.parametrize("case", ["normal", "reset", "stale"])
def test_upload_and_simulated_server_export_identically(saved_capture, upload_client, monkeypatch, case):
    root, _, value, _ = saved_capture
    if case != "normal":
        role = "resources" if case == "reset" else "resources_clock"
        item = next(i for i in value["items"] if i["role"] == role)
        item["response"]["data"]["result"][0]["values"][10][1] = "0"
    source = SimulatedSource(value)
    monkeypatch.setattr(pilot, "PROJECT_ROOT", root)
    upload_client.app.state.frozen_query_source = source
    saved = upload(upload_client, value)
    fetched = upload_client.post("/v1/telemetry/analyze-frozen-window", json={"start": 360, "end": 1200},
                                headers={"X-Operator-Name": "synthetic"})
    assert saved.status_code == fetched.status_code == 200, fetched.text
    assert saved.json()["review"] == fetched.json()["review"]
    assert saved.json()["review_id"] != fetched.json()["review_id"]
    details = fetched.json()["candidate_details"]
    assert details["feature_sha256"] == saved.json()["candidate_details"]["feature_sha256"]
    assert details["clustering"]["label"] == "Groups (k=2, exploratory)"
    assert source.identities == 2
    assert len(source.requests) == 4
    assert all(r["step"] == 60 and r["timeout_seconds"] == 5 and r["maximum_bytes"] == 2 * 2**20 for r in source.requests)


@pytest.mark.parametrize("case", ["approval", "bundle", "approval_missing", "identity", "source", "after", "timeout", "oversize", "projection", "identity_timeout", "total_budget"])
def test_simulated_source_refuses_drift_or_budget_failure(saved_capture, monkeypatch, case):
    root, _, value, _ = saved_capture
    source = SimulatedSource(value)
    ticks = [0.]
    if case == "approval":
        (root / pilot.APPROVAL_PATH).write_bytes(b"changed")
    elif case == "bundle":
        (root / "models" / pilot.BUNDLE_NAME / "bundle.joblib").write_bytes(b"changed")
    elif case == "approval_missing":
        (root / pilot.APPROVAL_PATH).unlink()
    elif case == "identity":
        source.value = copy.deepcopy(value)
        source.value["bindings"][next(iter(value["bindings"]))]["uid"] = "drift"
    elif case == "source":
        source.value = {**value, "source_provenance": "wrong source"}
    original_query = source.query
    original_identity = source.read_identity
    def identity(**kwargs):
        result = original_identity(**kwargs)
        if case == "identity_timeout":
            ticks[0] += 6
        return result
    def query(request):
        result = original_query(request)
        if case == "after":
            source.value = {**value, "source_provenance": "changed during collection"}
        elif case == "timeout":
            ticks[0] += 6
        elif case == "total_budget":
            ticks[0] += 4
        elif case == "oversize":
            result["padding"] = "x" * (2 * 2**20)
        elif case == "projection":
            duplicate = copy.deepcopy(result["data"]["result"][0])
            duplicate["metric"]["job"] = "other-job"
            result["data"]["result"].append(duplicate)
        return result
    with pytest.raises((ValueError, TimeoutError)):
        live.analyze_live_window(start=360, end=86760 if case == "total_budget" else 1200, read_identity=identity,
                                 query=query, root=root, clock=lambda: ticks[0])
    if case in {"approval", "bundle", "approval_missing"}:
        assert source.identities == 0 and source.requests == []
    if case in {"identity", "source"}:
        assert source.requests == []


def test_full_day_queries_are_bounded_and_nonoverlapping(saved_capture, monkeypatch):
    root, _, value, _ = saved_capture
    source = SimulatedSource(value)
    # Examine the transport/normalization independently of a second day's inference.
    monkeypatch.setattr(capture, "analyze_capture_data", lambda value, **kwargs: value)
    result = live.analyze_live_window(start=360, end=86760, read_identity=source.read_identity,
                                      query=source.query, root=root)
    assert result["analysis_end"] - result["analysis_start"] == 86400
    assert len(source.requests) == 20
    for role in capture.ROLES:
        requests = [r for r in source.requests if r["role"] == role]
        assert all((r["end"] - r["start"]) / 60 + 1 <= 360 for r in requests)
        assert all(a["end"] + 60 == b["start"] for a, b in zip(requests, requests[1:]))


def test_missing_source_approval_refuses_without_network(saved_capture, upload_client, monkeypatch):
    monkeypatch.setattr(pilot, "PROJECT_ROOT", saved_capture[0])
    response = upload_client.post("/v1/telemetry/analyze-frozen-window", json={"start":360,"end":1200},
                                  headers={"X-Operator-Name":"synthetic"})
    assert response.status_code == 422 and "approval missing" in response.json()["detail"]
    assert upload_client.get("/v1/telemetry/frozen-status").json() == {"enabled":True,"live_enabled":False}


def test_query_clock_reads_timestamp_before_label_projection(admitted_inputs):
    _, approval, _ = admitted_inputs
    queries = live.query_catalogue(approval["bindings"])
    assert 'container=""' in queries["resources"]
    assert 'interface!="lo"' in queries["network"]
    for role in ("resources_clock", "network_clock"):
        assert "label_replace(timestamp(container_" in queries[role]
        assert "timestamp(label_replace" not in queries[role]
        assert queries[role].startswith("min by")
