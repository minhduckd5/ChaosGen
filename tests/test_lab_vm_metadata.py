import copy
import hashlib
import json

import pytest

from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ingestion import lab_domain_vm_reader as v
from scripts.read_lab_vm_metadata import main


def vm_fixture():
    spec = {"schema": v.SCHEMA, "host": "10.50.1.220", "name": "otel-collector",
            "docker_binary": "/usr/bin/docker", "docker_sha256": "a" * 64,
            "config_host_path": "/srv/observability/collector.baseline.yaml",
            "config_container_path": "/etc/otelcol/config.yaml"}
    state = {"id": "b" * 64, "image_id": "sha256:" + "c" * 64,
             "mounts": [{"source": spec["config_host_path"], "destination": spec["config_container_path"], "type": "bind", "rw": False}]}
    raw = {"before": state, "after": copy.deepcopy(state), "image": ["otel/collector@sha256:" + "d" * 64],
           "configuration": "receivers: {}\nsynthetic_secret_canary: DO-NOT-RETAIN\n"}
    return spec, raw


def test_vm_projection_retains_only_hashes_not_config():
    spec, raw = vm_fixture()
    result = v.fixture_document(spec, raw)
    assert b"DO-NOT-RETAIN" not in b.canonical(result)
    assert result["projection"]["configuration_sha256"] == hashlib.sha256(raw["configuration"].encode()).hexdigest()
    assert result["effective_loaded_config_verified"] is False and result["live_proof"] is False


@pytest.mark.parametrize("field,value", [("host", "10.50.1.211"), ("name", "--all"),
    ("config_host_path", "/secrets/password.yaml"), ("config_host_path", "/srv/../secret.yaml"),
    ("docker_binary", "docker"), ("docker_sha256", "tag")])
def test_vm_scope_rejects_unknown_or_secret_reference(field, value):
    spec, _ = vm_fixture(); spec[field] = value
    with pytest.raises(ValueError):
        v.validate_spec(spec)


@pytest.mark.parametrize("field,value", [("id", "e" * 64), ("image_id", "sha256:" + "f" * 64)])
def test_vm_identity_drift_rejected(field, value):
    spec, raw = vm_fixture(); raw["after"][field] = value
    with pytest.raises(ValueError, match="changed"):
        v.fixture_document(spec, raw)


@pytest.mark.parametrize("field,value", [("rw", True), ("source", "/srv/other.yaml"), ("type", "volume")])
def test_vm_wrong_mount_rejected(field, value):
    spec, raw = vm_fixture(); raw["before"]["mounts"][0][field] = value
    with pytest.raises(ValueError):
        v.fixture_document(spec, raw)


@pytest.mark.parametrize("image", [[], ["otel/collector:0.111.0"],
    ["otel/collector@sha256:" + "a" * 64, "otel/collector@sha256:" + "b" * 64]],
    ids=["missing", "tag", "ambiguous"])
def test_vm_requires_unambiguous_digest(image):
    spec, raw = vm_fixture(); raw["image"] = image
    with pytest.raises(ValueError):
        v.fixture_document(spec, raw)


def test_fixed_docker_command_has_no_mutations_or_env_dump():
    spec, _ = vm_fixture()
    argv = v.docker_argv(spec, "container")
    assert argv[:4] == ["/usr/bin/docker", "--host", "unix:///var/run/docker.sock", "inspect"]
    assert ".Env" not in argv[-2] and ".Config" not in argv[-2]
    with pytest.raises(ValueError):
        v.docker_argv(spec, "restart")


def test_vm_cli_uses_only_named_fabricated_input(tmp_path, capsys):
    spec, raw = vm_fixture()
    path, response = tmp_path / "spec.json", tmp_path / "response.json"
    path.write_bytes(b.canonical(spec))
    response.write_bytes(b.canonical({"schema": "lab-domain-vm-response-fixture/1", "provenance": "synthetic_fixture", "responses": raw}))
    assert main(["fixture", "--spec", str(path), "--spec-sha256", b.file_digest(path),
                 "--responses", str(response), "--responses-sha256", b.file_digest(response)]) == 0
    output = capsys.readouterr().out
    assert json.loads(output)["execution_authorized"] is False and "DO-NOT-RETAIN" not in output
