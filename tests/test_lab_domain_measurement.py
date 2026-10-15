"""Invented independent inventories, clock samples and response accounting."""
import copy
import hashlib
import json
import runpy
from pathlib import Path

import pytest

from chaosgen.ingestion import lab_domain_measurement as m
from chaosgen.ingestion import lab_domain_bundle as b


def fixture():
    start = 1792100000 * m.SECOND
    inventory = []
    for role in sorted(m.ROLES):
        labels = {"__name__": "invented_" + role, "job": "invented", "instance": "fixture:1"}
        if role == "buckets":
            labels["le"] = "1"
        kind = ("cumulative_counter" if role in {"count", "resource_raw"}
                else "histogram_bucket" if role == "buckets"
                else "delta_counter" if role in {"pipeline_refuse", "pipeline_export_failures"}
                else "gauge")
        inventory.append({"id": role, "role": role, "labels": labels,
                          "type": kind, "temporality": {"cumulative_counter": "cumulative",
                              "histogram_bucket": "cumulative", "delta_counter": "delta", "gauge": "instant"}[kind],
                          "clock_labels": {**labels, "__name__": "invented_clock_" + role},
                          "epoch_labels": {**labels, "__name__": "invented_epoch_" + role},
                          "clock_origin": "original_source_timestamp", "epoch_origin": "original_source_epoch",
                          "source_ref_sha256": "a" * 64})
    bucket = copy.deepcopy(next(x for x in inventory if x["role"] == "buckets"))
    bucket["id"] = "buckets-inf"
    for key in ("labels", "clock_labels", "epoch_labels"):
        bucket[key]["le"] = "+Inf"
    inventory.append(bucket)
    manifest = {"schema": "lab-domain-measurement-manifest/1", "provenance": "generated_synthetic_only",
                "run_id": "invented-run", "source_fingerprint": "invented-source",
                "window_start_us": start, "window_end_us": start + 120 * m.SECOND,
                "source_support_start_us": start - 660 * m.SECOND, "step_us": m.STEP,
                "witness": {"inventory_basis": "independent_instrumentation_and_named_objects",
                    **{key: "b" * 64 for key in ("inventory_sha256", "ownership_sha256", "instrumentation_sha256",
                                                "clock_review_sha256", "pipeline_filter_sha256")},
                    "observed_at_us": start - m.SECOND, "status_absence": "unknown",
                    "status_completeness_sha256": None}, "inventory": inventory,
                "budgets": {"max_requests": 128, "max_rows": 100_000, "max_bytes_per_response": 2**20,
                            "max_total_bytes": 128 * 2**20, "timeout_ms": 3000}}
    return manifest


def projection(manifest):
    plan = m.prepare(manifest)
    series = []
    for descriptor in manifest["inventory"]:
        samples = []
        for i, stamp in enumerate(range(manifest["window_start_us"], manifest["window_end_us"] + 1, m.STEP)):
            role = descriptor["role"]
            value = (stamp / m.SECOND if role in {"resource_clock", "count_sample_timestamp", "bucket_sample_timestamp"}
                     else 0 if role in {"pipeline_refuse", "pipeline_export_failures"}
                     else i + 10 if descriptor["type"] in {"cumulative_counter", "histogram_bucket"} else 1)
            samples.append({"observed_at_us": stamp, "source_at_us": stamp,
                            "epoch_us": manifest["window_start_us"] - m.SECOND, "value": value})
        series.append({"id": descriptor["id"], "samples": samples})
    return {"schema": "lab-domain-measurement-projection/1", "provenance": manifest["provenance"],
            "manifest_sha256": m.digest(manifest), "source_fingerprint": manifest["source_fingerprint"],
            "request_receipts": [{"request_id": req["id"], "rows": plan["samples_per_selector"], "bytes": 1024,
                                  "complete": True, "source_fingerprint": manifest["source_fingerprint"]}
                                 for req in plan["requests"]], "series": series}


def test_prepare_inventory_roles_match_capture_contract():
    assert m.ROLES == b.REQUIRED - {"pipeline_drop"}


def test_plan_is_bounded_exact_deterministic_and_never_dispatches():
    manifest = fixture()
    original = copy.deepcopy(manifest)
    plan = m.prepare(manifest)
    assert plan == m.prepare(manifest)
    assert manifest == original
    assert plan["samples_per_selector"] == 3
    assert plan["planned_rows"] == len(plan["requests"]) * 3
    assert plan["maximum_response_bytes"] == len(plan["requests"]) * 2**20
    assert {r["endpoint"] for r in plan["requests"]} == {"http://10.50.1.220:9090"}
    assert all(r["retries"] == 0 and r["redirects"] is False for r in plan["requests"])
    assert all(plan[key] is False for key in ("dispatch_implemented", "source_authenticated", "accepted_d1", "accepted_d2", "execution_authorized"))


def test_full_hour_has_61_inclusive_samples():
    manifest = fixture()
    manifest["window_end_us"] = manifest["window_start_us"] + 3600 * m.SECOND
    assert m.prepare(manifest)["samples_per_selector"] == 61


@pytest.mark.parametrize("field,value", [
    ("schema", "wrong"), ("provenance", "live"), ("run_id", "*"),
    ("source_fingerprint", ""), ("window_start_us", True), ("window_start_us", 1),
    ("window_start_us", 1792100000000001), ("window_end_us", 1792100000000000),
    ("window_end_us", 1792103601000000), ("step_us", 1), ("inventory", []), ("inventory", {}),
    ("source_support_start_us", 1792099339000000),
])
def test_invalid_manifest(field, value):
    manifest = fixture()
    manifest[field] = value
    with pytest.raises(ValueError):
        m.prepare(manifest)


@pytest.mark.parametrize("change", [
    lambda x: x.update(extra=True),
    lambda x: x["witness"].update(inventory_basis="surviving_response"),
    lambda x: x["witness"].update(inventory_sha256="unknown"),
    lambda x: x["witness"].update(observed_at_us=x["window_end_us"]),
    lambda x: x["witness"].update(status_absence="zero_with_completeness"),
    lambda x: x["witness"].update(status_completeness_sha256="a" * 64),
    lambda x: x["inventory"].pop(),
    lambda x: x["inventory"].pop(0),
    lambda x: x["inventory"].append(copy.deepcopy(x["inventory"][0])),
    lambda x: x["inventory"][0].update(type="delta_counter", temporality="delta"),
    lambda x: x["inventory"][0].update(clock_origin="prometheus_evaluation_timestamp"),
    lambda x: x["inventory"][0].update(epoch_origin="assumed"),
    lambda x: x["inventory"][0]["labels"].pop("instance"),
    lambda x: x["inventory"][0]["labels"].update(credential="forbidden"),
    lambda x: x["inventory"][0]["labels"].update(job=""),
    lambda x: x["inventory"][0]["labels"].update(job="a\n"),
    lambda x: x["inventory"][0]["labels"].update(__name__="bad{}"),
    lambda x: x["inventory"][0].update(clock_labels=copy.deepcopy(x["inventory"][0]["labels"])),
    lambda x: next(i for i in x["inventory"] if i["role"] == "buckets")["labels"].update(le="NaN"),
    lambda x: next(i for i in x["inventory"] if i["role"] == "buckets")["labels"].update(le="0"),
    lambda x: next(i for i in x["inventory"] if i["role"] == "buckets")["labels"].update(le="+Inf"),
    lambda x: x["budgets"].update(max_requests=1),
    lambda x: x["budgets"].update(max_rows=1),
    lambda x: x["budgets"].update(max_total_bytes=1),
    lambda x: x["budgets"].update(timeout_ms=10001),
    lambda x: x["budgets"].update(timeout_ms=True),
])
def test_inventory_witness_and_budget_denials(change):
    manifest = fixture()
    change(manifest)
    with pytest.raises(ValueError):
        m.prepare(manifest)


def test_status_absence_needs_pinned_independent_completeness():
    manifest = fixture()
    manifest["witness"].update(status_absence="zero_with_completeness", status_completeness_sha256="c" * 64)
    assert m.prepare(manifest)["accepted_d2"] is False


def test_json_escape_cannot_add_promql_operator():
    expression = m.selector({"__name__": "metric", "job": 'x"} or up{a="', "instance": "fixture:1"})
    assert 'job="x\\\"} or up{a=\\\""' in expression


@pytest.mark.parametrize("provenance", ["generated_synthetic_only", "operator_supplied_sanitized"])
def test_clean_review_requires_human_acceptance(provenance):
    manifest = fixture()
    manifest["provenance"] = provenance
    data = projection(manifest)
    before = copy.deepcopy(data)
    report = m.review(manifest, data)
    assert data == before
    assert report["status"] == "REVIEW_REQUIRED"
    assert report["reasons"] == []
    assert all(report[key] is False for key in ("source_authenticated", "accepted_d1", "accepted_d2", "bounds_selected", "clean", "execution_authorized"))
    assert report["series"]["resource_raw"]["gap_us"] == {"count": 2, "min": m.STEP, "p95": m.STEP, "max": m.STEP}


@pytest.mark.parametrize("change,reason", [
    (lambda x: x["request_receipts"][0].update(complete=False), "partial_response"),
    (lambda x: x["request_receipts"][0].update(rows=2), "partial_response"),
    (lambda x: x["request_receipts"][0].update(source_fingerprint="other"), "source_drift"),
    (lambda x: x["series"].pop(), "missing_slots"),
    (lambda x: x["series"][0]["samples"].pop(1), "missing_predecessor"),
    (lambda x: x["series"][0]["samples"][1].update(value=None), "missing_value_clock_epoch"),
    (lambda x: x["series"][0]["samples"][1].update(source_at_us=True), "invalid_value_clock_epoch"),
    (lambda x: x["series"][0]["samples"][1].update(epoch_us=-1), "invalid_value_clock_epoch"),
    (lambda x: x["series"][0]["samples"][1].update(source_at_us=x["series"][0]["samples"][1]["observed_at_us"] + 1), "future_clock"),
    (lambda x: x["series"][0]["samples"][0].update(source_at_us=x["series"][0]["samples"][0]["observed_at_us"] - 661 * m.SECOND, epoch_us=0), "source_before_support"),
    (lambda x: x["series"][0]["samples"][1].update(source_at_us=x["series"][0]["samples"][0]["source_at_us"]), "nonincreasing_source_clock"),
    (lambda x: x["series"][0]["samples"][1].update(epoch_us=x["series"][0]["samples"][0]["epoch_us"] - 1), "epoch_changed"),
    (lambda x: next(i for i in x["series"] if i["id"] == "count")["samples"][1].update(value=0), "counter_reset"),
    (lambda x: next(i for i in x["series"] if i["id"] == "count")["samples"][1].update(value=-1), "negative_counter"),
    (lambda x: next(i for i in x["series"] if i["id"] == "pipeline_up")["samples"][1].update(value=0), "pipeline_unhealthy"),
    (lambda x: next(i for i in x["series"] if i["id"] == "pipeline_refuse")["samples"][1].update(value=1), "pipeline_unhealthy"),
    (lambda x: next(i for i in x["series"] if i["id"] == "resource_clock")["samples"][1].update(value=1), "original_clock_mismatch"),
])
def test_observation_failure_receipts(change, reason):
    manifest = fixture()
    data = projection(manifest)
    change(data)
    report = m.review(manifest, data)
    assert report["status"] == "BLOCKED"
    assert reason in report["reasons"]


@pytest.mark.parametrize("change", [
    lambda x: x.update(extra=True),
    lambda x: x.update(manifest_sha256="f" * 64),
    lambda x: x.update(source_fingerprint="other"),
    lambda x: x.update(provenance="operator_supplied_sanitized"),
    lambda x: x["request_receipts"].pop(),
    lambda x: x["request_receipts"][0].update(request_id="f" * 64),
    lambda x: x["request_receipts"].__setitem__(0, copy.deepcopy(x["request_receipts"][1])),
    lambda x: x["request_receipts"][0].update(bytes=2**20 + 1),
    lambda x: x["request_receipts"][0].update(complete=1),
    lambda x: x["series"][0].update(id="unknown"),
    lambda x: x["series"].__setitem__(0, copy.deepcopy(x["series"][1])),
    lambda x: x["series"][0]["samples"].__setitem__(0, copy.deepcopy(x["series"][0]["samples"][1])),
    lambda x: x["series"][0]["samples"][0].update(observed_at_us=x["series"][0]["samples"][0]["observed_at_us"] + 1),
    lambda x: x["series"][0]["samples"].append(copy.deepcopy(x["series"][0]["samples"][0])),
    lambda x: x["series"][0].update(samples={}),
])
def test_projection_schema_and_binding_denials(change):
    manifest = fixture()
    data = projection(manifest)
    change(data)
    with pytest.raises(ValueError):
        m.review(manifest, data)


def test_empty_distribution_and_nearest_rank_p95():
    assert m.distribution([]) == {"count": 0, "min": None, "p95": None, "max": None}
    assert m.distribution(list(range(1, 21)))["p95"] == 19


def test_clock_age_within_preregistered_support_is_measured_not_rejected():
    manifest = fixture()
    data = projection(manifest)
    for series in data["series"]:
        for sample in series["samples"]:
            sample["source_at_us"] -= 20 * m.SECOND
            sample["epoch_us"] = manifest["source_support_start_us"]
            if series["id"] in {"resource_clock", "count_sample_timestamp", "bucket_sample_timestamp"}:
                sample["value"] = sample["source_at_us"] / m.SECOND
    report = m.review(manifest, data)
    assert report["status"] == "REVIEW_REQUIRED"
    assert report["series"]["resource_raw"]["age_us"]["max"] == 20 * m.SECOND


@pytest.mark.parametrize("payload", [b'{"a":1,"a":2}', b'{"a":NaN}', b'{"a":Infinity}', b'\xff', b'{' ])
def test_pinned_json_denials(payload):
    with pytest.raises(ValueError):
        m.pinned_json(payload, hashlib.sha256(payload).hexdigest())


def test_pinned_json_uses_exact_bytes():
    payload = json.dumps(fixture()).encode()
    assert m.pinned_json(payload, hashlib.sha256(payload).hexdigest()) == fixture()
    with pytest.raises(ValueError):
        m.pinned_json(payload + b' ', hashlib.sha256(payload).hexdigest())
    with pytest.raises(ValueError):
        m.pinned_json(b' ' * (m.MAX_BYTES + 1), 'a' * 64)


def cli():
    return runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/review_lab_domain_measurement.py"))


def write_pin(path, value):
    payload = m.canonical(value)
    path.write_bytes(payload)
    return hashlib.sha256(payload).hexdigest()


def test_cli_plan_and_review_sanitized_generated_files(tmp_path, capsys):
    command = cli()["main"]
    manifest = fixture()
    source = tmp_path / "measurement-manifest.json"
    pin = write_pin(source, manifest)
    args = ["--manifest", str(source), "--manifest-sha256", pin]
    assert command(args) == 0
    assert json.loads(capsys.readouterr().out)["dispatch_implemented"] is False
    projected = tmp_path / "measurement-projection.json"
    projected_pin = write_pin(projected, projection(manifest))
    review_args = args + ["--projection", str(projected), "--projection-sha256", projected_pin]
    assert command(review_args) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "REVIEW_REQUIRED"
    data = projection(manifest)
    data["request_receipts"][0]["complete"] = False
    review_args[-1] = write_pin(projected, data)
    assert command(review_args) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "BLOCKED"


@pytest.mark.parametrize("failure", ["hash", "suffix", "protected", "missing", "schema"])
def test_cli_refuses_bad_files_without_echoing_data(tmp_path, capsys, failure):
    source = tmp_path / "measurement.json"
    value = fixture()
    if failure == "schema":
        value["private-note"] = "do-not-echo"
    pin = write_pin(source, value)
    if failure == "hash":
        pin = "f" * 64
    elif failure == "suffix":
        source = source.with_suffix(".env")
    elif failure == "protected":
        source = tmp_path / "secrets" / "input.json"
    elif failure == "missing":
        source = tmp_path / "absent.json"
    assert cli()["main"](["--manifest", str(source), "--manifest-sha256", pin]) == 2
    output = capsys.readouterr().out
    assert "do-not-echo" not in output
    assert json.loads(output)["reason"] == "invalid_or_unavailable_pinned_input"


def test_cli_requires_projection_pair(tmp_path, capsys):
    with pytest.raises(SystemExit) as caught:
        cli()["main"](["--manifest", str(tmp_path / "x.json"), "--manifest-sha256", "a" * 64,
                       "--projection-sha256", "b" * 64])
    assert caught.value.code == 2
