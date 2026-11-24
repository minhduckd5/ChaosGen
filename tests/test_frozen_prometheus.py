"""Pinned identity and endpoint parity with simulated Prometheus responses only."""
import hashlib
import json

import pytest

from chaosgen.ingestion import frozen_prometheus as prom
from chaosgen.ingestion import frozen_live as live
from chaosgen.ml import frozen_pilot as pilot
from tests.test_frozen_live import SimulatedSource
from tests.test_frozen_capture import saved_capture, upload_client, upload
from tests.test_frozen_pilot_admission import admitted_inputs, synthetic_bundle


def source_record(value):
    return {"schema": "frozen-live-source/1", "origin": "http://127.0.0.1:9090",
            "bindings": value["bindings"], "source_provenance": value["source_provenance"],
            "controllers": {s: {"deployment": s, "deployment_uid": "synthetic-deploy-" + s,
                                 "replicaset_uid": "synthetic-rs-" + s} for s in value["bindings"]},
            "owner_authorization": "synthetic", "qualification_only": True,
            "identity_limits": prom.IDENTITY_LIMITS}


def fake_transport(value, case="normal"):
    source = source_record(value)
    catalogue = prom.identity_catalogue(source["bindings"])
    numeric = SimulatedSource(value)
    class Transport:
        def __init__(self, origin, specs):
            assert origin == source["origin"]
            self.specs = specs
            self.calls = []
        def get(self, path, params, timeout_seconds):
            self.calls.append((path, params))
            assert 0 < timeout_seconds <= 5
            if path.endswith("query_range"):
                role = next(k for k, q in live.query_catalogue(source["bindings"]).items() if q == params["query"])
                return numeric.query({"role": role, **params})
            role = next(k for k, q in catalogue.items() if q == params["query"])
            base = role.removesuffix("_sample_clock")
            rows = []
            for service, binding in source["bindings"].items():
                if base == "pod_identity":
                    labels = {k: binding[k] for k in ("namespace", "pod", "uid", "node")}
                    if case == "drift":
                        labels["uid"] = "changed"
                elif base == "pod_owner":
                    labels = {"namespace": binding["namespace"], "pod": binding["pod"],
                              "owner_kind": "ReplicaSet", "owner_name": binding["replicaset"]}
                else:
                    labels = {"namespace": binding["namespace"], "replicaset": binding["replicaset"],
                              "owner_kind": "Deployment", "owner_name": service}
                stamp = 1000000000 + (.053 if case == "skew_53ms" else 5 if case == "future" else 0)
                sample = 999999000 if case == "stale" else stamp + (5 if case == "future_sample" else 0)
                number = sample if role != base else 1
                rows.append({"metric": labels, "value": [stamp, str(number)]})
            return {"status": "success", "data": {"resultType": "vector", "result": rows}}
    return Transport


def test_prometheus_and_upload_review_export_match(saved_capture, upload_client, monkeypatch):
    root, _, value, _ = saved_capture
    monkeypatch.setattr(pilot, "PROJECT_ROOT", root)
    source = prom.FrozenPrometheusSource(source_record(value), start=360, end=1200,
        transport_factory=fake_transport(value), wall_clock=lambda: 1000000000)
    upload_client.app.state.frozen_query_source = source
    uploaded = upload(upload_client, value)
    fetched = upload_client.post("/v1/telemetry/analyze-frozen-window", json={"start": 360, "end": 1200},
                                headers={"X-Operator-Name": "synthetic"})
    assert fetched.status_code == uploaded.status_code == 200, fetched.text
    assert fetched.json()["review"] == uploaded.json()["review"]
    assert fetched.json()["candidate_details"] == uploaded.json()["candidate_details"]
    assert len(source.transport.calls) == 16


@pytest.mark.parametrize("case", ["drift", "stale", "future", "future_sample"])
def test_identity_failure_prevents_numeric_calls(saved_capture, case):
    root, _, value, _ = saved_capture
    source = prom.FrozenPrometheusSource(source_record(value), start=360, end=1200,
        transport_factory=fake_transport(value, case), wall_clock=lambda: 1000000000)
    with pytest.raises(ValueError, match="identity"):
        live.analyze_live_window(start=360, end=1200, read_identity=source.read_identity,
                                 query=source.query, root=root)
    assert all(path == "/api/v1/query" for path, _ in source.transport.calls)


def test_53ms_future_evaluation_and_sample_clocks_are_accepted(saved_capture):
    _, _, value, _ = saved_capture
    source = prom.FrozenPrometheusSource(source_record(value), start=360, end=1200,
        transport_factory=fake_transport(value, "skew_53ms"), wall_clock=lambda: 1000000000)
    assert source.read_identity(timeout_seconds=5)["bindings"] == value["bindings"]


def test_source_pin_and_default_live_access(admitted_inputs, monkeypatch):
    root, approval, calls = admitted_inputs
    monkeypatch.setattr(pilot, "PROJECT_ROOT", root)
    record = source_record(approval)
    raw = json.dumps(record).encode()
    path = root / prom.SOURCE_PATH
    path.write_bytes(raw)
    pin = hashlib.sha256(raw).hexdigest()
    assert prom.load_source(root, pin) == record
    monkeypatch.setattr(prom, "SOURCE_APPROVAL_SHA256", pin)
    monkeypatch.delenv("CHAOSGEN_FROZEN_LIVE_APPROVAL_SHA256", raising=False)
    monkeypatch.setenv("CHAOSGEN_FROZEN_LIVE", "0")
    with pytest.raises(ValueError, match="qualification only"):
        prom.configured_source(start=360, end=1200)
    record["qualification_only"] = False
    raw = json.dumps(record).encode()
    pin = hashlib.sha256(raw).hexdigest()
    path.write_bytes(raw)
    monkeypatch.setattr(prom, "SOURCE_APPROVAL_SHA256", pin)
    assert prom.live_enabled() is True
    assert len(prom.configured_source(start=360, end=1200).requests) == 4
    path.write_bytes(raw + b" ")
    with pytest.raises(ValueError, match="pin mismatch"):
        prom.load_source(root, pin)
    assert prom.live_enabled() is False
    assert calls == []


def test_full_day_has_32_registered_gets(saved_capture):
    _, _, value, _ = saved_capture
    source = prom.FrozenPrometheusSource(source_record(value), start=360, end=86760,
        transport_factory=fake_transport(value), wall_clock=lambda: 1000000000)
    assert len(source.transport.specs) == 32
    assert len(source.requests) == 20
