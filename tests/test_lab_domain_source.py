"""Closed source-envelope validation on fabricated metadata only."""

import json
from pathlib import Path

import pytest

from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ingestion import lab_domain_source as s
from tests.test_lab_domain_runner import inputs, observation


def validate(value, registration, approval):
    return s.validate_observation(
        value,
        registration,
        phase="before",
        run_id=approval["run_id"],
        challenge=approval["challenge"],
        earliest=registration["approved_at"],
        latest=registration["support_end"] + 10,
    )


def test_reader_exact_hash_and_metadata(tmp_path):
    registration, _, approval, _ = inputs()
    value = observation(registration, approval, "before", registration["support_end"])
    path = tmp_path / "source.json"
    path.write_bytes(b.canonical(value))
    assert (
        s.read_observation(
            path,
            b.file_digest(path),
            registration,
            phase="before",
            run_id=approval["run_id"],
            challenge=approval["challenge"],
            earliest=registration["approved_at"],
            latest=registration["support_end"] + 10,
        )
        == value
    )
    with pytest.raises(ValueError, match="hash"):
        s.read_observation(path, "0" * 64, registration)


@pytest.mark.parametrize(
    "mutation",
    [
        lambda v: v.update(secret="synthetic"),
        lambda v: v.update(phase="after"),
        lambda v: v.update(challenge="other"),
        lambda v: v.update(captured_at=False),
        lambda v: v.update(captured_at=0),
        lambda v: v["proof"]["ownership"]["pod"]["binding"].update(
            deployment_uid="other"
        ),
        lambda v: v["proof"]["pipeline_labels"].update(token="synthetic"),
        lambda v: v["configuration_evidence"][0].update(path="secret"),
        lambda v: v["observations"][0].update(observed_at=0),
        lambda v: v.update(observations=[]),
    ],
)
def test_envelope_rejects_stale_extra_and_missing_proof(mutation):
    registration, _, approval, _ = inputs()
    value = observation(registration, approval, "before", registration["support_end"])
    mutation(value)
    with pytest.raises(ValueError):
        validate(value, registration, approval)


def test_duplicate_json_and_sensitive_paths_are_closed(tmp_path):
    with pytest.raises(ValueError, match="Duplicate"):
        json.loads('{"x":1,"x":2}', object_pairs_hook=s.unique_object)
    for name in (".env", "settings.yaml", "prospective-holdout/source.json"):
        with pytest.raises(ValueError):
            s.safe_input_path(tmp_path / name)


def test_service_namespace_is_bound_to_registered_source():
    registration, _, approval, _ = inputs()
    registration["source_proof"]["http_source"]["labels"]["service_namespace"] = "default"
    value = observation(registration, approval, "before", registration["support_end"])
    assert validate(value, registration, approval) == value
    value["proof"]["http_source"]["labels"]["service_namespace"] = "other"
    with pytest.raises(ValueError, match="observation mismatch"):
        validate(value, registration, approval)


@pytest.mark.parametrize("label", ["service_namespac", "service_namespace_extra", "token"])
def test_namespace_extension_does_not_allow_unregistered_labels(label):
    registration, _, approval, _ = inputs()
    value = observation(registration, approval, "before", registration["support_end"])
    value["proof"]["http_source"]["labels"][label] = "synthetic"
    with pytest.raises(ValueError, match="Bounded source labels"):
        validate(value, registration, approval)


@pytest.mark.parametrize("namespace", ["", False, "a" * 129, "default\n"])
def test_service_namespace_rejects_unbounded_values(namespace):
    registration, _, approval, _ = inputs()
    value = observation(registration, approval, "before", registration["support_end"])
    value["proof"]["http_source"]["labels"]["service_namespace"] = namespace
    with pytest.raises(ValueError, match="bounded metadata"):
        validate(value, registration, approval)


def test_hashed_reader_parses_single_buffer_without_second_path_read(
    tmp_path, monkeypatch
):
    path = tmp_path / "immutable.json"
    payload = b.canonical({"synthetic": True})
    path.write_bytes(payload)
    expected = b.file_digest(path)
    monkeypatch.setattr(
        Path, "read_bytes", lambda self: pytest.fail("Second path read")
    )
    monkeypatch.setattr(
        b, "file_digest", lambda path: pytest.fail("Separate hash read")
    )
    assert b.read_hashed_json(path, expected, maximum_bytes=1024) == {"synthetic": True}


def test_hashed_reader_rejects_oversized_and_duplicate_input(tmp_path):
    path = tmp_path / "oversized.json"
    path.write_text("x" * 1025)
    with pytest.raises(ValueError, match="budget"):
        b.read_hashed_json(path, b.file_digest(path), maximum_bytes=1024)
    path.write_text('{"x":1,"x":2}')
    with pytest.raises(ValueError, match="Duplicate"):
        b.read_hashed_json(path, b.file_digest(path), maximum_bytes=1024)
