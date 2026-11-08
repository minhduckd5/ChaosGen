"""Admission uses invented local artifacts; every telemetry transport is forbidden."""
import copy
import hashlib
import json
import shutil
import socket

import pytest
import requests

from chaosgen.ingestion.lab_candidate_live import NumericTransport
from chaosgen.ml import frozen_pilot as pilot
from chaosgen.ml import lab_local_bundle as lab
from tests.test_lab_local_bundle import healthy


@pytest.fixture(scope="module")
def synthetic_bundle(tmp_path_factory):
    root = tmp_path_factory.mktemp("synthetic-pilot")
    fitting, calibration, bindings = healthy()
    for service, binding in bindings.items():
        binding.update(pod="synthetic-" + service, namespace="default", node="synthetic-node",
                       replicaset="synthetic-rs-" + service,
                       pod_cgroup_id="synthetic-cgroup-" + service, resource_scope="pod")
    bundle = lab.train(fitting, calibration, bindings, {"source_provenance": "invented fixture"})
    directory = root / "models" / pilot.BUNDLE_NAME
    lab.export(bundle, directory)
    return root


@pytest.fixture
def admitted_inputs(tmp_path, monkeypatch, synthetic_bundle):
    monkeypatch.setenv("CHAOSGEN_FROZEN_PILOT", "1")
    directory = tmp_path / "models" / pilot.BUNDLE_NAME
    shutil.copytree(synthetic_bundle / "models" / pilot.BUNDLE_NAME, directory)
    manifest_bytes = (directory / "manifest.json").read_bytes()
    manifest = json.loads(manifest_bytes)
    approval = {
        "schema": "frozen-pilot-approval/1", "bundle": pilot.BUNDLE_NAME,
        "primary_detector": "pooled_median_iqr",
        "compared_detectors": sorted(pilot.DETECTORS), "live_enabled": False,
        "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
        "artifact_sha256": manifest["artifact_sha256"],
        "contract_sha256": manifest["contract_sha256"], "domain": lab.DOMAIN,
        "bindings": manifest["bindings"], "source_provenance": "invented fixture",
        "owner_approval": {"statement": "SYNTHETIC OWNER approval"},
    }
    path = tmp_path / pilot.APPROVAL_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(approval).encode()
    path.write_bytes(payload)
    monkeypatch.setattr(pilot, "APPROVAL_SHA256", hashlib.sha256(payload).hexdigest())
    calls = []

    def forbidden(*args, **kwargs):
        calls.append("telemetry")
        pytest.fail("Admission attempted telemetry or fitting")

    monkeypatch.setattr(NumericTransport, "__call__", forbidden)
    monkeypatch.setattr(requests.Session, "request", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(lab, "_fit", forbidden)
    monkeypatch.setattr(lab, "calibrate", forbidden)
    yield tmp_path, approval, calls
    assert calls == []


def test_valid_pins_admit_all_three_without_telemetry_or_fitting(admitted_inputs):
    root, approval, _ = admitted_inputs
    result = pilot.admit_frozen_pilot(approval["bindings"], source_provenance=approval["source_provenance"], root=root)
    assert result["approval"] == approval
    assert result["approval_sha256"] == pilot.APPROVAL_SHA256
    assert set(result["bundle"]["models"]) == pilot.DETECTORS
    assert result["approval"]["live_enabled"] is False


@pytest.mark.parametrize("case", ["missing", "changed", "oversized", "wrong_pin"])
def test_bad_approval_refuses_before_bundle_load(admitted_inputs, monkeypatch, case):
    root, approval, _ = admitted_inputs
    path = root / pilot.APPROVAL_PATH
    if case == "missing":
        path.unlink()
    elif case == "changed":
        approval["primary_detector"] = "isolation_forest"
        path.write_text(json.dumps(approval), encoding="utf-8")
    elif case == "oversized":
        path.write_bytes(b" " * (2**20 + 1))
    else:
        monkeypatch.setattr(pilot, "APPROVAL_SHA256", "0" * 64)
    monkeypatch.setattr(lab, "load", lambda *a, **k: pytest.fail("Unapproved bundle loaded"))
    message = "approval missing" if case == "missing" else "was altered"
    with pytest.raises(pilot.FrozenAdmissionError, match=message):
        pilot.admit_frozen_pilot(approval["bindings"], source_provenance=approval["source_provenance"], root=root)


@pytest.mark.parametrize("case", ["json", "array", "schema", "live", "statement"])
def test_invalid_approval_content_refuses_even_with_matching_pin(admitted_inputs, monkeypatch, case):
    root, approval, _ = admitted_inputs
    value = copy.deepcopy(approval)
    if case == "schema":
        value["schema"] = "unsupported"
    elif case == "live":
        value["live_enabled"] = True
    elif case == "statement":
        value["owner_approval"]["statement"] = ""
    elif case == "array":
        value = []
    payload = b"invalid-json" if case == "json" else json.dumps(value).encode()
    (root / pilot.APPROVAL_PATH).write_bytes(payload)
    monkeypatch.setattr(pilot, "APPROVAL_SHA256", hashlib.sha256(payload).hexdigest())
    monkeypatch.setattr(lab, "load", lambda *a, **k: pytest.fail("Invalid approval reached model load"))
    with pytest.raises(pilot.FrozenAdmissionError, match="No eligible detector"):
        pilot.admit_frozen_pilot(approval["bindings"], source_provenance=approval["source_provenance"], root=root)


@pytest.mark.parametrize("case", ["manifest", "artifact", "swapped", "runtime", "missing_artifact"])
def test_bad_bundle_refuses_before_deserialization(admitted_inputs, monkeypatch, case):
    root, approval, _ = admitted_inputs
    directory = root / "models" / pilot.BUNDLE_NAME
    if case == "manifest":
        (directory / "manifest.json").write_bytes(b"{}")
    elif case == "artifact":
        (directory / "bundle.joblib").write_bytes(b"tampered")
    elif case == "swapped":
        lab.joblib.dump({"synthetic": "another owner's bundle"}, directory / "bundle.joblib")
    elif case == "missing_artifact":
        (directory / "bundle.joblib").unlink()
    else:
        monkeypatch.setattr(lab, "versions", lambda: {"incompatible": "runtime"})
    monkeypatch.setattr(lab.joblib, "load", lambda *a, **k: pytest.fail("Unverified pickle loaded"))
    with pytest.raises(pilot.FrozenAdmissionError, match="No eligible detector"):
        pilot.admit_frozen_pilot(approval["bindings"], source_provenance=approval["source_provenance"], root=root)


@pytest.mark.parametrize("case", ["changed", "missing", "extra"])
def test_identity_drift_refuses_before_loading(admitted_inputs, monkeypatch, case):
    root, approval, _ = admitted_inputs
    bindings = copy.deepcopy(approval["bindings"])
    if case == "changed":
        bindings[lab.SERVICES[0]]["uid"] = "redeployed-pod"
    elif case == "missing":
        bindings.pop(lab.SERVICES[0])
    else:
        bindings["unknownservice"] = {"uid": "unexpected"}
    monkeypatch.setattr(lab, "load", lambda *a, **k: pytest.fail("Identity drift reached model load"))
    with pytest.raises(pilot.FrozenAdmissionError, match="identity drift"):
        pilot.admit_frozen_pilot(bindings, source_provenance=approval["source_provenance"], root=root)


def test_wrong_source_refuses_before_deserialization(admitted_inputs, monkeypatch):
    root, approval, _ = admitted_inputs
    monkeypatch.setattr(lab.joblib, "load", lambda *a, **k: pytest.fail("Wrong source reached pickle load"))
    with pytest.raises(pilot.FrozenAdmissionError, match="source binding differs"):
        pilot.admit_frozen_pilot(approval["bindings"], source_provenance="different source", root=root)


@pytest.mark.parametrize("value", [None, "0", "true"])
def test_pilot_is_off_unless_explicitly_enabled(monkeypatch, value):
    monkeypatch.delenv("CHAOSGEN_FROZEN_PILOT", raising=False)
    if value is not None:
        monkeypatch.setenv("CHAOSGEN_FROZEN_PILOT", value)
    monkeypatch.setattr(lab.joblib, "load", lambda *a, **k: pytest.fail("Disabled pilot deserialized a model"))
    with pytest.raises(pilot.FrozenAdmissionError, match="pilot is off"):
        pilot.admit_frozen_pilot({}, source_provenance="untrusted")
