"""Strict, bounded reader for operator supplied sanitized source observations.

Hashes bind bytes; they do not authenticate an operator's assertion or establish
historical health. Observation hashes identify independently timestamped receipt
bytes (including phase/run/binding/read time), never merely stable metadata.
This module never discovers credentials or contacts a source.
"""

from __future__ import annotations

import math
import re
from pathlib import Path

from chaosgen.ingestion import lab_domain_bundle as b

SCHEMA = "lab-domain-source-observation/1"
FIELDS = {
    "schema",
    "phase",
    "window_id",
    "run_id",
    "registration_sha256",
    "window",
    "challenge",
    "captured_at",
    "proof",
    "configuration_evidence",
    "observations",
}
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
SHA = re.compile(r"[0-9a-f]{64}\Z")
LABELS = {
    "__name__",
    "job",
    "instance",
    "service_name",
    "service_namespace",
    "service",
    "namespace",
    "cluster",
    "container",
    "pod",
    "http_status",
    "http_response_status_code",
    "status_code",
    "span_kind",
}


def bounded_name(value):
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise ValueError("Invalid bounded metadata name")
    return value


def sha256(value):
    if not isinstance(value, str) or not SHA.fullmatch(value):
        raise ValueError("Invalid SHA256 reference")
    return value


def timestamp(value):
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
    ):
        raise ValueError("Finite UTC epoch timestamp required")
    return value


def _labels(labels):
    if not isinstance(labels, dict) or not labels or set(labels) - LABELS:
        raise ValueError("Bounded source labels required")
    for key, value in labels.items():
        bounded_name(key)
        bounded_name(value)


def validate_core(proof):
    if not isinstance(proof, dict) or set(proof) != {
        "namespace",
        "source_fingerprint",
        "ownership",
        "identity_metadata",
        "native_http_unsampled",
        "http_source",
        "pipeline_labels",
    }:
        raise ValueError("Closed source proof schema required")
    bounded_name(proof["namespace"])
    bounded_name(proof["source_fingerprint"])
    if proof["native_http_unsampled"] is not True:
        raise ValueError("Native HTTP unsampled evidence required")
    _labels(proof["pipeline_labels"])
    http = proof["http_source"]
    if not isinstance(http, dict) or set(http) != {"labels", "http_status_label"}:
        raise ValueError("Closed HTTP source schema required")
    _labels(http["labels"])
    bounded_name(http["http_status_label"])
    identities = proof["identity_metadata"]
    owners = proof["ownership"]
    if not isinstance(identities, dict) or not identities or len(identities) > 128:
        raise ValueError("Bounded entity identities required")
    if not isinstance(owners, dict) or not owners or len(owners) > 512:
        raise ValueError("Bounded UID ownership required")
    for name, identity in identities.items():
        bounded_name(name)
        if set(identity) != {
            "entity_uid",
            "namespace",
            "kind",
            "cluster_fingerprint",
            "source_fingerprint",
            "entity_key",
        }:
            raise ValueError("Closed entity identity schema required")
        for field in set(identity) - {"entity_key"}:
            bounded_name(identity[field])
        if (
            identity["kind"] != "Deployment"
            or identity["namespace"] != proof["namespace"]
            or identity["source_fingerprint"] != proof["source_fingerprint"]
        ):
            raise ValueError("Entity binding mismatch")
        if (
            identity["entity_key"]
            != f"{proof['namespace']}/Deployment/{name}/{identity['entity_uid']}"
        ):
            raise ValueError("Entity UID key mismatch")
    for pod, owner in owners.items():
        bounded_name(pod)
        if set(owner) != {"deployment", "matched_owner_slots", "binding"}:
            raise ValueError("Closed ownership schema required")
        if (
            type(owner["matched_owner_slots"]) is not int
            or owner["matched_owner_slots"] < 0
        ):
            raise ValueError("Invalid ownership evidence count")
        binding = owner["binding"]
        if set(binding) != {
            "pod_uid",
            "replicaset",
            "replicaset_uid",
            "deployment_uid",
        }:
            raise ValueError("Complete UID chain required")
        for value in binding.values():
            bounded_name(value)
        entity = identities.get(owner["deployment"])
        if not entity or entity["entity_uid"] != binding["deployment_uid"]:
            raise ValueError("Pod ownership does not match Deployment UID")
    return proof


def validate_observation(
    envelope, registration, *, phase, run_id, challenge, earliest, latest
):
    if (
        not isinstance(envelope, dict)
        or set(envelope) != FIELDS
        or envelope["schema"] != SCHEMA
    ):
        raise ValueError("Closed observation envelope schema required")
    if phase not in ("before", "after") or envelope["phase"] != phase:
        raise ValueError("Source observation phase mismatch")
    for key in ("window_id", "run_id", "challenge"):
        bounded_name(envelope[key])
    if (
        envelope["run_id"] != run_id
        or envelope["challenge"] != challenge
        or envelope["window_id"] != registration["window_id"]
        or envelope["registration_sha256"] != b.digest(registration)
        or envelope["window"]
        != {"start": registration["support_start"], "end": registration["support_end"]}
    ):
        raise ValueError("Observation run/window/challenge binding mismatch")
    captured = timestamp(envelope["captured_at"])
    if not timestamp(earliest) <= captured <= timestamp(latest):
        raise ValueError("Stale or premature source observation")
    if registration["context"] != "fixture" and captured < b.PROTECTED[-1][1]:
        raise ValueError("Source observation overlaps protected holdout")
    validate_core(envelope["proof"])
    if envelope["proof"] != registration["source_proof"]:
        raise ValueError("Source/UID/pipeline observation mismatch")
    for field in ("configuration_evidence", "observations"):
        entries = envelope[field]
        if not isinstance(entries, list) or not entries or len(entries) > 64:
            raise ValueError("Bounded independent source references required")
        seen, receipt_hashes = set(), set()
        for entry in entries:
            required = {"name", "sha256"} | (
                {"observed_at"} if field == "observations" else set()
            )
            if not isinstance(entry, dict) or set(entry) != required:
                raise ValueError("Closed source reference schema required")
            name = bounded_name(entry["name"])
            sha256(entry["sha256"])
            if name in seen:
                raise ValueError("Duplicate source reference")
            seen.add(name)
            if field == "observations":
                if entry["sha256"] in receipt_hashes:
                    raise ValueError("Duplicate independent observation receipt")
                receipt_hashes.add(entry["sha256"])
            if (
                field == "observations"
                and not earliest <= timestamp(entry["observed_at"]) <= captured
            ):
                raise ValueError("Stale independent observation receipt")
    return envelope


def read_observation(path, expected_sha256, registration, **context):
    path = safe_input_path(path)
    sha256(expected_sha256)
    return validate_observation(
        b.read_hashed_json(path, expected_sha256, maximum_bytes=2**20),
        registration,
        **context,
    )


def safe_input_path(path):
    path = b.safe_folder(Path(path))
    if path.name.lower().startswith(".env") or path.name.lower() in {
        "settings.yaml",
        "settings.yml",
        "config.yaml",
        "config.yml",
    }:
        raise ValueError("Secret-bearing configuration path prohibited")
    return path


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON object key")
        result[key] = value
    return result
