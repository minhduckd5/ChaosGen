"""NAR contracts use fabricated metadata, counters, clocks and epochs only."""

import copy
import math

import pytest

from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ingestion import lab_domain_contract as c
from chaosgen.ingestion import lab_domain_observer as o
from chaosgen.ingestion import lab_domain_runner as r
from chaosgen.ml import lab_domain_quality as q
from chaosgen.ml.lab_domain_window import build_features
from tests.test_lab_domain_observer import fixture as observer_fixture, rebind
from tests.test_lab_domain_window import fixture_response


def nar_fixture(tmp_path):
    docs, raw, primary, backup = observer_fixture(tmp_path)
    registration = docs["registration"]
    registration["queries"] = [query for query in registration["queries"] if query["role"] != "pipeline_drop"]
    for query in registration["queries"]:
        if query["role"] in {"quality_clock", "quality_epoch"}:
            query["allowed_labels"] += ["source_role", "source_key"]
    docs["catalogue"]["queries"] = copy.deepcopy(registration["queries"])
    docs["catalogue"]["semantics"] = [item for item in docs["catalogue"]["semantics"] if item["role"] != "pipeline_drop"]
    inventory = {}
    for query in registration["queries"]:
        role = query["role"]
        if role in {"quality_clock", "quality_epoch"}:
            continue
        descriptors = []
        request = {"role": role, "start": registration["support_start"] + 300, "end": registration["support_end"] - 60}
        for index, series in enumerate(fixture_response(request)["data"]["result"]):
            labels = series["metric"]
            metric = labels.get("source_metric", "")
            kind = ("cumulative_counter" if role == "count" or (role == "resource_raw" and metric != "container_memory_working_set_bytes")
                    else "histogram_bucket" if role == "buckets"
                    else "delta_counter" if role in {"pipeline_refuse", "pipeline_export_failures"}
                    else "gauge")
            descriptors.append({"labels": copy.deepcopy(labels), "type": kind,
                                "temporality": {"cumulative_counter": "cumulative", "histogram_bucket": "cumulative", "delta_counter": "delta", "gauge": "instant"}[kind],
                                "clock_labels": {"source_role": role, "source_key": str(index)},
                                "epoch_labels": {"source_role": role, "source_key": str(index)}})
        inventory[role] = descriptors
    profile = {
        "schema": "lab-domain-pipeline-drop/2", "mode": "configured_metric_filtering_absence",
        "status": "verified", "provenance": "synthetic_fixture", "definition_sha256": c.DEFINITION,
        "owner_acceptance_sha256": c.ACCEPTANCE, "source_review_sha256": c.SOURCE_REVIEW,
        "official_revisions": {"contrib": "v0.111.0", "core": "v0.111.0"}, "collector_version": "0.111.0",
        "collector_image_digest": "sha256:" + "e" * 64, "effective_config_sha256": "a" * 64,
        "pipeline_identity": {"signal": "metrics", "receiver": "otlp", "source_fingerprint": "source", "labels": {"job": "native-metrics"}},
        "processors": [{"id": kind, "type": kind, "version": "0.111.0"} for kind in ("memory_limiter", "resource", "batch")],
        "resolution_coverage": {"effective_configuration": True, "includes": True, "environment_resolution": True},
        "approval": {"provenance": "synthetic_fixture", "owner_confirmed": True, "reference_sha256": "c" * 64, "approved_at": registration["approved_at"], "expires_at": registration["support_end"] + 1000},
        "temporal_scope": "before_after_only",
    }
    registration["source_contract"] = {"schema": "lab-domain-source-contract/2", "pipeline_drop": profile,
                                       "quality_policy": {"schema": "lab-domain-quality-policy/1", "provenance": "synthetic_fixture", "inventory": inventory,
                                                          "maximum_source_age_seconds": 20, "minimum_source_gap_seconds": 40, "maximum_source_gap_seconds": 90,
                                                          "maximum_rolling_support_seconds": 420, "type_review_sha256": "d" * 64}}
    rebind(docs)
    return docs, raw, primary, backup


def items_for(registration):
    items = []
    for request in b.plan_requests(registration):
        role = request["role"]
        if role in {"quality_clock", "quality_epoch"}:
            result = []
            for descriptors in registration["source_contract"]["quality_policy"]["inventory"].values():
                for descriptor in descriptors:
                    result.append({"metric": descriptor["clock_labels" if role == "quality_clock" else "epoch_labels"],
                                   "values": [[stamp, str(stamp - 10 if role == "quality_clock" else registration["approved_at"] - 1000)]
                                              for stamp in range(request["start"], request["end"] + 1, 60)]})
            response = {"status": "success", "data": {"resultType": "matrix", "result": result}}
        else:
            response = fixture_response(request)
        items.append({"request": request, "response": response})
    return items


def observed(docs, raw, primary, backup, phase, *, previous=None):
    docs = copy.deepcopy(docs)
    docs["approval"]["phase"] = phase
    docs["approval"]["output_roots"] = {"primary": str(primary.resolve()), "backup": str(backup.resolve())}
    requests = [o.request_for(entry, "default", docs["registration"]) for entry in docs["plan"]["reads"]]
    ticks = iter(docs["registration"]["support_end"] + (10 if phase == "before" else 30) + index * 0.001 for index in range(200))

    def acquire(request, **limits):
        return copy.deepcopy(raw[docs["plan"]["reads"][requests.index(request)]["name"]])

    return o.observe_fixture(**docs, hashes=rebind(docs), primary=primary, backup=backup, transport=acquire,
                             phase=phase, earliest=docs["registration"]["support_end"], latest=docs["registration"]["support_end"] + 100,
                             clock=lambda: next(ticks), monotonic=lambda: 0, previous=previous)


def test_nar01_typed_profile_no_numeric_drop_and_real_context_denied(tmp_path):
    docs, _, _, _ = nar_fixture(tmp_path)
    registration = docs["registration"]
    b.validate_registration(registration, b.digest(registration))
    assert "pipeline_drop" not in {x["role"] for x in b.plan_requests(registration)}
    assert "pipeline_drop" in b.REQUIRED
    with pytest.raises(PermissionError, match="staged"):
        b.collect_bundle(registration, b.digest(registration), lambda r: pytest.fail("dispatch"), lambda: {}, tmp_path / "p", tmp_path / "d")
    registration["context"] = "read_only_demo"
    with pytest.raises(PermissionError, match="live"):
        c.validate_profile(registration)


@pytest.mark.parametrize("change", [
    lambda p: p.update(status="unknown"), lambda p: p.update(mode="trace_drop"),
    lambda p: p.update(collector_version="0.112.0"), lambda p: p.update(collector_image_digest="tag:0.111.0"),
    lambda p: p["approval"].update(owner_confirmed=False), lambda p: p["approval"].update(expires_at=0),
    lambda p: p["resolution_coverage"].update(environment_resolution=False),
    lambda p: p["processors"].reverse(), lambda p: p.update(temporal_scope="entire_interval_loss_free"),
    lambda p: p.update(definition_sha256="f" * 64), lambda p: p.update(scalar=0),
])
def test_nar01_unknown_signature_version_scope_or_scalar_denied(tmp_path, change):
    docs, _, _, _ = nar_fixture(tmp_path)
    registration = docs["registration"]
    change(registration["source_contract"]["pipeline_drop"])
    with pytest.raises((ValueError, PermissionError)):
        b.validate_registration(registration, b.digest(registration))


def test_typed_capture_seal_load_and_quality_gate_share_contract(tmp_path):
    docs, raw, _, _ = nar_fixture(tmp_path)
    registration = docs["registration"]
    before = observed(docs, raw, tmp_path / "bp", tmp_path / "bd", "before")
    after = observed(docs, raw, tmp_path / "ap", tmp_path / "ad", "after", previous=before)
    primary, backup = tmp_path / "capture-p", tmp_path / "capture-d"
    from tests.test_lab_domain_runner import inputs
    _, _, approval, _ = inputs(primary, backup)
    approval.update(registration_sha256=b.digest(registration), catalogue_sha256=b.digest(docs["catalogue"]))
    hashes = {"registration": b.digest(registration), "catalogue": b.digest(docs["catalogue"]), "approval": b.digest(approval)}
    responses = {b.digest(item["request"]): item["response"] for item in items_for(registration)}
    with pytest.raises(ValueError, match="before"):
        r.capture(registration, docs["catalogue"], approval, hashes, before["observation"], primary, backup,
                  transport=lambda request: pytest.fail("dispatch"), now=lambda: registration["support_end"] + 20)
    ref = r.capture(registration, docs["catalogue"], approval, hashes, before["observation"], primary, backup,
                    observer_before=before, transport=lambda request: responses[b.digest(request)], now=lambda: registration["support_end"] + 20)
    with pytest.raises(ValueError, match="after"):
        r.seal(primary, backup, ref["sha256"], after["observation"], now=lambda: registration["support_end"] + 40)
    manifest = r.seal(primary, backup, ref["sha256"], after["observation"], observer_after=after, now=lambda: registration["support_end"] + 40)
    loaded, items = b.load_bundle(primary, backup, manifest["sha256"])
    typed = c.validate_pair(loaded, before["observation"], after["observation"], before, after, now=registration["support_end"] + 40)
    assert typed["end_to_end_loss_free"] is False
    frame, _ = build_features(loaded, items, typed_evidence=typed)
    verdict = q.evaluate(loaded, items)
    qualified = q.qualify_features(frame, verdict)
    assert qualified.iloc[-1].data_quality_eligible
    assert qualified.iloc[0].data_quality_label == "UNKNOWN"
    with pytest.raises(ValueError, match="typed"):
        build_features(loaded, items)


def test_typed_fixture_cli_hash_bound_observer_roundtrip(tmp_path, monkeypatch):
    from scripts.run_lab_domain_collector import main
    from tests.test_lab_domain_runner import inputs

    docs, raw, _, _ = nar_fixture(tmp_path)
    registration = docs["registration"]
    before = observed(docs, raw, tmp_path / "bp", tmp_path / "bd", "before")
    after = observed(docs, raw, tmp_path / "ap", tmp_path / "ad", "after", previous=before)
    primary, backup = tmp_path / "capture-p", tmp_path / "capture-d"
    _, _, approval, _ = inputs(primary, backup)
    approval.update(registration_sha256=b.digest(registration), catalogue_sha256=b.digest(docs["catalogue"]))
    responses = {"schema": "lab-domain-fixture-responses/1", "provenance": "synthetic_fixture",
                 "responses": {b.digest(item["request"]): item["response"] for item in items_for(registration)}}

    def flags(name, document):
        path = tmp_path / (name + ".json")
        path.write_bytes(b.canonical(document))
        return ["--" + name, str(path), "--" + name + "-sha256", b.digest(document)]

    roots = ["--primary", str(primary), "--backup", str(backup)]
    monkeypatch.setattr(r.time, "time", lambda: registration["support_end"] + 20)
    assert main(["fixture", *roots, *flags("registration", registration), *flags("catalogue", docs["catalogue"]),
                 *flags("approval", approval), *flags("before", before["observation"]),
                 *flags("observer-before", before), *flags("fixture-responses", responses)]) == 0
    capture_hash = b.file_digest(primary / "capture-index.json")
    monkeypatch.setattr(r.time, "time", lambda: registration["support_end"] + 40)
    assert main(["seal", *roots, "--capture-sha256", capture_hash,
                 *flags("after", after["observation"]), *flags("observer-after", after)]) == 0
    manifest_hash = b.file_digest(primary / "manifest.json")
    loaded, _ = b.load_bundle(primary, backup, manifest_hash)
    assert loaded["source_contract"] == registration["source_contract"]


def test_nar02_stale_clock_increasing_counter_and_stale_gauge(tmp_path):
    docs, _, _, _ = nar_fixture(tmp_path)
    registration = docs["registration"]
    items = items_for(registration)
    for item in items:
        if item["request"]["role"] == "quality_clock":
            for series in item["response"]["data"]["result"]:
                for point in series["values"]:
                    point[1] = str(float(point[1]) - 90)
    verdict = q.evaluate(registration, items)
    assert not any(verdict["qualified"].values())
    assert any("NAR-02:source_age" in reason for values in verdict["raw_reasons"].values() for reason in values)


@pytest.mark.parametrize("role", ["buckets", "count", "resource_raw", "pipeline_up"])
def test_nar03_missing_entire_window_never_redefines_expected_inventory(tmp_path, role):
    docs, _, _, _ = nar_fixture(tmp_path)
    items = items_for(docs["registration"])
    for item in items:
        if item["request"]["role"] == role:
            item["response"]["data"]["result"].pop()
    verdict = q.evaluate(docs["registration"], items)
    assert not any(verdict["qualified"].values())
    assert all("NAR-03:inventory:" + role in reasons for reasons in verdict["raw_reasons"].values())


@pytest.mark.parametrize("mode", ["offset", "nonmonotonic"])
def test_nar04_raw_histogram_integrity_independent_of_matching_deltas(tmp_path, mode):
    docs, _, _, _ = nar_fixture(tmp_path)
    items = items_for(docs["registration"])
    for item in items:
        if item["request"]["role"] == "buckets":
            for series in item["response"]["data"]["result"]:
                if series["metric"]["le"] == ("+Inf" if mode == "offset" else "1"):
                    for point in series["values"]:
                        point[1] = str(float(point[1]) + 10)
    verdict = q.evaluate(docs["registration"], items)
    reason = "NAR-04:raw_inf_count_mismatch" if mode == "offset" else "NAR-04:raw_bucket_nonmonotonic"
    assert all(reason in values for values in verdict["raw_reasons"].values())


def test_nar05_invalid_raw_masks_entire_rolling_support_without_changing_arithmetic(tmp_path):
    docs, _, _, _ = nar_fixture(tmp_path)
    items = items_for(docs["registration"])
    damaged = None
    for item in items:
        if item["request"]["role"] == "count":
            points = item["response"]["data"]["result"][0]["values"]
            damaged = round(points[9][0] * 1000)
            points[9][1] = "NaN"
    verdict = q.evaluate(docs["registration"], items)
    assert damaged is not None
    assert not any(verdict["qualified"][slot] for slot in verdict["qualified"] if damaged <= slot <= damaged + 360000)
    assert verdict["qualified"][damaged - 60000]


def test_nar05_zero_traffic_bin_does_not_become_partial_valid_statistics(tmp_path):
    docs, _, _, _ = nar_fixture(tmp_path)
    items = items_for(docs["registration"])
    damaged = None
    for item in items:
        if item["request"]["role"] in {"count", "buckets"}:
            for series in item["response"]["data"]["result"]:
                values = series["values"]
                values[9][1] = values[8][1]
                damaged = round(values[9][0] * 1000)
    verdict = q.evaluate(docs["registration"], items)
    assert "NAR-05:raw_invalid:frontend" in verdict["raw_reasons"][damaged]
    assert not verdict["qualified"][damaged + 60000]
    assert not verdict["data_valid"]


@pytest.mark.parametrize("mode", ["missing_epoch", "epoch_restart", "expiration_return", "source_gap", "collapsed_labels"])
def test_nar06_07_pipeline_coverage_restart_and_return(tmp_path, mode):
    docs, _, _, _ = nar_fixture(tmp_path)
    items = items_for(docs["registration"])
    for item in items:
        role = item["request"]["role"]
        if mode == "collapsed_labels" and role == "pipeline_refuse":
            item["response"]["data"]["result"][0]["metric"] = {}
        if role == ("quality_clock" if mode == "source_gap" else "quality_epoch"):
            series = item["response"]["data"]["result"][0]
            if mode == "missing_epoch":
                item["response"]["data"]["result"].pop()
            elif mode == "epoch_restart":
                for point in series["values"][7:]:
                    point[1] = str(float(point[1]) + 1)
            elif mode == "expiration_return":
                series["values"].pop(7)
            elif mode == "source_gap":
                series["values"][7][1] = str(float(series["values"][7][1]) - 30)
    verdict = q.evaluate(docs["registration"], items)
    expected = {"missing_epoch": "NAR-06:clock_epoch_inventory",
                "epoch_restart": "NAR-07:epoch_changed",
                "expiration_return": "NAR-02:missing_nonfinite",
                "source_gap": "NAR-02:source_gap",
                "collapsed_labels": "NAR-03:inventory:pipeline_refuse"}[mode]
    assert any(expected in reason for values in verdict["raw_reasons"].values() for reason in values)


@pytest.mark.parametrize("field,value", [("type", "exponential_histogram"), ("temporality", "delta"), ("type", "gauge")])
def test_nar08a_unsupported_type_temporality_requires_independent_review(tmp_path, field, value):
    docs, _, _, _ = nar_fixture(tmp_path)
    docs["registration"]["source_contract"]["quality_policy"]["inventory"]["count"][0][field] = value
    with pytest.raises(ValueError, match="type|temporality"):
        q.evaluate(docs["registration"], items_for(docs["registration"]))


def test_nar08b_limit_is_explicit_and_no_rerun_cause_is_inferred(tmp_path):
    docs, _, _, _ = nar_fixture(tmp_path)
    verdict = q.evaluate(docs["registration"], items_for(docs["registration"]))
    assert "undetectable" in verdict["residual_limitation"]
    assert verdict["independent_failure_cause"] == "not_established"
