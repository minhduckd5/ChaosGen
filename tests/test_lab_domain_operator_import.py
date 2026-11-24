import copy
import json

import pytest

from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ingestion import lab_domain_operator_import as i
from chaosgen.ingestion import lab_domain_read_policy as p
from chaosgen.ingestion import lab_domain_reader_runtime as r
from chaosgen.ingestion import lab_domain_vm_reader as v
from tests.test_lab_domain_read_policy import operator_fixture
from tests.test_lab_domain_observer import fixture
from tests.test_lab_vm_metadata import vm_fixture


def inputs(tmp_path, phase="before", previous=None):
    plan, raw, registration = operator_fixture(tmp_path)
    documents, _, _, _ = fixture(tmp_path)
    plan["phase"] = phase; moment = plan["support_start"] + (1 if phase == "before" else 61)
    def supervised(argv, *, payload, seconds):
        packet = json.loads(payload)
        value = p.project_response(plan, packet["entry"], b.canonical(raw[packet["entry"]["name"]]))
        response = b.canonical({"value": value, "raw_bytes": 512})
        return response, {"elapsed_seconds": 0.01, "deadline_seconds": seconds, "pid": 123,
                          "reaped": True, "owned_tree_cleanup": True, "stdout_bytes": len(response), "stderr_bytes": 0, "mechanism": "windows_job"}
    result = r.collect(plan, local=dict.fromkeys(("kubectl", "kubectl_sha256", "kubeconfig", "kubeconfig_sha256"), None), dependencies=[],
                       expected_code=b.digest(r.code_hashes()), operator_approval="synthetic-owner-reference", supervisor=supervised, clock=lambda: moment)
    result["elapsed_seconds"] = 1.0
    spec, vm_raw = vm_fixture(); projection = v.fixture_document(spec, vm_raw)["projection"]
    vm = {"schema": r.VM_SCHEMA, "provenance": p.PROVENANCE, "spec_sha256": b.digest(spec), "code_sha256": r.code_hashes(),
          **{key: plan[key] for key in ("run_id", "phase", "challenge", "support_start", "support_end")},
          "operator_approval": "synthetic-owner-reference", "started_at": moment, "ended_at": moment, "raw_bytes": 2048,
          "deadline": copy.deepcopy(result["receipts"][0]["deadline"]), "projection": projection,
          "effective_loaded_config_verified": False, "source_independently_authenticated": False, "capture_authorized": False, "scoring_allowed": False}
    review = documents["review"]
    review["schema"] = "lab-domain-operator-semantic-review/1"; review["provenance"] = "operator_supplied_review"
    review["configuration_evidence"][0]["sha256"] = projection["configuration_sha256"]
    policy = {"schema": i.POLICY, **{key: plan[key] for key in ("run_id", "phase", "challenge", "namespace", "support_start", "support_end")},
              "plan_sha256": b.digest(plan), "vm_spec": spec, "code_sha256": r.code_hashes(), "source_proof": registration["source_proof"],
              "review": review, "operator_approval": "synthetic-owner-reference", "metadata_sha256": b.digest(result), "vm_sha256": b.digest(vm),
              "published_at": moment + 1, "previous_sha256": b.digest(previous) if previous else ""}
    return policy, plan, result, vm, moment + 2


def rehash(policy, result, vm):
    policy["metadata_sha256"] = b.digest(result); policy["vm_sha256"] = b.digest(vm)


def test_separate_before_after_metadata_admission_keeps_every_authority_closed(tmp_path):
    policy, plan, result, vm, now = inputs(tmp_path)
    before = i.admit(policy, plan, result, vm, now=now)
    assert before["provenance"] == p.PROVENANCE and before["scope"] == "metadata_only"
    assert all(before[key] is False for key in ("capture_authorized", "scoring_allowed", "fit_certified", "effective_loaded_config_verified"))
    policy, plan, result, vm, now = inputs(tmp_path, "after", before)
    after = i.admit(policy, plan, result, vm, now=now, previous=before)
    assert after["identity_sha256"] == before["identity_sha256"]
    assert set(after["receipt_sha256"]).isdisjoint(before["receipt_sha256"])


@pytest.mark.parametrize("field,value", [("run_id", "wrong"), ("phase", "after"), ("challenge", "wrong"),
    ("code_sha256", {}), ("provenance", "synthetic_fixture"), ("capture_authorized", True), ("scoring_allowed", True)])
def test_wrong_binding_or_promotion_refused_even_if_hashes_republished(tmp_path, field, value):
    policy, plan, result, vm, now = inputs(tmp_path); result[field] = value; rehash(policy, result, vm)
    with pytest.raises(ValueError): i.admit(policy, plan, result, vm, now=now)


@pytest.mark.parametrize("mutation", ["extra-secret", "uid", "copied", "unreaped", "oversize", "outside-selector", "stale"])
def test_receipt_quality_binding_and_projection_negatives(tmp_path, mutation):
    policy, plan, result, vm, now = inputs(tmp_path)
    receipt = result["receipts"][0]
    if mutation == "extra-secret": receipt["value"]["secret"] = "SYNTHETIC-CANARY"
    elif mutation == "uid": next(x for x in result["receipts"] if x["kind"] == "replicaset")["value"]["uid"] = "wrong"
    elif mutation == "copied": result["receipts"][1] = copy.deepcopy(receipt)
    elif mutation == "unreaped": receipt["deadline"]["owned_tree_cleanup"] = False
    elif mutation == "oversize": receipt["raw_bytes"] = 2**20 + 1
    elif mutation == "outside-selector": next(x for x in result["receipts"] if x["kind"] == "prometheus_series")["value"][0]["job"] = "wrong"
    else: receipt["started_at"] = policy["support_start"] - 1
    for item in result["receipts"]: item["projection_sha256"] = b.digest(item["value"])
    rehash(policy, result, vm)
    with pytest.raises(ValueError): i.admit(policy, plan, result, vm, now=now)


def test_stale_publication_vm_drift_and_after_replay_rejected(tmp_path):
    policy, plan, result, vm, now = inputs(tmp_path)
    with pytest.raises(ValueError): i.admit(policy, plan, result, vm, now=now + 121)
    before = i.admit(policy, plan, result, vm, now=now)
    policy, plan, result, vm, now = inputs(tmp_path, "after", before)
    vm["projection"]["container_id"] = "e" * 64; rehash(policy, result, vm)
    with pytest.raises(ValueError): i.admit(policy, plan, result, vm, now=now, previous=before)
    policy, plan, result, vm, now = inputs(tmp_path, "after", before)
    result["receipts"] = inputs(tmp_path)[2]["receipts"]; rehash(policy, result, vm)
    with pytest.raises(ValueError): i.admit(policy, plan, result, vm, now=now, previous=before)


def paths(tmp_path, policy, plan, result, vm):
    values = (policy, plan, result, vm); paths = [tmp_path / (name + ".json") for name in ("policy", "plan", "result", "vm")]
    for path, value in zip(paths, values): path.write_bytes(b.canonical(value))
    return paths


def test_file_import_is_hash_bound_mirrored_immutable_and_cannot_retry(tmp_path):
    policy, plan, result, vm, now = inputs(tmp_path); files = paths(tmp_path, policy, plan, result, vm)
    primary, backup = tmp_path / "primary", tmp_path / "backup"
    def run(): return i.import_files(files[0], b.file_digest(files[0]), *files[1:], primary, backup, now=now, allow_synthetic_same_volume=True)
    admitted = run()
    assert b.digest(admitted) == b.file_digest(primary / "A1-before.admission.json")
    assert (primary / "A1-before.admission.json").read_bytes() == (backup / "A1-before.admission.json").read_bytes()
    with pytest.raises(ValueError, match="Consumed"): run()


def test_tampered_input_burns_phase_and_preserves_failed_mirrors(tmp_path):
    policy, plan, result, vm, now = inputs(tmp_path); files = paths(tmp_path, policy, plan, result, vm)
    files[2].write_bytes(b.canonical({"tampered": True})); primary, backup = tmp_path / "primary", tmp_path / "backup"
    def run(): return i.import_files(files[0], b.file_digest(files[0]), *files[1:], primary, backup, now=now, allow_synthetic_same_volume=True)
    with pytest.raises(ValueError, match="claim retained"): run()
    assert (primary / "A1-before.failure.json").read_bytes() == (backup / "A1-before.failure.json").read_bytes()
    files[2].write_bytes(b.canonical(result))
    with pytest.raises(ValueError, match="Consumed"): run()


def test_actual_same_volume_and_ntfs_stream_filename_refused(tmp_path):
    policy, plan, result, vm, now = inputs(tmp_path); files = paths(tmp_path, policy, plan, result, vm)
    with pytest.raises(ValueError, match="different volumes"):
        i.import_files(files[0], b.file_digest(files[0]), *files[1:], tmp_path / "one", tmp_path / "two", now=now)
    policy["run_id"] = "A1:stream"; files[0].write_bytes(b.canonical(policy))
    with pytest.raises(ValueError, match="filename"):
        i.import_files(files[0], b.file_digest(files[0]), *files[1:], tmp_path / "one", tmp_path / "two", now=now, allow_synthetic_same_volume=True)


def test_combined_pair_budget_and_ancestor_authority_cannot_be_relaxed(tmp_path):
    policy, plan, result, vm, now = inputs(tmp_path); before = i.admit(policy, plan, result, vm, now=now)
    policy, plan, result, vm, now = inputs(tmp_path, "after", before)
    large = copy.deepcopy(before); large["raw_bytes"] = 8 * 2**20
    policy["previous_sha256"] = b.digest(large)
    with pytest.raises(ValueError, match="Combined"): i.admit(policy, plan, result, vm, now=now, previous=large)
    elevated = copy.deepcopy(before); elevated["capture_authorized"] = True
    policy["previous_sha256"] = b.digest(elevated)
    with pytest.raises(ValueError, match="ancestor"): i.admit(policy, plan, result, vm, now=now, previous=elevated)
