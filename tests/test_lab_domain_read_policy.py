import copy
import json
from pathlib import Path

import pytest

from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ingestion import lab_domain_read_policy as p
from scripts.read_lab_domain_metadata import main
from tests.test_lab_domain_observer import fixture


def operator_fixture(tmp_path):
    documents, raw, _, _ = fixture(tmp_path)
    registration, old_plan = documents["registration"], documents["plan"]
    plan = {"schema": p.SCHEMA, "run_id": "A1", "phase": "before", "challenge": "operator-challenge",
            "namespace": registration["source_proof"]["namespace"], "context": "default",
            "api_server": p.API_SERVER, "endpoints": copy.deepcopy(p.ENDPOINTS),
            "support_start": b.PROTECTED[-1][1] + 3600, "support_end": b.PROTECTED[-1][1] + 7200,
            "reads": [{k: v for k, v in entry.items() if k != "expected_sha256"}
                      for entry in old_plan["reads"] if entry["kind"] != "vm_container"]}
    return plan, raw, registration


def test_exact_get_projection_discards_raw_secrets(tmp_path):
    plan, raw, _ = operator_fixture(tmp_path)
    replies = {entry["name"]: b.canonical(raw[entry["name"]]) for entry in plan["reads"]}
    result = p.projected_document(plan, replies)
    assert b"DO-NOT-RETAIN" not in b.canonical(result)
    assert result["provenance"] == "synthetic_fixture" and result["live_proof"] is False
    assert all(request["method"] == "GET" for request in p.planned_requests(plan))


@pytest.mark.parametrize("field,value", [("api_server", "https://10.50.1.211:6443"),
    ("context", "default;inject"), ("phase", "live"), ("support_start", 0), ("schema", "operator/unknown")])
def test_plan_rejects_unregistered_scope(tmp_path, field, value):
    plan, _, _ = operator_fixture(tmp_path)
    plan[field] = value
    with pytest.raises(ValueError):
        p.planned_requests(plan)


@pytest.mark.parametrize("selector", ['http_count{job=~".*"}', 'http_count{job="x"} offset 1m', 'http_count{token="secret"}'])
def test_selector_rejects_broad_or_sensitive_labels(tmp_path, selector):
    plan, _, _ = operator_fixture(tmp_path)
    entry = next(x for x in plan["reads"] if x["kind"] == "prometheus_series")
    entry["selector"] = selector
    with pytest.raises(ValueError):
        p.planned_requests(plan)


def test_no_config_post_or_duplicate_get(tmp_path):
    plan, _, _ = operator_fixture(tmp_path)
    bad = copy.deepcopy(plan)
    bad["reads"][0]["method"] = "POST"
    with pytest.raises(ValueError):
        p.planned_requests(bad)
    bad = copy.deepcopy(plan)
    bad["reads"][0]["kind"] = "config"
    with pytest.raises(ValueError):
        p.planned_requests(bad)
    bad = copy.deepcopy(plan)
    duplicate = copy.deepcopy(bad["reads"][0]); duplicate["name"] = "other-name"
    bad["reads"].append(duplicate)
    with pytest.raises(ValueError):
        p.planned_requests(bad)


def test_kubectl_has_fixed_argv_no_shell(tmp_path):
    plan, _, _ = operator_fixture(tmp_path)
    entry = next(x for x in plan["reads"] if x["kind"] == "pod")
    args = p.kubectl_argv(plan, entry, binary=tmp_path / "kubectl.exe", kubeconfig=tmp_path / "synthetic.yaml")
    assert args[-3:] == ["get", "--raw", "/api/v1/namespaces/default/pods/pod"]
    assert "--request-timeout=10s" in args and "exec" not in args
    with pytest.raises(ValueError):
        p.kubectl_argv(plan, entry, binary="kubectl", kubeconfig="ambient")


@pytest.mark.parametrize("payload", [b'{"x":1,"x":2}', b'{"x":NaN}', b'raw-secret-invalid', b'x' * (2**20 + 1)],
                         ids=["duplicate", "nonfinite", "invalid", "oversize"])
def test_bad_raw_errors_do_not_echo_input(payload):
    with pytest.raises(ValueError) as error:
        p.parse_raw(payload)
    assert "raw-secret" not in str(error.value)


def test_cli_fixture_and_hash_refusal(tmp_path, capsys):
    plan, raw, _ = operator_fixture(tmp_path)
    path, responses = tmp_path / "plan.json", tmp_path / "responses.json"
    path.write_bytes(b.canonical(plan))
    fixture_json = {"schema": "lab-domain-operator-response-fixture/1", "provenance": "synthetic_fixture",
                    "responses": {x["name"]: raw[x["name"]] for x in plan["reads"]}}
    responses.write_bytes(b.canonical(fixture_json))
    arguments = ["fixture", "--plan", str(path), "--plan-sha256", b.file_digest(path),
                 "--responses", str(responses), "--responses-sha256", b.file_digest(responses)]
    assert main(arguments) == 0
    assert "DO-NOT-RETAIN" not in capsys.readouterr().out
    path.write_bytes(b"{}")
    assert main(arguments) == 2
    assert json.loads(capsys.readouterr().out)["execution_authorized"] is False
