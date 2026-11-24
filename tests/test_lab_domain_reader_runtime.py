import base64
import copy
import hashlib
import json

import pytest

from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ingestion import lab_domain_read_policy as p
from chaosgen.ingestion import lab_domain_reader_runtime as r
from scripts.read_lab_domain_metadata import main
from scripts.read_lab_vm_metadata import main as vm_main
from tests.test_lab_domain_read_policy import operator_fixture
from tests.test_lab_vm_metadata import vm_fixture
from scripts.lab_domain_reader_worker import validate_source_pin


def credentials(plan):
    encoded = base64.b64encode(b"invented-certificate-not-valid").decode()
    return {"apiVersion": "v1", "kind": "Config", "current-context": plan["context"],
            "clusters": [{"name": "synthetic", "cluster": {"server": p.API_SERVER, "certificate-authority-data": encoded}}],
            "contexts": [{"name": plan["context"], "context": {"cluster": "synthetic", "user": "synthetic"}}],
            "users": [{"name": "synthetic", "user": {"token": "SYNTHETIC-SECRET-CANARY"}}]}


def io_callbacks(*, process=lambda argv: b"", http=lambda request, endpoints: b"", file=lambda path, **kwargs: b""):
    return {"process_reader": process, "http_reader": http, "file_reader": file, "binary_check": lambda *args: None}


def test_fixed_kubernetes_dispatch_projects_secrets_in_operator_memory(tmp_path):
    plan, raw, _ = operator_fixture(tmp_path)
    entry = next(x for x in plan["reads"] if x["kind"] == "deployment")
    secret = b.canonical(credentials(plan)); calls = []
    packet = {"mode": "metadata", "plan": plan, "entry": entry, "code_sha256": r.code_hashes(),
              "kubectl": str(tmp_path / "kubectl.exe"), "kubectl_sha256": "a" * 64,
              "kubeconfig": str(tmp_path / "invented-config.json"), "kubeconfig_sha256": hashlib.sha256(secret).hexdigest()}
    def process(argv):
        calls.append(argv); return b.canonical(raw[entry["name"]])
    result = r.acquire_one(packet, **io_callbacks(process=process, file=lambda *args, **kwargs: secret))
    assert calls[0][-3:] == ["get", "--raw", p.request_for(entry, plan)["path"]]
    assert b"DO-NOT-RETAIN" not in b.canonical(result) and b"CANARY" not in b.canonical(result)


@pytest.mark.parametrize("mutation", ["exec", "proxy", "tls", "context", "file", "extra-user"])
def test_kubeconfig_plugins_or_ambient_authority_rejected(tmp_path, mutation):
    plan, _, _ = operator_fixture(tmp_path); value = credentials(plan)
    if mutation == "exec": value["users"][0]["user"] = {"exec": {"command": "forbidden"}}
    elif mutation == "proxy": value["clusters"][0]["cluster"]["proxy-url"] = "http://synthetic.invalid"
    elif mutation == "tls": value["clusters"][0]["cluster"]["insecure-skip-tls-verify"] = True
    elif mutation == "context": value["current-context"] = "wrong"
    elif mutation == "file": value["users"][0]["user"] = {"client-key": "forbidden.key"}
    else: value["users"].append(copy.deepcopy(value["users"][0]))
    with pytest.raises(ValueError): r.validate_kubeconfig(plan, b.canonical(value))


def test_http_only_allowlisted_get_and_redirect_denial(tmp_path):
    plan, raw, _ = operator_fixture(tmp_path); entry = next(x for x in plan["reads"] if x["kind"] == "flags")
    seen = []
    def http(request, endpoints):
        seen.append((request, endpoints)); return b.canonical(raw[entry["name"]])
    result = r.acquire_one({"mode": "metadata", "plan": plan, "entry": entry, "code_sha256": r.code_hashes()}, **io_callbacks(http=http))
    assert seen[0][0]["path"] == "/api/v1/status/flags" and seen[0][0]["method"] == "GET"
    assert all(type(x) is bool for x in result["value"].values())
    with pytest.raises(ValueError): r.NoRedirect().redirect_request(None, None, 302, None, None, "http://synthetic.invalid")


def test_vm_read_has_fixed_commands_and_config_never_returned():
    spec, raw = vm_fixture(); calls = []; responses = iter([raw["before"], raw["image"], raw["after"]])
    def process(argv):
        calls.append(argv); return b.canonical(next(responses))
    result = r.acquire_one({"mode": "vm", "spec": spec, "code_sha256": r.code_hashes()},
                           **io_callbacks(process=process, file=lambda *args, **kwargs: raw["configuration"].encode()))
    assert len(calls) == 3 and all(argv[1:4] == ["--host", "unix:///var/run/docker.sock", "inspect"] for argv in calls)
    assert b"DO-NOT-RETAIN" not in b.canonical(result)


def test_metadata_collect_has_receipts_but_no_capture_or_score_authority(tmp_path):
    plan, raw, _ = operator_fixture(tmp_path); calls = []
    def supervisor(argv, *, payload, seconds):
        packet = json.loads(payload); calls.append(packet)
        value = p.project_response(plan, packet["entry"], b.canonical(raw[packet["entry"]["name"]]))
        response = b.canonical({"value": value, "raw_bytes": 512})
        return response, {"elapsed_seconds": 0.01, "deadline_seconds": seconds, "pid": 123,
                          "reaped": True, "owned_tree_cleanup": True, "stdout_bytes": len(response), "stderr_bytes": 0, "mechanism": "windows_job"}
    local = dict.fromkeys(("kubectl", "kubectl_sha256", "kubeconfig", "kubeconfig_sha256"), None)
    result = r.collect(plan, local=local, dependencies=[], expected_code=b.digest(r.code_hashes()), operator_approval="invented-owner-reference",
                       supervisor=supervisor, clock=lambda: plan["support_start"] + 1)
    assert len(calls) == len(plan["reads"]) and result["provenance"] == p.PROVENANCE
    assert result["capture_authorized"] is False and result["scoring_allowed"] is False
    assert all(item["projection_sha256"] == b.digest(item["value"]) for item in result["receipts"])
    with pytest.raises(ValueError):
        r.collect(plan, local=local, dependencies=[], expected_code="a" * 64, operator_approval="synthetic", supervisor=supervisor)
    with pytest.raises(ValueError):
        r.collect(plan, local=local, dependencies=[], expected_code=b.digest(r.code_hashes()), operator_approval="synthetic", supervisor=supervisor, clock=lambda: plan["support_end"] + 1)


def test_real_runtime_and_cli_are_denied_before_io_in_synthetic_guard(tmp_path, capsys):
    with pytest.raises(PermissionError): r.bounded_process(["kubectl", "get"])
    with pytest.raises(PermissionError): r.bounded_http({}, {})
    with pytest.raises(PermissionError): r.acquire_one({})
    plan, _, _ = operator_fixture(tmp_path); path = tmp_path / "plan.json"; path.write_bytes(b.canonical(plan))
    assert main(["operator", "--plan", str(path), "--plan-sha256", b.file_digest(path), "--operator-read-authorized",
                 "--operator-approval", "synthetic", "--code-sha256", b.digest(r.code_hashes()), "--output", str(tmp_path / "never.json")]) == 2
    spec, _ = vm_fixture(); path = tmp_path / "spec.json"; path.write_bytes(b.canonical(spec))
    assert vm_main(["operator", "--spec", str(path), "--spec-sha256", b.file_digest(path)]) == 2
    assert not (tmp_path / "never.json").exists()


def test_binary_pin_binds_named_regular_fixture_bytes(tmp_path):
    path = tmp_path / "kubectl.exe"; path.write_bytes(b"invented nonexecutable tool fixture")
    r.pinned_binary(path, b.file_digest(path), "kubectl")
    with pytest.raises(ValueError): r.pinned_binary(path, "a" * 64, "kubectl")
    with pytest.raises(ValueError): r.pinned_binary(path, b.file_digest(path), "docker")


def test_worker_checks_complete_source_pin_before_package_import():
    assert "chaosgen/ingestion/__init__.py" in r.code_hashes()
    validate_source_pin({"code_sha256": r.code_hashes()})
    missing = r.code_hashes(); missing.pop("chaosgen/ingestion/__init__.py")
    with pytest.raises(ValueError): validate_source_pin({"code_sha256": missing})
    wrong = r.code_hashes(); wrong["chaosgen/ingestion/__init__.py"] = "a" * 64
    with pytest.raises(ValueError): validate_source_pin({"code_sha256": wrong})


def test_deadline_failure_retains_only_valid_partial_receipts(tmp_path):
    from chaosgen.ingestion.lab_domain_reader_deadline import DeadlineFailure
    from scripts.read_lab_domain_metadata import retain_failure
    plan, raw, _ = operator_fixture(tmp_path); calls = []
    def supervisor(argv, *, payload, seconds):
        packet = json.loads(payload); calls.append(packet)
        evidence = {"elapsed_seconds": 0.01, "deadline_seconds": seconds, "pid": 123,
                    "reaped": True, "owned_tree_cleanup": True, "stdout_bytes": 256, "stderr_bytes": 0, "mechanism": "windows_job"}
        if len(calls) == 2: raise DeadlineFailure("deadline", evidence)
        return b.canonical({"value": p.project_response(plan, packet["entry"], b.canonical(raw[packet["entry"]["name"]])), "raw_bytes": 512}), evidence
    with pytest.raises(r.CollectionFailure) as caught:
        r.collect(plan, local=dict.fromkeys(("kubectl", "kubectl_sha256", "kubeconfig", "kubeconfig_sha256"), None), dependencies=[],
                  expected_code=b.digest(r.code_hashes()), operator_approval="synthetic", supervisor=supervisor, clock=lambda: plan["support_start"] + 1)
    failure = caught.value
    assert len(calls) == 2 and len(failure.evidence["receipts"]) == 1
    assert failure.evidence["reason"] == "deadline" and b"DO-NOT-RETAIN" not in b.canonical(failure.evidence)
    assert retain_failure(str(tmp_path / "output.json"), failure) == 2
    assert not (tmp_path / "output.json").exists() and (tmp_path / "output.json.failure.json").exists()


def test_invalid_vm_binding_is_never_copied_into_failure_audit():
    spec, _ = vm_fixture()
    binding = {"run_id": "synthetic", "phase": "before", "challenge": {"secret": "SYNTHETIC-CANARY"},
               "support_start": b.PROTECTED[-1][1] + 1, "support_end": b.PROTECTED[-1][1] + 120}
    with pytest.raises(ValueError) as caught:
        r.collect_vm(spec, binding)
    assert not isinstance(caught.value, r.CollectionFailure) and "CANARY" not in str(caught.value)
