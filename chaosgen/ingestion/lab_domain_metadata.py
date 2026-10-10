"""Fixture-only source metadata exporter; no live observation adapter exists.

The exporter validates separately supplied synthetic observations. Hashing this
document proves integrity only: it cannot establish source freshness, identity,
unsampled telemetry, or independent observation of a live system.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from chaosgen.ingestion import lab_domain_bundle as bundle

MAX_DOCUMENT_BYTES = 2**20
INPUT_SCHEMA = "lab-domain-source-input/1"
COMPONENT_SCHEMA = "lab-domain-metadata-component/1"


def read_fixture_document(path, expected_sha256):
    """Read one explicitly named, hash-bound, bounded synthetic document."""
    source = bundle.safe_folder(path)
    forbidden = {
        ".env",
        "settings.yaml",
        "config",
        "credentials",
        "id_rsa",
        "id_ed25519",
    }
    if any(
        part.lower() in forbidden or part.lower().startswith(".env.")
        for part in source.parts
    ) or source.suffix.lower() in {".pem", ".key"}:
        raise ValueError("Sensitive metadata input path")
    return bundle.read_hashed_json(
        source, expected_sha256, maximum_bytes=MAX_DOCUMENT_BYTES
    )


def _component(read, kind):
    document = read()
    if (
        not isinstance(document, dict)
        or set(document) != {"schema", "provenance", "kind", "value"}
        or document["schema"] != COMPONENT_SCHEMA
        or document["provenance"] != "synthetic_fixture"
        or document["kind"] != kind
    ):
        raise ValueError("Closed synthetic metadata component required")
    if len(bundle.canonical(document)) > MAX_DOCUMENT_BYTES:
        raise ValueError("Metadata byte budget exceeded")
    return document["value"]


def build_fixture_document(
    registration,
    read_core,
    read_configuration,
    read_observations,
    *,
    phase,
    run_id,
    challenge,
    earliest,
    latest,
    clock=time.time,
    previous_observation=None,
):
    """Construct an envelope without operator-authored envelope JSON.

    Readers provide separately acquired sanitized synthetic components; timestamps,
    registration/window binding and observation receipt hashes are generated here.
    These fixture readers are not K8s/VM acquisition adapters. A static document
    cannot become genuine live proof merely by calling this builder.
    """
    if registration.get("context") != "fixture":
        raise PermissionError("Live metadata acquisition adapter is not implemented")
    from chaosgen.ingestion.lab_domain_source import (
        bounded_name,
        sha256,
        timestamp,
        validate_core,
        validate_observation,
    )

    if phase not in {"before", "after"}:
        raise ValueError("Source observation phase mismatch")
    bounded_name(run_id)
    bounded_name(challenge)
    proof = validate_core(_component(read_core, "core"))
    if proof != registration["source_proof"]:
        raise ValueError("Separately read core differs from registered source")
    configuration = _component(read_configuration, "configuration")
    if (
        not isinstance(configuration, list)
        or not configuration
        or len(configuration) > 64
    ):
        raise ValueError("Bounded configuration references required")
    config_hashes = set()
    for entry in configuration:
        if not isinstance(entry, dict) or set(entry) != {"name", "sha256"}:
            raise ValueError("Closed configuration reference required")
        bounded_name(entry["name"])
        config_hashes.add(sha256(entry["sha256"]))
    records = _component(read_observations, "observations")
    if not isinstance(records, list) or not records or len(records) > 64:
        raise ValueError("Bounded independent observation records required")
    receipts = []
    uids = {x["entity_uid"] for x in proof["identity_metadata"].values()}
    for owner in proof["ownership"].values():
        uids.update(
            owner["binding"][key]
            for key in ("pod_uid", "replicaset_uid", "deployment_uid")
        )
    for record in records:
        if not isinstance(record, dict) or set(record) != {
            "name",
            "uid",
            "binding_sha256",
            "configuration_sha256",
        }:
            raise ValueError("Closed independent observation record required")
        bounded_name(record["name"])
        bounded_name(record["uid"])
        if (
            record["uid"] not in uids
            or sha256(record["binding_sha256"]) != bundle.digest(proof)
            or sha256(record["configuration_sha256"]) not in config_hashes
        ):
            raise ValueError("Independent observation UID/binding/config mismatch")
        observed_at = timestamp(clock())
        receipts.append(
            {
                "name": record["name"],
                "sha256": bundle.digest(
                    {
                        "phase": phase,
                        "run_id": run_id,
                        "challenge": challenge,
                        "window_id": registration["window_id"],
                        "registration_sha256": bundle.digest(registration),
                        "record": record,
                        "observed_at": observed_at,
                    }
                ),
                "observed_at": observed_at,
            }
        )
    envelope = {
        "schema": "lab-domain-source-observation/1",
        "phase": phase,
        "window_id": registration["window_id"],
        "run_id": run_id,
        "registration_sha256": bundle.digest(registration),
        "window": {
            "start": registration["support_start"],
            "end": registration["support_end"],
        },
        "challenge": challenge,
        "captured_at": timestamp(clock()),
        "proof": proof,
        "configuration_evidence": configuration,
        "observations": receipts,
    }
    validate_observation(
        envelope,
        registration,
        phase=phase,
        run_id=run_id,
        challenge=challenge,
        earliest=earliest,
        latest=latest,
    )
    if phase == "after":
        if previous_observation is None:
            raise ValueError("Before observation required for generated after envelope")
        validate_observation(
            previous_observation,
            registration,
            phase="before",
            run_id=run_id,
            challenge=challenge,
            earliest=registration["approved_at"],
            latest=envelope["captured_at"],
        )
        if envelope["captured_at"] <= previous_observation["captured_at"] or {
            x["sha256"] for x in receipts
        } & {x["sha256"] for x in previous_observation["observations"]}:
            raise ValueError("Copied or nonfresh after observation")
    return {
        "schema": INPUT_SCHEMA,
        "provenance": "synthetic_fixture",
        "observation": envelope,
    }


def export_fixture_observation(
    registration,
    read_document: Callable[[], dict],
    primary,
    backup,
    *,
    phase,
    run_id,
    challenge,
    earliest,
    latest,
):
    """Export synthetic metadata through the same strict observation contract.

    A real export requires an independently authorized collection adapter. This
    function never upgrades an operator assertion or static proof to live proof.
    """
    if registration.get("context") != "fixture":
        raise PermissionError("Only synthetic fixture metadata export is implemented")
    from chaosgen.ingestion.lab_domain_source import validate_observation

    document = read_document()
    if (
        not isinstance(document, dict)
        or set(document) != {"schema", "provenance", "observation"}
        or document["schema"] != INPUT_SCHEMA
        or document["provenance"] != "synthetic_fixture"
    ):
        raise ValueError("Explicit synthetic observation input required")
    if len(bundle.canonical(document)) > MAX_DOCUMENT_BYTES:
        raise ValueError("Metadata byte budget exceeded")
    envelope = validate_observation(
        document["observation"],
        registration,
        phase=phase,
        run_id=run_id,
        challenge=challenge,
        earliest=earliest,
        latest=latest,
    )
    primary, backup = bundle.safe_folder(primary), bundle.safe_folder(backup)
    if primary == backup or primary in backup.parents or backup in primary.parents:
        raise ValueError("Distinct nonnested fixture mirrors required")
    envelope_name = f"fixture-{phase}-observation.json"
    receipt_name = f"fixture-{phase}-export-receipt.json"
    receipt = {
        "schema": "lab-domain-metadata-export-receipt/1",
        "provenance": "synthetic_fixture",
        "observation": {"name": envelope_name, "sha256": bundle.digest(envelope)},
        "input_sha256": bundle.digest(document),
        "exporter_sha256": bundle.file_digest(__file__),
        "live_adapters_implemented": False,
        "live_proof": False,
        "scoring_allowed": False,
        "fit_certified": False,
        "limitation": "Synthetic fixture only; hashes do not attest live source observations.",
    }
    # Validate every existing output before writing either mirror. Partial disk
    # failures remain visible; no success receipt is returned on write failure.
    outputs = {envelope_name: envelope, receipt_name: receipt}
    for root in (primary, backup):
        for name, value in outputs.items():
            path = root / name
            if path.exists():
                with path.open("rb") as handle:
                    payload = handle.read(MAX_DOCUMENT_BYTES + 1)
                if len(payload) > MAX_DOCUMENT_BYTES:
                    raise ValueError("Existing metadata output too large")
                if payload != bundle.canonical(value):
                    raise ValueError("Immutable metadata output collision")
    for name, value in outputs.items():
        bundle.mirrored_write(primary, backup, name, value)
    return receipt
