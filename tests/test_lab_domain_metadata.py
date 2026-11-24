"""Metadata exporter tests use synthetic observations and two temporary mirrors."""

import copy
import io
import json
from pathlib import Path

import pytest

from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ingestion import lab_domain_metadata as m
from scripts.export_lab_domain_metadata import main
from tests.test_lab_domain_window import fixture_registration


def observation_input(registration, phase="before"):
    stamp = registration["support_end"] + (10 if phase == "before" else 30)
    envelope = {
        "schema": "lab-domain-source-observation/1",
        "phase": phase,
        "window_id": registration["window_id"],
        "run_id": "fixture-run",
        "registration_sha256": b.digest(registration),
        "window": {
            "start": registration["support_start"],
            "end": registration["support_end"],
        },
        "challenge": "fixture-challenge",
        "captured_at": stamp,
        "proof": copy.deepcopy(registration["source_proof"]),
        "configuration_evidence": [
            {"name": "synthetic-configuration", "sha256": "a" * 64}
        ],
        "observations": [
            {
                "name": f"synthetic-{phase}",
                "sha256": ("b" if phase == "before" else "c") * 64,
                "observed_at": stamp,
            }
        ],
    }
    return {
        "schema": m.INPUT_SCHEMA,
        "provenance": "synthetic_fixture",
        "observation": envelope,
    }


def export(tmp_path, registration=None, document=None, **overrides):
    registration = registration or fixture_registration()
    document = document or observation_input(registration)
    kwargs = {
        "phase": "before",
        "run_id": "fixture-run",
        "challenge": "fixture-challenge",
        "earliest": registration["support_end"],
        "latest": registration["support_end"] + 20,
    }
    kwargs.update(overrides)
    return m.export_fixture_observation(
        registration,
        lambda: document,
        tmp_path / "primary",
        tmp_path / "backup",
        **kwargs,
    )


def test_fixture_export_mirrored_idempotent_and_explicit_not_live(tmp_path):
    receipt = export(tmp_path)
    assert export(tmp_path) == receipt
    assert receipt["live_proof"] is False
    assert receipt["live_adapters_implemented"] is False
    assert receipt["fit_certified"] is False
    for name in (
        "fixture-before-observation.json",
        "fixture-before-export-receipt.json",
    ):
        assert (tmp_path / "primary" / name).read_bytes() == (
            tmp_path / "backup" / name
        ).read_bytes()
    assert receipt["observation"]["sha256"] == b.file_digest(
        tmp_path / "primary" / "fixture-before-observation.json"
    )


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d.update(provenance="live"),
        lambda d: d.update(token="synthetic-secret"),
        lambda d: d["observation"].update(env={"TOKEN": "synthetic"}),
        lambda d: d["observation"]["proof"].update(secret="synthetic"),
        lambda d: d["observation"]["proof"]["identity_metadata"]["frontend"].update(
            entity_uid="wrong"
        ),
        lambda d: d["observation"]["proof"]["ownership"]["pod"]["binding"].update(
            deployment_uid="wrong"
        ),
        lambda d: d["observation"].update(phase="after"),
        lambda d: d["observation"].update(challenge="wrong"),
        lambda d: d["observation"].update(captured_at=0),
        lambda d: d["observation"].update(registration_sha256="d" * 64),
    ],
)
def test_unknown_sensitive_identity_phase_time_challenge_rejected(tmp_path, change):
    registration = fixture_registration()
    document = observation_input(registration)
    change(document)
    with pytest.raises((ValueError, PermissionError)):
        export(tmp_path, registration, document)
    assert not (tmp_path / "primary").exists()


def test_real_registration_rejected_before_reader(tmp_path):
    registration = fixture_registration()
    registration["context"] = "read_only_demo"
    calls = []
    with pytest.raises(PermissionError):
        m.export_fixture_observation(
            registration,
            lambda: calls.append(1),
            tmp_path / "p",
            tmp_path / "b",
            phase="before",
            run_id="r",
            challenge="c",
            earliest=0,
            latest=1,
        )
    assert calls == []


def test_size_budget_and_input_hash(tmp_path):
    path = tmp_path / "synthetic.json"
    path.write_bytes(b" " * (m.MAX_DOCUMENT_BYTES + 1))
    with pytest.raises(ValueError, match="budget"):
        m.read_fixture_document(path, "a" * 64)
    path.write_bytes(b"{}")
    with pytest.raises(ValueError, match="hash"):
        m.read_fixture_document(path, "a" * 64)
    path.write_text('{"schema":1,"schema":2}')
    with pytest.raises(ValueError, match="Duplicate"):
        m.read_fixture_document(path, b.file_digest(path))


def test_oversized_injected_document_and_mirror_collision(tmp_path):
    registration = fixture_registration()
    document = observation_input(registration)
    document["observation"]["challenge"] = "x" * m.MAX_DOCUMENT_BYTES
    with pytest.raises(ValueError, match="budget"):
        export(tmp_path, registration, document)
    backup = tmp_path / "backup"
    backup.mkdir()
    output = backup / "fixture-before-observation.json"
    output.write_bytes(b"immutable")
    with pytest.raises(ValueError, match="collision"):
        export(tmp_path)
    assert not (tmp_path / "primary").exists()
    assert output.read_bytes() == b"immutable"


def test_no_nested_or_protected_outputs(tmp_path):
    registration = fixture_registration()
    for backup in (tmp_path / "primary" / "child", tmp_path / "prospective-holdout"):
        with pytest.raises(ValueError):
            m.export_fixture_observation(
                registration,
                lambda: observation_input(registration),
                tmp_path / "primary",
                backup,
                phase="before",
                run_id="fixture-run",
                challenge="fixture-challenge",
                earliest=registration["support_end"],
                latest=registration["support_end"] + 20,
            )


def test_cli_fixture_and_rejection_without_echoing_input(tmp_path, capsys):
    registration = fixture_registration()
    reg_path, input_path = tmp_path / "registration.json", tmp_path / "observation.json"
    reg_path.write_bytes(b.canonical(registration))
    input_path.write_bytes(b.canonical(observation_input(registration)))
    argv = [
        "fixture",
        "--registration",
        str(reg_path),
        "--registration-sha256",
        b.file_digest(reg_path),
        "--input",
        str(input_path),
        "--input-sha256",
        b.file_digest(input_path),
        "--primary",
        str(tmp_path / "primary"),
        "--backup",
        str(tmp_path / "backup"),
        "--run-id",
        "fixture-run",
        "--challenge",
        "fixture-challenge",
        "--phase",
        "before",
        "--earliest",
        str(registration["support_end"]),
        "--latest",
        str(registration["support_end"] + 20),
    ]
    assert main(argv) == 0
    assert json.loads(capsys.readouterr().out)["live_proof"] is False
    argv[-1] = "0"
    assert main(argv) == 2
    assert "Metadata export rejected" in capsys.readouterr().err


def test_cli_has_no_live_mode():
    with pytest.raises(SystemExit) as result:
        main(["live"])
    assert result.value.code == 2


@pytest.mark.parametrize(
    "name", [".env", ".env.production", "settings.yaml", "credential.key"]
)
def test_sensitive_path_rejected_before_read(tmp_path, name):
    # The file is intentionally absent: rejection must precede stat/read.
    with pytest.raises(ValueError, match="Sensitive"):
        m.read_fixture_document(tmp_path / name, "a" * 64)


def test_mirror_write_failure_does_not_ack_export(tmp_path, monkeypatch):
    def fail(*args):
        raise OSError("synthetic disk failure")

    monkeypatch.setattr(b, "mirrored_write", fail)
    with pytest.raises(OSError):
        export(tmp_path)
    assert not (tmp_path / "primary" / "fixture-before-export-receipt.json").exists()


def test_after_envelope_has_own_phase_and_fresh_observation(tmp_path):
    registration = fixture_registration()
    document = observation_input(registration, "after")
    result = export(
        tmp_path,
        registration,
        document,
        phase="after",
        earliest=registration["support_end"] + 20,
        latest=registration["support_end"] + 40,
    )
    assert result["observation"]["name"] == "fixture-after-observation.json"
    document["observation"]["observations"][0]["observed_at"] = registration[
        "support_end"
    ]
    with pytest.raises(ValueError, match="Stale"):
        export(
            tmp_path / "stale",
            registration,
            document,
            phase="after",
            earliest=registration["support_end"] + 20,
            latest=registration["support_end"] + 40,
        )


def component_inputs(registration):
    def component(kind, value):
        return {
            "schema": m.COMPONENT_SCHEMA,
            "provenance": "synthetic_fixture",
            "kind": kind,
            "value": value,
        }

    return (
        component("core", copy.deepcopy(registration["source_proof"])),
        component(
            "configuration", [{"name": "synthetic-native-config", "sha256": "a" * 64}]
        ),
        component(
            "observations",
            [
                {
                    "name": "synthetic-k8s-observation",
                    "uid": "duid",
                    "binding_sha256": b.digest(registration["source_proof"]),
                    "configuration_sha256": "a" * 64,
                }
            ],
        ),
    )


def build(registration, components=None, ticks=None, phase="before", previous=None):
    components = components or component_inputs(registration)
    ticks = iter(
        ticks or [registration["support_end"] + 10, registration["support_end"] + 11]
    )
    return m.build_fixture_document(
        registration,
        lambda: components[0],
        lambda: components[1],
        lambda: components[2],
        phase=phase,
        run_id="fixture-run",
        challenge="fixture-challenge",
        earliest=registration["support_end"],
        latest=registration["support_end"] + 40,
        clock=lambda: next(ticks),
        previous_observation=previous,
    )


def test_builder_derives_envelope_and_reads_separate_components():
    registration = fixture_registration()
    document = build(registration)
    envelope = document["observation"]
    assert envelope["registration_sha256"] == b.digest(registration)
    assert envelope["window"] == {
        "start": registration["support_start"],
        "end": registration["support_end"],
    }
    assert envelope["captured_at"] == registration["support_end"] + 11
    assert (
        envelope["observations"][0]["observed_at"] == registration["support_end"] + 10
    )
    assert "captured_at" not in component_inputs(registration)[0]


@pytest.mark.parametrize(
    "change",
    [
        lambda c: c[0].update(token="synthetic"),
        lambda c: c[1]["value"][0].update(raw_config="synthetic"),
        lambda c: c[2]["value"][0].update(env="synthetic"),
        lambda c: c[2]["value"][0].update(uid="wrong"),
        lambda c: c[2]["value"][0].update(binding_sha256="b" * 64),
        lambda c: c[2]["value"][0].update(configuration_sha256="b" * 64),
        lambda c: c[2].update(provenance="live"),
    ],
)
def test_builder_rejects_sensitive_fields_and_bad_independent_receipts(change):
    registration = fixture_registration()
    components = component_inputs(registration)
    change(components)
    with pytest.raises(ValueError):
        build(registration, components)


def test_builder_after_requires_before_and_new_observation_identity():
    registration = fixture_registration()
    before = build(registration)["observation"]
    with pytest.raises(ValueError, match="Before"):
        build(registration, phase="after")
    with pytest.raises(ValueError, match="Copied"):
        build(registration, phase="after", previous=before)
    after = build(
        registration,
        phase="after",
        previous=before,
        ticks=[registration["support_end"] + 20, registration["support_end"] + 21],
    )["observation"]
    assert after["observations"][0]["sha256"] != before["observations"][0]["sha256"]
    assert after["proof"] == before["proof"]


def test_builder_backwards_clock_rejected():
    registration = fixture_registration()
    with pytest.raises(ValueError):
        build(
            registration,
            ticks=[registration["support_end"] + 11, registration["support_end"] + 10],
        )


def test_cli_assembles_components_without_complete_envelope(tmp_path, capsys):
    registration = fixture_registration()
    reg_path = tmp_path / "registration.json"
    reg_path.write_bytes(b.canonical(registration))
    args = [
        "assemble-fixture",
        "--registration",
        str(reg_path),
        "--registration-sha256",
        b.file_digest(reg_path),
        "--primary",
        str(tmp_path / "primary"),
        "--backup",
        str(tmp_path / "backup"),
        "--phase",
        "before",
        "--run-id",
        "fixture-run",
        "--challenge",
        "fixture-challenge",
        "--earliest",
        str(registration["support_end"]),
        "--latest",
        str(registration["support_end"] + 40),
        "--fixture-clock",
        str(registration["support_end"] + 10),
    ]
    for name, component in zip(
        ("core", "configuration", "observations"),
        component_inputs(registration),
        strict=True,
    ):
        path = tmp_path / f"{name}.json"
        path.write_bytes(b.canonical(component))
        args.extend([f"--{name}", str(path), f"--{name}-sha256", b.file_digest(path)])
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["live_proof"] is False
    envelope = json.loads(
        (tmp_path / "primary" / "fixture-before-observation.json").read_bytes()
    )
    assert envelope["captured_at"] > envelope["observations"][0]["observed_at"]


def test_input_growth_cannot_allocate_unbounded_or_parse_oversize(
    tmp_path, monkeypatch
):
    path = tmp_path / "synthetic.json"
    path.write_bytes(b"{}")
    original_open = Path.open
    sizes = []

    class GrowingInput(io.BytesIO):
        def read(self, size=-1):
            sizes.append(size)
            assert size == m.MAX_DOCUMENT_BYTES + 1
            return super().read(size)

    def source_open(self, *args, **kwargs):
        if self == path:
            return GrowingInput(b" " * (m.MAX_DOCUMENT_BYTES + 10))
        return original_open(self, *args, **kwargs)

    def no_parse(*args, **kwargs):
        raise AssertionError("Oversize input must be rejected before parsing")

    monkeypatch.setattr(Path, "open", source_open)
    monkeypatch.setattr(b.json, "loads", no_parse)
    with pytest.raises(ValueError, match="budget"):
        m.read_fixture_document(path, "a" * 64)
    assert sizes == [m.MAX_DOCUMENT_BYTES + 1]


def test_collision_growth_rejected_before_any_mirror_write(tmp_path, monkeypatch):
    primary = tmp_path / "primary"
    primary.mkdir()
    collision = primary / "fixture-before-observation.json"
    collision.write_bytes(b"{}")
    original_open = Path.open
    sizes = []

    class GrowingCollision(io.BytesIO):
        def read(self, size=-1):
            sizes.append(size)
            assert size == m.MAX_DOCUMENT_BYTES + 1
            return super().read(size)

    def source_open(self, *args, **kwargs):
        if self == collision:
            return GrowingCollision(b" " * (m.MAX_DOCUMENT_BYTES + 10))
        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", source_open)
    with pytest.raises(ValueError, match="too large"):
        export(tmp_path)
    assert sizes == [m.MAX_DOCUMENT_BYTES + 1]
    assert not (tmp_path / "backup").exists()


def test_generated_after_accepts_before_observed_inside_support_window():
    registration = fixture_registration()
    core, configuration, observations = component_inputs(registration)
    times = iter(
        [registration["support_start"] + 10, registration["support_start"] + 11]
    )
    before = m.build_fixture_document(
        registration,
        lambda: core,
        lambda: configuration,
        lambda: observations,
        phase="before",
        run_id="fixture-run",
        challenge="fixture-challenge",
        earliest=registration["approved_at"],
        latest=registration["support_end"],
        clock=lambda: next(times),
    )["observation"]
    assert before["captured_at"] < registration["support_end"]
    after = build(registration, phase="after", previous=before)["observation"]
    assert after["captured_at"] > before["captured_at"]


def test_generated_receipt_digest_includes_phase_run_challenge_and_binding():
    registration = fixture_registration()
    document = build(registration)
    envelope = document["observation"]
    record = component_inputs(registration)[2]["value"][0]
    expected = b.digest(
        {
            "phase": "before",
            "run_id": "fixture-run",
            "challenge": "fixture-challenge",
            "window_id": registration["window_id"],
            "registration_sha256": b.digest(registration),
            "record": record,
            "observed_at": registration["support_end"] + 10,
        }
    )
    assert envelope["observations"][0]["sha256"] == expected
