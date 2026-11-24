"""Invented saved aggregates, frozen arithmetic parity and the real upload route."""
import copy
import json
from threading import Lock
from types import SimpleNamespace
import numpy as np

import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from chaosgen.advisor import report_store
from chaosgen.api.routes import telemetry
from chaosgen.gui import analysis_pipeline as pipeline
from chaosgen.ml import frozen_capture as capture
from chaosgen.ml import frozen_pilot as pilot
from chaosgen.ml import lab_local_bundle as lab
from tests.test_frozen_pilot_admission import admitted_inputs, synthetic_bundle
from tests.test_frozen_gate_c_scoring import module as reference_scorer


def numeric_capture(approval):
    matrices = {role: [] for role in sorted(capture.ROLES)}
    for service, binding in approval["bindings"].items():
        for metric in capture.METRICS:
            role = "network" if metric.startswith("container_network") else "resources"
            labels = {"namespace": binding["namespace"], "pod": binding["pod"],
                      "node": binding["node"], "source_metric": metric,
                      "id": binding["pod_cgroup_id"]}
            values = [[tick, str(100 + tick * 2)] for tick in range(0, 1201, 60)]
            clocks = [[tick, str(tick)] for tick in range(0, 1201, 60)]
            matrices[role].append({"metric": labels, "values": values})
            matrices[role + "_clock"].append({"metric": labels, "values": clocks})
    return {"schema": capture.SCHEMA, "bindings": copy.deepcopy(approval["bindings"]),
            "source_provenance": approval["source_provenance"],
            "support_start": 0, "analysis_start": 360, "analysis_end": 1200,
            "items": [{"role": role, "response": {"status": "success", "data": {
                "resultType": "matrix", "result": rows}}} for role, rows in matrices.items()]}


@pytest.fixture
def saved_capture(admitted_inputs, monkeypatch):
    root, approval, _ = admitted_inputs
    value = numeric_capture(approval)
    path = root / "capture.json"
    path.write_text(json.dumps(value), encoding="utf-8")
    original = pilot.admit_frozen_pilot
    monkeypatch.setattr(pilot, "admit_frozen_pilot", lambda bindings, **kwargs:
        original(bindings, source_provenance=kwargs["source_provenance"], root=root))
    return root, approval, value, path


def test_inventory_candidate_reviews_twelve_services_without_live_admission(tmp_path, monkeypatch):
    from tests.test_lab_local_bundle import healthy

    fit, cal, _ = healthy()
    reference = lab.SERVICES[0]
    bindings = {}
    services = (*lab.SERVICES, "adservice", "cartservice", "checkoutservice", "currencyservice",
                "emailservice", "frontend", "loadgenerator", "redis-cart")
    for service in services:
        fit.setdefault(service, fit[reference])
        cal.setdefault(service, cal[reference])
        bindings[service] = {"namespace": "default", "pod": service, "node": "fixture",
                             "uid": service, "pod_cgroup_id": "/" + service}
    provenance = "synthetic-fixture"
    candidate = lab.train(fit, cal, bindings, {"source_provenance": provenance},
                          service_inventory=services)
    directory = tmp_path / "candidate"
    pin = lab.export(candidate, directory)
    value = numeric_capture({"bindings": bindings, "source_provenance": provenance})
    monkeypatch.setattr(pilot, "admit_frozen_pilot", lambda *args, **kwargs:
                        pytest.fail("Saved candidate review attempted live pilot admission"))
    result = capture.analyze_inventory_capture(value, directory=directory, manifest_sha256=pin)
    report = result.candidate_details
    assert {row["service"] for row in report["scores"]} == set(services)
    assert report["scoreable_rows"] == 12 * 14
    assert all(set(row["detectors"]) == pilot.DETECTORS for row in report["scores"])
    assert report["bundle"] == "candidate"
    value["source_provenance"] = "other-source"
    with pytest.raises(pilot.FrozenAdmissionError, match="inventory or source"):
        capture.analyze_inventory_capture(value, directory=directory, manifest_sha256=pin)


@pytest.mark.parametrize("case", ["normal", "reset", "stale", "clock_gap", "stalled", "nan", "ambiguous", "zero"])
def test_saved_features_and_all_scores_match_pinned_arithmetic(saved_capture, case):
    root, approval, value, path = saved_capture
    resources = next(i for i in value["items"] if i["role"] == "resources")["response"]["data"]["result"]
    clocks = next(i for i in value["items"] if i["role"] == "resources_clock")["response"]["data"]["result"]
    if case == "reset":
        resources[0]["values"][10][1] = "0"
    elif case == "stale":
        clocks[0]["values"][10][1] = "0"
    elif case == "clock_gap":
        del clocks[0]["values"][10]
    elif case == "stalled":
        clocks[0]["values"][10][1] = clocks[0]["values"][9][1]
    elif case == "nan":
        resources[0]["values"][10][1] = "NaN"
    elif case == "ambiguous":
        extra = copy.deepcopy(resources[0])
        extra["metric"]["container"] = "ambiguous"
        resources.append(extra)
    elif case == "zero":
        for item in value["items"]:
            if not item["role"].endswith("clock"):
                for row in item["response"]["data"]["result"]:
                    row["values"] = [[t, "0"] for t, _ in row["values"]]
    path.write_text(json.dumps(value), encoding="utf-8")
    admitted = pilot.admit_frozen_pilot(approval["bindings"], source_provenance=approval["source_provenance"])
    data = capture.capture_matrices(value)
    result = capture.analyze_saved_capture(path, root=root)
    assert result.candidate_details["feature_columns"] == list(lab.COLUMNS)
    reference = reference_scorer()
    for service, binding in approval["bindings"].items():
        expected_raw = reference.physical(data, binding, 0, 1200)
        actual_raw = capture.physical_channels(data, binding, 0, 1200)
        pd.testing.assert_frame_equal(actual_raw, expected_raw, check_exact=True)
        expected_features = lab.features(expected_raw).loc[:, list(lab.COLUMNS)]
        actual_features = lab.features(actual_raw).loc[:, list(lab.COLUMNS)]
        pd.testing.assert_frame_equal(actual_features, expected_features, check_exact=True)
        expected = lab.score(admitted["bundle"], expected_features.loc[expected_features.index >=
            pd.Timestamp(360, unit="s", tz="UTC")], service=service, binding=binding)
        rows = [row for row in result.candidate_details["scores"] if row["service"] == service]
        assert len(rows) == len(expected) == 14
        for actual, (stamp, row) in zip(rows, expected.iterrows(), strict=True):
            assert actual["bin_start"] == int(stamp.timestamp())
            assert actual["status"] == row["status"]
            for detector in pilot.DETECTORS:
                scored = row["status"] == "SCOREABLE"
                assert actual["detectors"][detector] == {
                    "score": float(row[detector]) if scored else None,
                    "flagged": bool(row[detector + "__alarm"]) if scored else None}
    json.dumps(result.candidate_details, allow_nan=False)
    assert not result.report.generated_experiments
    if case in {"reset", "stale", "clock_gap", "stalled", "nan", "ambiguous"}:
        assert result.candidate_details["unknown_rows"] > 0


@pytest.mark.parametrize("case", ["duplicate", "missing_clock", "oversize_window", "warnings", "raw_logs"])
def test_unsafe_or_ambiguous_saved_capture_is_refused(saved_capture, case):
    root, _, value, path = saved_capture
    if case == "duplicate":
        value["items"].append(copy.deepcopy(value["items"][0]))
    elif case == "missing_clock":
        value["items"] = [item for item in value["items"] if item["role"] != "network_clock"]
    elif case == "oversize_window":
        value["analysis_end"] = 200000
    elif case == "warnings":
        value["items"][0]["response"]["warnings"] = ["incomplete"]
    elif case == "raw_logs":
        value["items"][0]["response"]["data"]["resultType"] = "streams"
    path.write_text(json.dumps(value), encoding="utf-8")
    with pytest.raises(ValueError):
        capture.analyze_saved_capture(path, root=root)


@pytest.mark.parametrize("case", ["size", "schema", "value", "labels", "clock_type", "shape"])
def test_invalid_capture_refuses_before_deserializing_owned_bundle(saved_capture, monkeypatch, case):
    root, _, value, path = saved_capture
    row = value["items"][0]["response"]["data"]["result"][0]
    if case == "size":
        monkeypatch.setattr(capture, "MAX_BYTES", 8)
    elif case == "schema":
        value["schema"] = "unsupported"
    elif case == "value":
        row["values"][0][1] = "synthetic private text"
    elif case == "labels":
        row["metric"]["unexpected"] = "synthetic private text"
    elif case == "clock_type":
        row["values"][0][0] = False
    else:
        value["bindings"] = []
    path.write_text(json.dumps(value), encoding="utf-8")
    monkeypatch.setattr(lab.joblib, "load", lambda *a, **k: pytest.fail("Invalid input reached model load"))
    with pytest.raises(ValueError) as error:
        capture.analyze_saved_capture(path, root=root)
    assert "synthetic private text" not in str(error.value)


@pytest.fixture
def upload_client(saved_capture, monkeypatch):
    monkeypatch.delenv("CHAOSGEN_GATEWAY_SECRET", raising=False)
    def forbidden(*args, **kwargs):
        pytest.fail("Frozen capture touched settings, network or scenario execution")
    monkeypatch.setattr(telemetry, "load_settings", forbidden)
    monkeypatch.setattr(telemetry, "resolve_prometheus_url", forbidden)
    monkeypatch.setattr(telemetry, "resolve_loki_url", forbidden)
    monkeypatch.setattr(pipeline, "build_telemetry_collector", forbidden)
    monkeypatch.setattr(pipeline, "run_advisor_pipeline", forbidden)
    monkeypatch.setattr(report_store, "save_report", forbidden)
    app = FastAPI()
    app.include_router(telemetry.router)
    app.state.orchestrator = SimpleNamespace(pending_experiments=[],
        set_audit_context=lambda **k: None, _audit_emit=lambda *a, **k: None,
        run_ai_experiment=forbidden)
    app.state.mutating_lock = Lock()
    with TestClient(app) as client:
        yield client


def upload(client, value):
    return client.post("/v1/telemetry/analyze-capture?analysis_mode=frozen",
        content=json.dumps(value), headers={"Content-Type": "application/json",
            "X-Operator-Name": "synthetic", "X-Capture-Provenance": "synthetic-lab-aggregates"})


def test_upload_runs_the_saved_pipeline_without_settings_network_or_scenarios(saved_capture, upload_client):
    _, _, value, _ = saved_capture
    response = upload(upload_client, value)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["analysis_mode"] == "frozen"
    assert body["review_id"]
    assert "frozen_advisor_evidence" not in body["review"]
    assert body["candidate_details"]["stage"] == "review"
    assert body["review"]["frozen_analysis"] == body["candidate_details"]
    assert body["candidate_details"]["scoreable_rows"] == 56
    assert set(body["candidate_details"]["flag_counts"]) == pilot.DETECTORS
    assert body["generated_experiments_count"] == 0


@pytest.mark.parametrize("case,message", [
    ("missing", "approval missing"), ("approval", "was altered"),
    ("artifact", "was altered"), ("manifest", "was altered"),
    ("source", "source binding differs"), ("identity", "Telemetry identity differs"),
    ("sample_identity", "Telemetry identity differs"),
])
def test_upload_refusals_are_distinct_and_precede_deserialization(
    saved_capture, upload_client, monkeypatch, case, message
):
    root, _, value, _ = saved_capture
    if case == "missing":
        (root / pilot.APPROVAL_PATH).unlink()
    elif case == "approval":
        (root / pilot.APPROVAL_PATH).write_bytes(b"altered approval")
    elif case == "artifact":
        (root / "models" / pilot.BUNDLE_NAME / "bundle.joblib").write_bytes(b"altered bundle")
    elif case == "manifest":
        (root / "models" / pilot.BUNDLE_NAME / "manifest.json").write_bytes(b"{}")
    elif case == "source":
        value["source_provenance"] = "wrong source"
    elif case == "sample_identity":
        item = next(i for i in value["items"] if i["role"] == "resources")
        item["response"]["data"]["result"][0]["metric"]["id"] = "different cgroup"
    else:
        value["bindings"][lab.SERVICES[0]]["uid"] = "different pod"
    monkeypatch.setattr(lab.joblib, "load", lambda *a, **k: pytest.fail("Refusal deserialized bundle"))
    response = upload(upload_client, value)
    assert response.status_code == 422
    assert message in response.json()["detail"]


@pytest.mark.parametrize("kwargs", [{"source": "live"}, {"generate_scenarios": True}, {"model_path": "unowned.joblib"}])
def test_pipeline_refuses_unsupported_frozen_modes(kwargs):
    request = {"source": "export", "export_path": "unused.json", "analysis_mode": "frozen",
               "generate_scenarios": False, "prom_url": "", "loki_url": "", **kwargs}
    with pytest.raises(ValueError, match="Frozen pilot requires"):
        pipeline.run_gui_analysis_pipeline(pipeline.AnalysisRequest(**request))


@pytest.mark.parametrize("values", [[], [[1.] * 28] * 3, [[1.] * 28] * 4])
def test_clustering_skips_without_enough_distinct_pooled_flags(values):
    model = SimpleNamespace(center=np.zeros(28), denominator=np.ones(28))
    rows = [{"service": "synthetic", "cluster_id": None} for _ in values]
    result = capture.cluster_pooled_flags(values, rows, model)
    assert result["status"] == "skipped"
    assert result["flagged_rows"] == len(values)
    assert all(row["cluster_id"] is None for row in rows)


def test_kmeans_groups_only_supplied_flags_deterministically():
    model = SimpleNamespace(center=np.zeros(28), denominator=np.ones(28))
    values = [[v] * 28 for v in [-100, -99, 99, 100]]
    def run():
        rows = [{"service": "synthetic", "cluster_id": None} for _ in values]
        return capture.cluster_pooled_flags(values, rows, model), rows
    first, first_rows = run()
    second, second_rows = run()
    assert first == second and first_rows == second_rows
    assert first["status"] == "clustered"
    assert sum(g["rows"] for g in first["groups"]) == 4
    assert first_rows[0]["cluster_id"] == first_rows[1]["cluster_id"] == 0
    assert first_rows[2]["cluster_id"] == first_rows[3]["cluster_id"] == 1


@pytest.mark.parametrize(("mode", "requested", "status", "effective"), [
    ("fixed", 3, "clustered", 3),
    ("auto", 2, "clustered", 3),
    ("fixed", 4, "skipped", 4),
])
def test_frozen_grouping_honors_k_and_distinct_rows(mode, requested, status, effective):
    model = SimpleNamespace(center=np.zeros(28), denominator=np.ones(28))
    values = [[v] * 28 for v in [-10, -10, 0, 0, 10, 10]]
    rows = [{"service": "synthetic", "cluster_id": None} for _ in values]
    result = capture.cluster_pooled_flags(values, rows, model, clustering_mode=mode, n_clusters=requested)
    assert result["status"] == status
    assert result["config"]["n_clusters"] == effective
    assert len(result["groups"]) == (effective if status == "clustered" else 0)


def test_full_day_plus_support_fits_time_budget(saved_capture):
    _, _, value, _ = saved_capture
    value["analysis_end"] = value["analysis_start"] + 86400
    assert capture.capture_matrices(value)
