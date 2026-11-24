"""Newly fabricated v2 documents; no source VM, credentials or actual reader."""
import copy
from pathlib import Path

import pytest

from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ingestion import lab_domain_operator_import as i
from chaosgen.ingestion import lab_domain_vm_bridge as vb
from scripts import read_lab_vm_metadata_stdlib as x
from tests.test_lab_domain_operator_import import inputs, paths, rehash


def v2_inputs(tmp_path, phase="before", previous=None):
    policy, plan, result, vm, now = inputs(tmp_path, phase, previous)
    policy["schema"] = vb.POLICY; policy["vm_reader"] = vb.expected_reader()
    packet = {"spec": policy["vm_spec"], "spec_sha256": b.digest(policy["vm_spec"]),
              "binding": {key: policy[key] for key in ("run_id", "phase", "challenge", "support_start", "support_end")},
              "operator_approval": policy["operator_approval"]}
    evidence = copy.deepcopy(vm["deadline"]); evidence["mechanism"] = "owned_process_group"
    response = {key: vm[key] for key in ("projection", "raw_bytes", "started_at", "ended_at")}
    vm = x.document(packet, Path(x.__file__).read_bytes(), response, evidence, 0.02)
    # Documents are fabricated. Interpreter/process evidence is declarative here,
    # not a claim that a remote worker or Linux containment was exercised.
    vm["isolated"] = vm["no_site"] = vm["no_bytecode"] = True
    rehash(policy, result, vm)
    return policy, plan, result, vm, now


def test_v2_pins_match_sealed_script_and_keep_workstation_map_separate(tmp_path):
    policy, plan, result, vm, now = v2_inputs(tmp_path)
    assert vm["source_code"] == x.code_pins(Path(x.__file__).read_bytes()) == vb.expected_reader()["source_code"]
    assert "code_sha256" not in vm and "code_sha256" in result
    admitted = i.admit(policy, plan, result, vm, now=now)
    assert admitted["vm_reader"] == policy["vm_reader"] and admitted["scope"] == "metadata_only"
    assert all(admitted[key] is False for key in ("fit_certified", "capture_authorized", "scoring_allowed", "source_independently_authenticated", "effective_loaded_config_verified"))
    policy, plan, result, vm, now = v2_inputs(tmp_path, "after", admitted)
    after = i.admit(policy, plan, result, vm, now=now, previous=admitted)
    assert after["identity_sha256"] == admitted["identity_sha256"]


@pytest.mark.parametrize("case", ["script", "bootstrap", "loader", "republished-pins", "design-reference", "delivery", "extra-vm", "fake-project-map",
    "python-major", "python-minor", "python-bool", "site", "isolation", "bytecode", "unreaped", "wrong-mechanism", "total-time", "short-total", "wall-time", "promote"])
def test_v2_closed_evidence_rejects_forged_or_unreviewed_documents_even_rehashed(tmp_path, case):
    policy, plan, result, vm, now = v2_inputs(tmp_path)
    if case in {"script", "bootstrap", "loader"}:
        key = {"script": "script_sha256", "bootstrap": "bootstrap_sha256", "loader": "worker_loader_sha256"}[case]
        vm["source_code"][key] = "a" * 64
    elif case == "republished-pins":
        vm["source_code"]["script_sha256"] = policy["vm_reader"]["source_code"]["script_sha256"] = "a" * 64
    elif case == "design-reference": policy["vm_reader"]["design_reference_sha256"] = "a" * 64
    elif case == "delivery": vm["delivery"] = "copied_file"
    elif case == "extra-vm": vm["raw_config"] = "INVENTED-CANARY"
    elif case == "fake-project-map": vm["code_sha256"] = result["code_sha256"]
    elif case == "python-major": vm["python_version"] = [2, 12, 1]
    elif case == "python-minor": vm["python_version"] = [3, 9, 1]
    elif case == "python-bool": vm["python_version"] = [3, 12, True]
    elif case == "site": vm["no_site"] = False
    elif case == "isolation": vm["isolated"] = False
    elif case == "bytecode": vm["no_bytecode"] = False
    elif case == "unreaped": vm["deadline"]["reaped"] = False
    elif case == "wrong-mechanism": vm["deadline"]["mechanism"] = "windows_job"
    elif case == "total-time": vm["remote_elapsed_seconds"] = 11
    elif case == "short-total": vm["remote_elapsed_seconds"] = 0
    elif case == "wall-time": vm["ended_at"] = vm["started_at"] + 1
    else: vm["capture_authorized"] = True
    rehash(policy, result, vm)
    with pytest.raises(ValueError): i.admit(policy, plan, result, vm, now=now)


@pytest.mark.parametrize("direction", ["v1-to-v2", "v2-to-v1"])
def test_cannot_switch_vm_reader_protocol_mid_pair(tmp_path, direction):
    first, second = (inputs, v2_inputs) if direction == "v1-to-v2" else (v2_inputs, inputs)
    policy, plan, result, vm, now = first(tmp_path); before = i.admit(policy, plan, result, vm, now=now)
    policy, plan, result, vm, now = second(tmp_path, "after", before)
    with pytest.raises(ValueError, match="version/pins"): i.admit(policy, plan, result, vm, now=now, previous=before)


def test_v2_file_import_retains_mirrored_claim_and_denies_reuse(tmp_path):
    policy, plan, result, vm, now = v2_inputs(tmp_path); files = paths(tmp_path, policy, plan, result, vm)
    primary, backup = tmp_path / "primary", tmp_path / "backup"
    def run(): return i.import_files(files[0], b.file_digest(files[0]), *files[1:], primary, backup, now=now, allow_synthetic_same_volume=True)
    admitted = run()
    assert admitted["vm_reader"] == vb.expected_reader()
    assert (primary / "A1-before.vm.json").read_bytes() == b.canonical(vm) == (backup / "A1-before.vm.json").read_bytes()
    with pytest.raises(ValueError, match="Consumed"): run()


def test_republished_unreviewed_source_burns_claim_and_preserves_failure(tmp_path):
    policy, plan, result, vm, now = v2_inputs(tmp_path)
    vm["source_code"]["script_sha256"] = "a" * 64; rehash(policy, result, vm)
    files = paths(tmp_path, policy, plan, result, vm); primary, backup = tmp_path / "primary", tmp_path / "backup"
    def run(): return i.import_files(files[0], b.file_digest(files[0]), *files[1:], primary, backup, now=now, allow_synthetic_same_volume=True)
    with pytest.raises(ValueError, match="claim retained"): run()
    assert (primary / "A1-before.failure.json").read_bytes() == (backup / "A1-before.failure.json").read_bytes()
    assert not (primary / "A1-before.admission.json").exists()
    with pytest.raises(ValueError, match="Consumed"): run()
