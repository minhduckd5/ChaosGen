"""Newly fabricated serialized estimators; never fit/load owner artifacts."""

import hashlib
import importlib.metadata
import io
import json
import platform
import sys

import joblib
import numpy as np
import pandas as pd
import pytest

from chaosgen.evaluation import lab_domain_demo as d
from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ml import lab_domain_frozen_demo as f
from tests.test_lab_domain_backend import Detector, fixture_data
from tests.test_lab_domain_demo_consumer import approval_for, bundle


def artifacts(root, frame=None, mutate=None):
    root.mkdir(parents=True)
    if frame is None:
        frame = fixture_data()[0]
    groups, entries = {}, {}
    for index, entity in enumerate(sorted(set(frame.entity))):
        name = "group" + str(index)
        groups[name] = {"entities": [entity], "required_input_columns": ["cpu__mean"],
                        "required_missing_masks": ["cpu__mean__missing"], "ml_columns": ["cpu__mean"]}
        for _, row in frame[frame.entity == entity].iterrows():
            key = json.dumps([str(row[x]) for x in ("cluster_fingerprint", "namespace", "entity_uid")], separators=(",", ":"))
            entries[key] = {"entity": entity, "columns": ["cpu__mean"], "median": [0.0], "denominator": [1.0]}
    docs = {"spec": {"groups": groups}, "scalers": {"entries": entries},
            "thresholds": {"groups": {name: {"value": 0.5} for name in groups}}}
    if mutate:
        mutate(docs)
    def save(name, data):
        (root / name).write_bytes(data)
        return {"path": name, "sha256": hashlib.sha256(data).hexdigest()}
    refs = {key: save(key + ".json", b.canonical(value)) for key, value in docs.items()}
    models = {}
    for name, group in groups.items():
        buffer = io.BytesIO()
        joblib.dump({"IsolationForest": Detector(), "KMeans": None,
                     "columns": group["ml_columns"], "scaler_sha256": refs["scalers"]["sha256"]}, buffer)
        models[name] = save(name + ".joblib", buffer.getvalue())
    manifest = {"schema": "lab-domain-frozen-demo-fixture/1", "provenance": "synthetic_fixture",
                "versions": {key: platform.python_version() if key == "python" else importlib.metadata.version(key) for key in f.PACKAGES},
                "prefit_spec": refs["spec"], "scalers": refs["scalers"], "thresholds": refs["thresholds"], "models": models}
    ref = save("manifest.json", b.canonical(manifest))
    pins = {"model_sha256": b.digest({name: model["sha256"] for name, model in models.items()}),
            "scaler_sha256": refs["scalers"]["sha256"], "feature_policy_sha256": refs["spec"]["sha256"],
            "threshold_sha256": refs["thresholds"]["sha256"]}
    thresholds = {name: value["value"] for name, value in docs["thresholds"]["groups"].items()}
    return manifest, ref["sha256"], pins, thresholds


def scorer(root, frame=None, mutate=None):
    _, digest, pins, thresholds = artifacts(root, frame, mutate)
    return f.FrozenFixtureScorer(root, digest, pins, thresholds)


def qualified():
    frame = fixture_data()[0]
    frame["cpu__mean__missing"] = False
    frame["data_quality_eligible"] = True
    return frame


def test_real_serialization_frozen_arithmetic_tie_and_no_fit(tmp_path, monkeypatch):
    frame = qualified()
    instance = scorer(tmp_path / "artifacts", frame)
    rows = instance.score_records(frame)
    assert len(rows) == 1 and rows[0]["score"] == rows[0]["threshold"] == 0.5
    assert rows[0]["status"] == "negative"
    frame["timestamp"] += 60
    assert instance.score_records(frame)[0]["score"] == 0.5
    assert not hasattr(Detector(), "fit")


@pytest.mark.parametrize("mode", ["unknown_uid", "nonfinite", "missing_mask"])
def test_frozen_abstention_preserves_identity(tmp_path, mode):
    frame = qualified()
    instance = scorer(tmp_path / "artifacts", frame)
    if mode == "unknown_uid":
        frame["entity_uid"] = "unseen"
    elif mode == "nonfinite":
        frame["cpu__mean"] = np.nan
    else:
        frame["cpu__mean__missing"] = True
    rows = instance.score_records(frame)
    assert len(rows) == 1 and rows[0]["status"] == "UNKNOWN" and rows[0]["score"] is None
    assert rows[0]["entity_uid"] == frame.iloc[0].entity_uid


@pytest.mark.parametrize("mode", ["unqualified", "duplicate", "future_nan"])
def test_invalid_rows_never_read_any_artifact(tmp_path, monkeypatch, mode):
    frame = qualified()
    instance = scorer(tmp_path / "artifacts", frame)
    if mode == "unqualified":
        frame["data_quality_eligible"] = False
    elif mode == "duplicate":
        frame = pd.concat([frame, frame])
    else:
        frame["timestamp"] = np.nan
    monkeypatch.setattr(instance, "_load", lambda: pytest.fail("unqualified model load"))
    with pytest.raises(ValueError, match="qualified"):
        instance.score_records(frame)


def test_all_bytes_verified_before_first_deserialize_and_same_bytes_used(tmp_path, monkeypatch):
    frame = qualified()
    extra = frame.copy()
    extra["entity"] = "recommendationservice"
    extra["entity_uid"] = "other-uid"
    frame = pd.concat([frame, extra], ignore_index=True)
    root = tmp_path / "artifacts"
    instance = scorer(root, frame)
    last = root / "group1.joblib"
    original = last.read_bytes()
    last.write_bytes(original + b"tampered")
    real_load = joblib.load
    calls = []
    def load(buffer):
        assert isinstance(buffer, io.BytesIO)
        calls.append(buffer.getvalue())
        # Snapshot has already been verified; a later path rewrite is not read.
        last.write_bytes(b"changed-after-verification")
        return real_load(buffer)
    monkeypatch.setattr(f.joblib, "load", load)
    with pytest.raises(ValueError, match="hash mismatch"):
        instance.score_records(frame)
    assert calls == []
    last.write_bytes(original)
    rows = instance.score_records(frame)
    assert len(calls) == len(rows) == 2 and calls[-1] == original


@pytest.mark.parametrize("mode", ["manifest_hash", "version", "path", "duplicate_json", "budget", "pins", "threshold"])
def test_manifest_pin_version_path_json_budget_and_threshold_denials(tmp_path, monkeypatch, mode):
    root = tmp_path / "artifacts"
    manifest, digest, pins, thresholds = artifacts(root)
    if mode == "manifest_hash":
        digest = "a" * 64
    elif mode == "version":
        manifest["versions"]["python"] = "0.0.0"
    elif mode == "path":
        manifest["models"]["group0"]["path"] = "../outside.joblib"
    elif mode == "pins":
        pins["model_sha256"] = "0" * 64
    elif mode == "threshold":
        thresholds["group0"] = 0.9
    elif mode == "budget":
        monkeypatch.setattr(f, "MAX_JSON", 8)
    if mode in {"version", "path"}:
        (root / "manifest.json").write_bytes(b.canonical(manifest))
        digest = b.file_digest(root / "manifest.json")
    if mode == "duplicate_json":
        (root / "manifest.json").write_bytes(b'{"schema":1,"schema":2}')
        digest = b.file_digest(root / "manifest.json")
    instance = f.FrozenFixtureScorer(root, digest, pins, thresholds)
    monkeypatch.setattr(f.joblib, "load", lambda *args: pytest.fail("deserialization before verification"))
    with pytest.raises((ValueError, PermissionError)):
        instance.score_records(qualified())


@pytest.mark.parametrize("change", [
    lambda x: x["scalers"]["entries"][next(iter(x["scalers"]["entries"]))].update(denominator=[0]),
    lambda x: x["scalers"]["entries"][next(iter(x["scalers"]["entries"]))].update(median=[1, 2]),
    lambda x: x["scalers"]["entries"][next(iter(x["scalers"]["entries"]))].update(columns=["unchecked"]),
    lambda x: x["spec"]["groups"]["group0"].update(ml_columns=["unchecked"]),
])
def test_frozen_projection_invalid_before_deserialize(tmp_path, monkeypatch, change):
    instance = scorer(tmp_path / "artifacts", mutate=change)
    monkeypatch.setattr(f.joblib, "load", lambda *args: pytest.fail("bad projection dispatched"))
    with pytest.raises(ValueError):
        instance.score_records(qualified())


def test_confirmation_never_opens_real_loading(tmp_path, monkeypatch):
    _, digest, pins, thresholds = artifacts(tmp_path / "artifacts")
    with pytest.raises(PermissionError, match="code only"):
        f.FrozenFixtureScorer(tmp_path / "artifacts", f.MANIFEST_HASH, pins, thresholds)
    with pytest.raises(PermissionError, match="below"):
        f.FrozenFixtureScorer(sys._repository_synthetic_run, digest, pins, thresholds)
    monkeypatch.setattr(sys, "_repository_synthetic_guard", False)
    with pytest.raises(PermissionError, match="real model loading blocked"):
        f.FrozenFixtureScorer(tmp_path / "artifacts", digest, pins, thresholds)


@pytest.mark.parametrize("invalid", [False, True])
def test_frozen_consumer_lazy_load_quality_claim_mirror_and_no_rescore(tmp_path, monkeypatch, invalid):
    registration, source_p, source_d, manifest_hash = bundle(tmp_path, corrupt=invalid)
    _, frame, _, _ = d.inspect_quality(source_p, source_d, manifest_hash)
    if invalid:
        _, valid_p, valid_d, valid_hash = bundle(tmp_path / "valid-shape")
        _, valid_frame, _, _ = d.inspect_quality(valid_p, valid_d, valid_hash)
    else:
        valid_frame = frame
    instance = scorer(tmp_path / "artifacts", valid_frame)
    primary, backup = tmp_path / "score-p", tmp_path / "score-d"
    approval = approval_for(registration, manifest_hash, primary, backup)
    approval.update(schema="lab-domain-demo-score-approval/2", candidate_manifest_sha256=instance.candidate_sha256,
                    model_bindings=instance.bindings, threshold=instance.threshold)
    loaded = []
    original_load = instance._load
    def load():
        assert (primary / "score-claim.json").exists() and (backup / "score-claim.json").exists()
        assert (primary / "quality-verdict.json").exists()
        loaded.append(True)
        return original_load()
    monkeypatch.setattr(instance, "_load", load)
    args = (source_p, source_d, manifest_hash, approval, b.digest(approval), primary, backup)
    kwargs = {"scorer": instance, "now": registration["support_end"] + 50}
    result = b._mirror_reader(primary, backup)(d.score_once(*args, **kwargs))
    assert len(loaded) == (0 if invalid else 1)
    if not invalid:
        assert result["records"] and result["gaps"]
        assert all(x["alarm"] is False and x["score"] == x["threshold"] == 0.5 for x in result["records"])
        assert result["candidate_manifest_sha256"] == instance.candidate_sha256
        assert result["strict_scoring_permitted"] is result["fit_certified"] is False
    else:
        assert result["score_dispatched"] is False
    with pytest.raises(PermissionError, match="claimed or rejected"):
        d.score_once(*args, **kwargs)


def test_unregistered_entity_never_silently_dropped(tmp_path):
    instance = scorer(tmp_path / "artifacts")
    frame = qualified()
    frame["entity"] = "unknown-service"
    with pytest.raises(ValueError, match="silently drop"):
        instance.score_records(frame)


def test_fixture_lifetime_cannot_be_reused(tmp_path, monkeypatch):
    instance = scorer(tmp_path / "artifacts")
    monkeypatch.setattr(sys, "_repository_synthetic_guard", False)
    with pytest.raises(PermissionError, match="lifetime"):
        instance.score_records(qualified())


def test_wrong_model_metadata_denied_before_inference(tmp_path, monkeypatch):
    instance = scorer(tmp_path / "artifacts")
    monkeypatch.setattr(f.joblib, "load", lambda *args: {"IsolationForest": Detector(), "KMeans": None,
                                                     "columns": ["wrong"], "scaler_sha256": "0" * 64})
    with pytest.raises(ValueError, match="model metadata"):
        instance.score_records(qualified())


@pytest.mark.parametrize("mode", ["all_unknown", "no_eligible", "tampered", "wrong_candidate"])
def test_consumer_abstention_zero_dispatch_or_burned_claim(tmp_path, monkeypatch, mode):
    registration, source_p, source_d, manifest_hash = bundle(tmp_path)
    _, frame, verdict, _ = d.inspect_quality(source_p, source_d, manifest_hash)
    artifact_frame = frame.copy()
    if mode == "all_unknown":
        artifact_frame["entity_uid"] = "trained-other-uid"
    instance = scorer(tmp_path / "artifacts", artifact_frame)
    primary, backup = tmp_path / "score-p", tmp_path / "score-d"
    approval = approval_for(registration, manifest_hash, primary, backup)
    approval.update(schema="lab-domain-demo-score-approval/2", candidate_manifest_sha256=instance.candidate_sha256,
                    model_bindings=instance.bindings, threshold=instance.threshold)
    if mode == "wrong_candidate":
        approval["candidate_manifest_sha256"] = "0" * 64
    if mode == "no_eligible":
        frame["data_quality_eligible"] = False
        monkeypatch.setattr(d, "inspect_quality", lambda *args: (registration, frame, verdict, True))
        monkeypatch.setattr(instance, "_load", lambda: pytest.fail("empty eligible loaded model"))
    if mode == "tampered":
        (tmp_path / "artifacts/group0.joblib").write_bytes(b"new-untrusted-bytes")
    args = (source_p, source_d, manifest_hash, approval, b.digest(approval), primary, backup)
    options = {"scorer": instance, "now": registration["support_end"] + 50}
    if mode in {"tampered", "wrong_candidate"}:
        with pytest.raises((ValueError, PermissionError)):
            d.score_once(*args, **options)
        assert (primary / "score-claim.json").exists() is (mode == "tampered")
        if mode == "tampered":
            assert (backup / "score-uncertain.json").exists()
            with pytest.raises(PermissionError, match="claimed"):
                d.score_once(*args, **options)
    else:
        result = b._mirror_reader(primary, backup)(d.score_once(*args, **options))
        assert result["records"] == [] and len(result["gaps"]) == len(frame)
        assert result["scorer_dispatches"] == (0 if mode == "no_eligible" else 1)
