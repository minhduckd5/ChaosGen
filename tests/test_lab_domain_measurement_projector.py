"""Saved raw numeric responses below are fabricated, not read from a source."""
import base64
import copy
import hashlib
import json
from decimal import Decimal

import pytest

from chaosgen.ingestion import lab_domain_measurement as m
from tests.test_lab_domain_measurement import fixture, projection, cli, write_pin


def capture_fixture(manifest):
    plan = m.prepare(manifest)
    numeric = projection(manifest)
    series = {item["id"]: item["samples"] for item in numeric["series"]}
    sources = {}
    for descriptor in manifest["inventory"]:
        for field, column in (("labels", "value"), ("clock_labels", "source_at_us"), ("epoch_labels", "epoch_us")):
            values = [[sample["observed_at_us"] // m.SECOND,
                       str(Decimal(sample[column]) / m.SECOND) if column != "value" else str(sample[column])]
                      for sample in series[descriptor["id"]]]
            sources[m.selector(descriptor[field])] = {"metric": copy.deepcopy(descriptor[field]), "values": values}
    capture = {"schema": "lab-domain-measurement-capture/1", "provenance": manifest["provenance"],
               "manifest_sha256": plan["manifest_sha256"], "request_plan_sha256": m.digest(plan),
               "source_fingerprint": manifest["source_fingerprint"], "responses": []}
    for request in plan["requests"]:
        payload = m.canonical({"status": "success", "data": {"resultType": "matrix", "result": [sources[request["params"]["query"]]]}})
        capture["responses"].append({"request_id": request["id"], "status_code": 200,
                                     "body_base64": base64.b64encode(payload).decode("ascii"),
                                     "source_fingerprint": manifest["source_fingerprint"]})
    return capture


def edit_body(capture, change):
    response = capture["responses"][0]
    body = json.loads(base64.b64decode(response["body_base64"]))
    change(body)
    response["body_base64"] = base64.b64encode(m.canonical(body)).decode("ascii")


def test_projection_is_derived_deterministically_from_saved_bytes():
    manifest = fixture()
    capture = capture_fixture(manifest)
    original = copy.deepcopy(capture)
    result = m.project(manifest, capture)
    assert capture == original
    assert result == m.project(manifest, capture)
    assert result["status"] == "REVIEW_REQUIRED"
    assert len(result["body_receipts"]) == 48
    assert sum(item["derived_rows"] for item in result["body_receipts"]) == 144
    assert sum(item["derived_bytes"] for item in result["body_receipts"]) == sum(len(base64.b64decode(item["body_base64"])) for item in capture["responses"])
    assert {item["id"]: item["samples"] for item in result["projection"]["series"]} == {item["id"]: item["samples"] for item in projection(manifest)["series"]}
    assert result["review"]["reasons"] == []
    assert all(result[key] is False for key in ("source_authenticated", "accepted_d1", "accepted_d2", "execution_authorized"))


@pytest.mark.parametrize("change,reason", [
    (lambda x: x["responses"].pop(), "partial_response"),
    (lambda x: x["responses"][0].update(status_code=503, body_base64=base64.b64encode(b'invented failure detail').decode()), "partial_response"),
    (lambda x: x["responses"][0].update(source_fingerprint="drifted"), "source_drift"),
    (lambda x: edit_body(x, lambda b: b.update(warnings=["invented partial warning"])), "partial_response"),
    (lambda x: edit_body(x, lambda b: b["data"]["result"][0]["values"].pop()), "partial_response"),
    (lambda x: edit_body(x, lambda b: b["data"].update(result=[])), "missing_value_clock_epoch"),
    (lambda x: edit_body(x, lambda b: (b.clear(), b.update(status="error", errorType="timeout", error="invented failure detail"))), "partial_response"),
])
def test_failure_receipts_are_derived_without_echoing_raw_errors(change, reason):
    manifest = fixture()
    capture = capture_fixture(manifest)
    change(capture)
    result = m.project(manifest, capture)
    assert result["status"] == "BLOCKED"
    assert reason in result["review"]["reasons"]
    assert "invented failure detail" not in m.canonical(result).decode()
    assert "invented partial warning" not in m.canonical(result).decode()


@pytest.mark.parametrize("change", [
    lambda x: x.update(extra=True),
    lambda x: x.update(manifest_sha256="f" * 64),
    lambda x: x.update(request_plan_sha256="f" * 64),
    lambda x: x.update(source_fingerprint="other"),
    lambda x: x.update(provenance="operator_supplied_sanitized"),
    lambda x: x.update(responses={}),
    lambda x: x["responses"][0].update(request_id="f" * 64),
    lambda x: x["responses"].__setitem__(0, copy.deepcopy(x["responses"][1])),
    lambda x: x["responses"][0].update(rows=3),
    lambda x: x["responses"][0].update(status_code=True),
    lambda x: x["responses"][0].update(body_base64="not base64!"),
    lambda x: x["responses"][0].update(body_base64="a" * (2**21)),
    lambda x: edit_body(x, lambda b: b.update(extra=True)),
    lambda x: edit_body(x, lambda b: b.update(status="ambiguous")),
    lambda x: edit_body(x, lambda b: b.update(error="ambiguous")),
    lambda x: edit_body(x, lambda b: b.update(warnings="partial")),
    lambda x: edit_body(x, lambda b: b["data"].update(resultType="vector")),
    lambda x: edit_body(x, lambda b: b["data"]["result"].append(copy.deepcopy(b["data"]["result"][0]))),
    lambda x: edit_body(x, lambda b: b["data"]["result"][0]["metric"].update(job="other")),
    lambda x: edit_body(x, lambda b: b["data"]["result"][0]["values"].__setitem__(1, copy.deepcopy(b["data"]["result"][0]["values"][0]))),
    lambda x: edit_body(x, lambda b: b["data"]["result"][0]["values"][0].__setitem__(0, "1792100000")),
    lambda x: edit_body(x, lambda b: b["data"]["result"][0]["values"][0].__setitem__(1, "NaN")),
    lambda x: edit_body(x, lambda b: b["data"]["result"][0]["values"][0].__setitem__(1, "9007199254740993")),
    lambda x: edit_body(x, lambda b: b["data"]["result"][0]["values"][0].__setitem__(1, "1e-9999")),
    lambda x: edit_body(x, lambda b: b["data"]["result"][0]["values"][0].__setitem__(1, "1_0")),
    lambda x: edit_body(x, lambda b: b["data"]["result"][0]["values"][0].pop()),
])
def test_closed_raw_response_and_binding_denials(change):
    manifest = fixture()
    capture = capture_fixture(manifest)
    change(capture)
    with pytest.raises(ValueError):
        m.project(manifest, capture)


@pytest.mark.parametrize("payload", [b'{"status":"success","status":"error"}', b'{"value":NaN}'])
def test_raw_duplicate_keys_and_nonfinite_json_fail(payload):
    manifest = fixture()
    capture = capture_fixture(manifest)
    capture["responses"][0]["body_base64"] = base64.b64encode(payload).decode()
    with pytest.raises(ValueError):
        m.project(manifest, capture)


def test_raw_decimal_exponent_overflow_is_a_bounded_input_failure():
    payload = b'{"value":1e99999999999999999999999}'
    with pytest.raises(ValueError):
        m.pinned_json(payload, hashlib.sha256(payload).hexdigest(), decimal_numbers=True)


@pytest.mark.parametrize("value", [True, 1.1, "NaN", "Infinity", "1_0", "1e-999999999", "1.000000000000000000000001", "9007199254.740993"])
def test_exact_timestamp_conversion_rejects_rounding(value):
    with pytest.raises(ValueError):
        m.seconds_us(value)


@pytest.mark.parametrize("value,expected", [("0", 0), ("0.000001", 1), ("1792100000.123456", 1792100000123456), (Decimal("1.25"), 1250000), ("9007199254.740992", 2**53)])
def test_exact_timestamp_conversion(value, expected):
    assert m.seconds_us(value) == expected


def test_cli_capture_pipeline_and_exclusive_inputs(tmp_path, capsys):
    command = cli()["main"]
    manifest = fixture()
    capture = capture_fixture(manifest)
    manifest_path, capture_path = tmp_path / "manifest.json", tmp_path / "capture.json"
    args = ["--manifest", str(manifest_path), "--manifest-sha256", write_pin(manifest_path, manifest),
            "--capture", str(capture_path), "--capture-sha256", write_pin(capture_path, capture)]
    assert command(args) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "REVIEW_REQUIRED"
    with pytest.raises(SystemExit):
        command(args + ["--projection", str(capture_path), "--projection-sha256", "b" * 64])
    with pytest.raises(SystemExit):
        command(args[:-2])
