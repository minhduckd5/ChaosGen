"""Synthetic new-window collection/admission/feature tests; no network or real data."""

import numpy as np
import pandas as pd
import pytest

from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ml import lab_domain_transform as t
from chaosgen.ml.lab_domain_window import build_features


def fixture_registration():
    labels = [
        "__name__",
        "source_metric",
        "namespace",
        "pod",
        "uid",
        "cpu",
        "container",
        "interface",
        "app",
        "replicaset",
        "owner_name",
        "owner_kind",
        "deployment",
        "unit",
        "resource",
        "service_name",
        "http_status",
        "le",
        "job",
    ]
    owner = {
        "deployment": "frontend",
        "matched_owner_slots": 99,
        "binding": {
            "pod_uid": "puid",
            "replicaset": "rs",
            "replicaset_uid": "ruid",
            "deployment_uid": "duid",
        },
    }
    identity = {
        "entity_uid": "duid",
        "namespace": "default",
        "kind": "Deployment",
        "cluster_fingerprint": "cluster",
        "source_fingerprint": "source",
        "entity_key": "default/Deployment/frontend/duid",
    }
    return {
        "window_id": "synthetic",
        "context": "fixture",
        "approved_at": 1800000000,
        "support_start": 1800000060,
        "support_end": 1800001260,
        "mapping_sha256": "m",
        "policy_sha256": "p",
        "collector_sha256": "c",
        "source_fingerprint": "source",
        "endpoints": {
            "prometheus": "http://127.0.0.1:9999",
            "loki": "http://127.0.0.1:9998",
        },
        "source_proof": {
            "namespace": "default",
            "source_fingerprint": "source",
            "ownership": {"pod": owner},
            "identity_metadata": {"frontend": identity},
            "native_http_unsampled": True,
            "pipeline_labels": {"job": "native-metrics"},
            "http_source": {
                "labels": {"service_name": "frontend"},
                "http_status_label": "http_status",
            },
        },
        "queries": [
            {
                "role": role,
                "service": "loki" if role.startswith("log_") else "prometheus",
                "query": role,
                "lookback_seconds": 300,
                "allowed_labels": labels,
            }
            for role in sorted(b.ROLES)
        ],
    }


def fixture_response(request):
    role = request["role"]
    times = np.arange(request["start"], request["end"] + 1, 60).tolist()
    origin = 1800000360

    def series(labels, value):
        return {
            "metric": labels,
            "values": [[s, str(value((s - origin) / 60, s))] for s in times],
        }

    pod = {"namespace": "default", "pod": "pod", "uid": "puid"}
    if role in ("resource_raw", "resource_clock"):
        result = []
        for name, metric, value in (
            ("cpu", "container_cpu_usage_seconds_total", lambda i: 10 + i * 0.6),
            (
                "mem",
                "container_memory_working_set_bytes",
                lambda i: 10 * 2**20 + i * 1024,
            ),
            ("rx", "container_network_receive_bytes_total", lambda i: 10000 + i * 6000),
            (
                "tx",
                "container_network_transmit_bytes_total",
                lambda i: 20000 + i * 6000,
            ),
        ):
            labels = {
                "namespace": "default",
                "pod": "pod",
                "container": "app",
                "source_metric": metric,
            }
            if name == "cpu":
                labels["cpu"] = "total"
            if name in ("rx", "tx"):
                labels["interface"] = "eth0"
            result.append(
                series(
                    labels,
                    lambda i, s, value=value: (
                        s - 10 if role == "resource_clock" else value(i)
                    ),
                )
            )
    elif role == "capacity_raw":
        result = [
            series(
                {
                    **pod,
                    "__name__": "kube_pod_container_resource_limits",
                    "container": "app",
                    "resource": r,
                    "unit": u,
                },
                lambda i, s, v=v: v,
            )
            for r, u, v in (("cpu", "core", 0.2), ("memory", "byte", 64 * 2**20))
        ]
    elif role in ("baseline_workload_ready", "pod_identity"):
        result = [series(pod, lambda i, s: 1)]
    elif role == "pod_owner":
        result = [
            series(
                {**pod, "owner_name": "rs", "owner_kind": "ReplicaSet"}, lambda i, s: 1
            )
        ]
    elif role == "replicaset_owner":
        result = [
            series(
                {
                    "namespace": "default",
                    "replicaset": "rs",
                    "owner_name": "frontend",
                    "owner_kind": "Deployment",
                },
                lambda i, s: 1,
            )
        ]
    elif role == "desired_replicas":
        result = [
            series({"namespace": "default", "deployment": "frontend"}, lambda i, s: 1)
        ]
    elif role.startswith("pipeline_"):
        result = [
            series(
                {"job": "native-metrics"},
                lambda i, s: 1 if role == "pipeline_up" else 0,
            )
        ]
    elif role.startswith("log_"):
        result = [
            series({"app": "frontend"}, lambda i, s: 2 if role == "log_volume" else 0)
        ]
    else:
        labels = {"service_name": "frontend", "http_status": "200"}
        clock = role.endswith("timestamp")
        if role.startswith("bucket"):
            result = [
                series(
                    {**labels, "le": limit},
                    lambda i, s: s - 10 if clock else 1000 + i * 100,
                )
                for limit in ("1", "+Inf")
            ]
        else:
            result = [series(labels, lambda i, s: s - 10 if clock else 1000 + i * 100)]
    return {"status": "success", "data": {"resultType": "matrix", "result": result}}


def collect_fixture(tmp_path, registration=None, transport=fixture_response):
    reg = registration or fixture_registration()
    a, d = tmp_path / "primary", tmp_path / "mirror"
    ref = b.collect_bundle(
        reg, b.digest(reg), transport, lambda: reg["source_proof"], a, d
    )
    return a, d, ref


def test_new_window_raw_to_features_and_mirror(tmp_path):
    a, d, ref = collect_fixture(tmp_path)
    reg, items = b.load_bundle(a, d, ref["sha256"])
    frame, proof = build_features(reg, items)
    assert proof["complete_http_slots"] == 15
    assert proof["owner_gap_slots"] == 0
    assert not frame.fit_certified.any()
    assert set(frame.split) == {"evaluation"}
    assert frame.iloc[-1].cpu__mean == pytest.approx(0.01)
    assert frame.iloc[-1].network__mean == pytest.approx(200)
    assert frame.iloc[-1].availability__mean == 1
    assert frame.iloc[-1].errors__mean == 0
    assert list(frame[list(t.FEATURE_COLUMNS)].columns) == list(t.FEATURE_COLUMNS)
    for path in a.rglob("*.json"):
        assert b.file_digest(path) == b.file_digest(d / path.relative_to(a))


@pytest.mark.parametrize(
    "mutation,match",
    [
        (
            lambda r: r.update(
                support_start=b.PROTECTED[0][1] - 60, approved_at=b.PROTECTED[0][0] - 60
            ),
            "holdout",
        ),
        (lambda r: r.update(approved_at=r["support_start"]), "backdated"),
        (
            lambda r: r["queries"][0].update(query="x[10m]", lookback_seconds=300),
            "support",
        ),
        (lambda r: r["queries"][0].update(query="x @ 1"), "timestamps"),
        (lambda r: r["queries"].pop(), "inventory"),
        (lambda r: r.update(context="test"), "context"),
    ],
)
def test_registration_rejected_before_dispatch(tmp_path, mutation, match):
    reg = fixture_registration()
    mutation(reg)
    calls = []
    with pytest.raises(ValueError, match=match):
        collect_fixture(tmp_path, reg, lambda r: calls.append(r))
    assert not calls


def test_all_support_planned_before_first_request(tmp_path):
    reg = fixture_registration()
    reg["queries"][0]["lookback_seconds"] = 5000
    with pytest.raises(ValueError, match="short|inventory"):
        collect_fixture(tmp_path, reg)


@pytest.mark.parametrize("bad", ["streams", "warning", "outside", "conflict", "label"])
def test_response_guard(tmp_path, bad):
    def send(req):
        response = fixture_response(req)
        if bad == "streams":
            response["data"]["resultType"] = "streams"
        elif bad == "warning":
            response["warnings"] = ["partial"]
        elif bad == "outside":
            response["data"]["result"][0]["values"][0][0] -= 60
        elif bad == "label":
            response["data"]["result"][0]["metric"]["secret"] = "synthetic"
        else:
            point = response["data"]["result"][0]["values"][0]
            response["data"]["result"][0]["values"].append([point[0], "999"])
        return response

    with pytest.raises(ValueError):
        collect_fixture(tmp_path, transport=send)
    assert not (tmp_path / "primary/manifest.json").exists()


def test_missing_pipeline_evidence_does_not_fill_zero(tmp_path):
    def send(req):
        response = fixture_response(req)
        if req["role"] == "pipeline_drop":
            response["data"]["result"] = []
        return response

    a, d, ref = collect_fixture(tmp_path, transport=send)
    frame, proof = build_features(*b.load_bundle(a, d, ref["sha256"]))
    assert proof["complete_http_slots"] == 0
    assert frame.errors__mean.isna().all()


def test_ownership_gap_is_not_a_healthy_window(tmp_path):
    def send(req):
        response = fixture_response(req)
        if req["role"] == "pod_identity":
            response["data"]["result"][0]["metric"]["uid"] = "recreated"
        return response

    a, d, ref = collect_fixture(tmp_path, transport=send)
    frame, proof = build_features(*b.load_bundle(a, d, ref["sha256"]))
    assert proof["owner_gap_slots"] == 15
    assert frame.cpu__mean.isna().all()


def test_mirror_hash_and_registration_hash_fail_closed(tmp_path):
    a, d, ref = collect_fixture(tmp_path)
    (d / "registration.json").write_text("{}")
    with pytest.raises(ValueError, match="hash"):
        b.load_bundle(a, d, ref["sha256"])
    reg = fixture_registration()
    with pytest.raises(ValueError, match="Registration hash"):
        b.validate_registration(reg, "wrong")


def test_source_change_and_deadline_stop(tmp_path):
    reg = fixture_registration()
    proofs = iter([reg["source_proof"], {}])
    with pytest.raises(ValueError, match="changed"):
        b.collect_bundle(
            reg,
            b.digest(reg),
            fixture_response,
            lambda: next(proofs),
            tmp_path / "p",
            tmp_path / "d",
        )
    ticks = iter([0, 601])
    with pytest.raises(TimeoutError):
        b.collect_bundle(
            reg,
            b.digest(reg),
            fixture_response,
            lambda: reg["source_proof"],
            tmp_path / "p2",
            tmp_path / "d2",
            clock=lambda: next(ticks),
        )


def test_fixture_never_constructs_http_transport():
    reg = fixture_registration()
    with pytest.raises(PermissionError, match="Fixture"):
        b.AggregateHTTPTransport(reg, b.digest(reg))


def test_evaluation_arithmetic_matches_historical_fixture_bytewise():
    base = pd.DataFrame(
        {s: np.arange(10, dtype=float) for s in t.SIGNALS}, index=np.arange(10) * 60.0
    )
    base = base.assign(
        entity="frontend",
        entity_uid="uid",
        segment_id="s",
        split="train",
        candidate=True,
    )
    support = pd.DataFrame(
        {s: base.index for s in ("cpu", "memory", "network", "saturation")},
        index=base.index,
    )
    historical = t.segment_features(base, support, 0)
    base["split"] = "evaluation"
    evaluation = t.segment_features(base, support, 0, evaluation_context="fixture")
    assert (
        historical[list(t.FEATURE_COLUMNS)].to_numpy().tobytes()
        == evaluation[list(t.FEATURE_COLUMNS)].to_numpy().tobytes()
    )
    with pytest.raises(ValueError):
        t.segment_features(base, support, 0)


def test_no_gap_crossing_or_counter_reset():
    assert t.actual_rate((0, 10, 0), (120, 20, 110), 0) is None
    assert t.actual_rate((0, 10, 0), (60, 5, 50), 0) is None


def test_chunked_window_keeps_first_grid(tmp_path):
    reg = fixture_registration()
    reg["support_end"] += 2400
    a, d, ref = collect_fixture(tmp_path, reg)
    frame, proof = build_features(*b.load_bundle(a, d, ref["sha256"]))
    assert proof["slots"] == 55
    assert frame.timestamp.min() == reg["support_start"] + 300


def test_http_transport_rejects_unregistered_or_future_queries(monkeypatch):
    reg = fixture_registration()
    reg.update(
        context="read_only_demo",
        collection_approved=True,
        collector_sha256=b.file_digest(b.__file__),
    )
    transport = b.AggregateHTTPTransport(reg, b.digest(reg))
    monkeypatch.setattr(
        transport.session, "get", lambda *a, **k: pytest.fail("Unexpected network")
    )
    request = b.plan_requests(reg)[0]
    with pytest.raises(PermissionError, match="Unregistered"):
        transport({**request, "query": "unregistered_query"})
    monkeypatch.setattr(b.time, "time", lambda: reg["support_end"] - 1)
    with pytest.raises(PermissionError, match="finish"):
        transport(request)
