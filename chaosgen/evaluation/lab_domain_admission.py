"""Pure fixture admission checks, with injected MOCK signature verification only.

No file/transport/model adapter is provided. A successful result never grants
real authentication, CLEAN, capture, model loading, scoring or fault authority.
The existing consumer, fixture guards and strict certification remain separate.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from typing import Protocol

MAX_BYTES = 2**20
MAX_GAP_US = 240_000_000
REAL_CANDIDATE = "527b58b50c1d6e603f061c19434b8b7c4e443c87a0ee42a91cddf6d682882c4c"
DOMAINS = {
    "registration": b"ChaosGen DEMO registration v1\0",
    "event_projection": b"ChaosGen DEMO event projection v1\0",
}
EVENT_PHASES = {
    "approved": ["intent"],
    "inject_started": ["dispatch_started"],
    "inject_finished": ["effect_confirmed", "cleanup_requested"],
    "rollback": ["cleanup_requested"],
    "ssh_host_action": ["cleanup_requested"],
    "queued": ["intent"],
    "rejected": ["intent", "aborted"],
    "llm_resolve": ["intent"],
}
TRANSITIONS = {
    None: {"intent"}, "intent": {"dispatch_started", "aborted"},
    "dispatch_started": {"effect_confirmed", "receipt_uncertain", "cleanup_requested"},
    "effect_confirmed": {"cleanup_requested"},
    "receipt_uncertain": {"effect_confirmed", "cleanup_requested"},
    "cleanup_requested": {"cleanup_confirmed"},
    "cleanup_confirmed": {"complete"}, "complete": set(), "aborted": set(),
}
IDENTITY_FIELDS = {
    "connect_id", "cluster_fingerprint", "source_fingerprint", "boundary_fingerprint",
    "boundary_manifest_sha256", "namespace", "entity_name", "entity_uid", "entity_key",
    "pod_uid", "replicaset_uid", "container_id", "node_uid", "target_sha256",
}
PIN_FIELDS = {
    "registration_sha256", "code_sha256", "policy_sha256", "model_sha256",
    "threshold_sha256", "candidate_manifest_sha256", "mapping_sha256", "projector_sha256",
}
PREREQUISITES = {
    "d1_sha256", "d2_sha256", "source_contract_sha256", "amendment_sha256",
    "freeze_release_sha256",
}
REGISTRATION_FIELDS = {
    "schema", "provenance", "session_id", "attempt", "actor", "identity",
    "approved_at_us", "expires_at_us", "support_start_us", "support_end_us",
    "fault_start_us", "fault_end_us", "cleanup_events", "prerequisites",
} | PIN_FIELDS


class FixtureSignatureVerifier(Protocol):
    """Injected fixture double; not a production cryptographic trust interface."""

    provenance: str

    def verify(self, public_key: bytes, signature: bytes, message: bytes) -> bool:
        """Return exactly True only for an explicitly registered fake signature."""


def _guard():
    if (getattr(sys, "_repository_synthetic_guard", False) is not True
            or not getattr(sys, "_repository_synthetic_run", None)):
        raise PermissionError("Repository synthetic runner required")


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def _closed(value, keys):
    if type(value) is not dict or set(value) != keys:
        raise ValueError("Closed fixture schema required")
    return value


def _hash(value):
    if type(value) is not str or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("Exact SHA256 reference required")
    return value


def _integer(value):
    if type(value) is not int or not 0 <= value <= 2**63 - 1:
        raise ValueError("Nonnegative integer microsecond/count required")
    return value


def _name(value):
    if type(value) is not str or not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,256}", value):
        raise ValueError("Bounded fixture identity required")
    return value


def _fixture(value, schema):
    if value.get("schema") != schema or value.get("provenance") != "synthetic_fixture":
        raise PermissionError("Synthetic fixture documents only")


def _bounded(value):
    if len(canonical(value)) > MAX_BYTES:
        raise ValueError("Fixture byte budget exceeded")


def _identity(value):
    _closed(value, IDENTITY_FIELDS)
    for key, item in value.items():
        (_hash if key.endswith("_sha256") else _name)(item)
    if value["entity_key"] != (
        f"{value['namespace']}/Deployment/{value['entity_name']}/{value['entity_uid']}"
    ):
        raise ValueError("Entity UID key mismatch")


def verify_fixture_document(payload, envelope, *, purpose, expected_sha256,
                            public_key, trusted_key_id, verifier):
    """Check canonical bytes/bindings and invoke a fixture verifier, without I/O."""
    _guard()
    if type(payload) is not bytes or not 0 < len(payload) <= MAX_BYTES:
        raise ValueError("Bounded canonical fixture bytes required")
    _closed(envelope, {"schema", "purpose", "key_id", "payload_sha256", "signature_hex"})
    if (purpose not in DOMAINS or envelope["schema"] != "lab-domain-owner-signature/1"
            or envelope["purpose"] != purpose):
        raise PermissionError("Signature purpose/domain mismatch")
    if type(public_key) is not bytes or len(public_key) != 32:
        raise ValueError("Pinned 32-byte fixture public key required")
    key_id = hashlib.sha256(public_key).hexdigest()
    actual_hash = hashlib.sha256(payload).hexdigest()
    if (_hash(trusted_key_id) != key_id or envelope["key_id"] != key_id
            or _hash(expected_sha256) != actual_hash or envelope["payload_sha256"] != actual_hash):
        raise PermissionError("Signature key/payload binding mismatch")
    signature = envelope["signature_hex"]
    if type(signature) is not str or not re.fullmatch(r"[0-9a-f]{128}", signature):
        raise ValueError("64-byte detached fixture signature required")

    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("Duplicate JSON key")
            result[key] = value
        return result

    def invalid(_):
        raise ValueError("Nonfinite JSON")

    document = json.loads(payload, object_pairs_hook=pairs, parse_constant=invalid)
    if (type(document) is not dict or document.get("provenance") != "synthetic_fixture"
            or canonical(document) != payload):
        raise PermissionError("Canonical synthetic fixture document required")
    if getattr(verifier, "provenance", None) != "synthetic_fixture":
        raise PermissionError("Explicit fixture verifier required")
    try:
        accepted = verifier.verify(public_key, bytes.fromhex(signature),
                                   DOMAINS[purpose] + bytes.fromhex(actual_hash))
    except Exception:
        raise PermissionError("Fixture verifier failed closed") from None
    if accepted is not True:
        raise PermissionError("Fixture signature rejected")
    return document


def _registration(registration, expected_identity, now_us):
    _closed(registration, REGISTRATION_FIELDS)
    _fixture(registration, "lab-domain-admission-fixture/1")
    _identity(registration["identity"])
    _identity(expected_identity)
    if registration["identity"] != expected_identity:
        raise PermissionError("Registered identity mismatch")
    for key in PIN_FIELDS:
        _hash(registration[key])
    if registration["candidate_manifest_sha256"] == REAL_CANDIDATE:
        raise PermissionError("Real candidate is outside fixture scope")
    for key in ("session_id", "actor"):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", _name(registration[key])):
            raise ValueError("Bounded session/actor required")
    if registration["attempt"] not in {"A1", "A2"}:
        raise PermissionError("Only A1 and A2 exist")
    approved, expiry, start, end, fault_start, fault_end = (
        _integer(registration[key]) for key in (
            "approved_at_us", "expires_at_us", "support_start_us", "support_end_us",
            "fault_start_us", "fault_end_us",
        )
    )
    if not (approved < start < fault_start < fault_end < end <= expiry
            and approved <= _integer(now_us) <= expiry):
        raise PermissionError("Expired/backdated or invalid fixture window")
    if fault_end - fault_start != 600_000_000:
        raise PermissionError("Registered fixture design requires 600-second fault")
    if fault_start - start < 660_000_000 or end - fault_end < 660_000_000:
        raise PermissionError("Full 660-second pre-support/recovery required")
    cleanup = registration["cleanup_events"]
    if (type(cleanup) is not list or not 1 <= len(cleanup) <= 2
            or len(set(cleanup)) != len(cleanup)
            or set(cleanup) - {"rollback", "ssh_host_action"}):
        raise PermissionError("Exact cleanup event allowlist required")
    _closed(registration["prerequisites"], PREREQUISITES)
    for value in registration["prerequisites"].values():
        _hash(value)


def frozen_group_hash(registration):
    """Fixture group identity excludes only attempt/window-specific bindings."""
    _guard()
    fields = {"session_id", "actor", "identity", "cleanup_events", "prerequisites"}
    fields |= PIN_FIELDS - {"registration_sha256"}
    return digest({key: registration[key] for key in fields})


def _mapping(registration, mapping):
    _closed(mapping, {"schema", "audit_schema_version", "journal_schema", "projector_sha256", "rules"})
    if (mapping["schema"] != "lab-domain-demo-event-map/1"
            or type(mapping["audit_schema_version"]) is not int or mapping["audit_schema_version"] != 1
            or mapping["journal_schema"] != "demo-local-journal/1"
            or mapping["rules"] != EVENT_PHASES
            or mapping["projector_sha256"] != registration["projector_sha256"]
            or digest(mapping) != registration["mapping_sha256"]):
        raise PermissionError("Pinned event mapping/version/projector mismatch")


def _journal(records):
    if type(records) is not list or not 1 <= len(records) <= 256:
        raise ValueError("Bounded journal chain required")
    phase, prior_hash, prior_time, owned_uid = None, None, -1, None
    for index, record in enumerate(records):
        _closed(record, {"sequence", "previous_sha256", "timestamp_us", "phase", "cr_uid",
                         "evidence_hashes", "record_sha256"})
        body = {key: value for key, value in record.items() if key != "record_sha256"}
        if (_integer(record["sequence"]) != index or record["previous_sha256"] != prior_hash
                or _hash(record["record_sha256"]) != digest(body)
                or record["phase"] not in TRANSITIONS[phase]
                or _integer(record["timestamp_us"]) < prior_time):
            raise PermissionError("Journal chain/state/clock mismatch")
        evidence = record["evidence_hashes"]
        if type(evidence) is not list or len(evidence) > 64 or len(set(evidence)) != len(evidence):
            raise ValueError("Bounded unique receipt references required")
        for value in evidence:
            _hash(value)
        if record["cr_uid"] is not None:
            _name(record["cr_uid"])
            if owned_uid is not None and record["cr_uid"] != owned_uid:
                raise PermissionError("Owned CR identity drift")
            owned_uid = record["cr_uid"]
        elif owned_uid is not None:
            raise PermissionError("Owned CR identity disappeared")
        if record["phase"] in {"effect_confirmed", "cleanup_confirmed"} and not (owned_uid and evidence):
            raise PermissionError("Independent effect/stop receipt required")
        if record["phase"] == "complete" and not evidence:
            raise PermissionError("Recovery receipt required")
        if record["phase"] == "receipt_uncertain":
            raise PermissionError("Uncertain dispatch cannot become admitted")
        prior_hash, prior_time, phase = record["record_sha256"], record["timestamp_us"], record["phase"]
    if phase != "complete":
        raise PermissionError("Completed owned cleanup/recovery required")


def _events(registration, projection):
    records, events = projection["journal"], projection["events"]
    _journal(records)
    for record in records:
        stamp, phase = record["timestamp_us"], record["phase"]
        if (not registration["approved_at_us"] <= stamp <= registration["support_end_us"]
                or (phase == "dispatch_started" and not registration["fault_start_us"] <= stamp < registration["fault_end_us"])
                or (phase in {"effect_confirmed", "cleanup_requested", "cleanup_confirmed", "complete"}
                    and stamp < registration["fault_start_us"])):
            raise PermissionError("Journal action outside registered phase/window")
    if type(events) is not list or not 1 <= len(events) <= 1024:
        raise ValueError("Bounded event projection required")
    audit = _closed(projection["audit"], {
        "start_us", "end_us", "start_size", "end_size", "previous_sha256",
        "prefix_sha256", "head_sha256", "malformed_delta", "accounted_event_ids",
    })
    if (not _integer(audit["start_us"]) <= registration["support_start_us"]
            or not _integer(audit["end_us"]) >= registration["support_end_us"]
            or _integer(audit["end_size"]) < _integer(audit["start_size"])
            or _integer(audit["malformed_delta"]) != 0
            or _hash(audit["previous_sha256"]) != _hash(audit["prefix_sha256"])):
        raise PermissionError("Audit completeness/ancestry mismatch")
    _hash(audit["head_sha256"])
    ids, actions, kinds = set(), set(), set()
    prior_time = -1
    for event in events:
        _closed(event, {"event_id", "action_id", "kind", "actor", "target_sha256",
                        "registration_sha256", "timestamp_us", "journal_sequence", "receipt_sha256", "outcome"})
        kind, event_id = event["kind"], _name(event["event_id"])
        stamp, sequence = _integer(event["timestamp_us"]), _integer(event["journal_sequence"])
        if (kind not in EVENT_PHASES or sequence >= len(records)
                or records[sequence]["phase"] not in EVENT_PHASES[kind]
                or event["actor"] != registration["actor"]
                or event["target_sha256"] != registration["identity"]["target_sha256"]
                or event["registration_sha256"] != registration["registration_sha256"]
                or not audit["start_us"] <= stamp <= audit["end_us"] or stamp < prior_time
                or event["outcome"] != "success" or event_id in ids):
            raise PermissionError("Unexpected/rebound/unordered event")
        if kind in {"rollback", "ssh_host_action"} and kind not in registration["cleanup_events"]:
            raise PermissionError("Unregistered cleanup action")
        if kind == "inject_started" and not registration["fault_start_us"] <= stamp < registration["fault_end_us"]:
            raise PermissionError("Dispatch outside registered fault")
        if kind in {"inject_finished", "rollback", "ssh_host_action"} and stamp < registration["fault_start_us"]:
            raise PermissionError("Execution/cleanup precedes fault")
        if kind == "approved" and stamp > registration["support_start_us"]:
            raise PermissionError("Permission event occurred after support began")
        _hash(event["receipt_sha256"])
        category = "cleanup" if kind in {"rollback", "ssh_host_action"} else kind
        action = (_name(event["action_id"]), category)
        if action in actions:
            raise PermissionError("Duplicate projected action")
        ids.add(event_id)
        actions.add(action)
        kinds.add(kind)
        prior_time = stamp
    accounted = audit["accounted_event_ids"]
    if (type(accounted) is not list or len(accounted) != len(ids)
            or any(type(value) is not str for value in accounted) or set(accounted) != ids):
        raise PermissionError("Missing/duplicate audit event accounting")
    if not {"approved", "inject_started"} <= kinds or not kinds.intersection(registration["cleanup_events"]):
        raise PermissionError("Required permission/dispatch/cleanup event missing")


def _continuity(registration, observations):
    if type(observations) is not list or not 2 <= len(observations) <= 4096:
        raise ValueError("Bounded observations required")
    start, end = registration["support_start_us"], registration["support_end_us"]
    previous, intervals = None, 0
    for observation in observations:
        _closed(observation, {"timestamp_us", "previous_sha256", "record_sha256", "identity", "audit"})
        _identity(observation["identity"])
        stamp = _integer(observation["timestamp_us"])
        body = {key: value for key, value in observation.items() if key != "record_sha256"}
        if digest(body) != _hash(observation["record_sha256"]):
            raise PermissionError("Observation content mismatch")
        audit = _closed(observation["audit"], {"size", "sha256", "prefix_sha256", "malformed_delta"})
        _integer(audit["size"])
        _integer(audit["malformed_delta"])
        _hash(audit["sha256"])
        _hash(audit["prefix_sha256"])
        if previous is None:
            if observation["previous_sha256"] is not None or stamp > start:
                raise PermissionError("Missing observation genesis/start boundary")
        else:
            before = previous["timestamp_us"]
            if stamp <= before or observation["previous_sha256"] != previous["record_sha256"]:
                raise PermissionError("Observation chain/clock mismatch")
            # Half-open intervals: a pair ending exactly at support_start is outside.
            if before < end and stamp > start:
                if (stamp - before > MAX_GAP_US
                        or any(value["identity"] != registration["identity"] for value in (previous, observation))
                        or audit["size"] < previous["audit"]["size"]
                        or audit["prefix_sha256"] != previous["audit"]["sha256"]
                        or audit["malformed_delta"] != 0
                        or (audit["size"] == previous["audit"]["size"]
                            and audit["sha256"] != previous["audit"]["sha256"])):
                    raise PermissionError("D7 interval gap/source/audit invalid")
                intervals += 1
        previous = observation
    if previous["timestamp_us"] < end or not intervals:
        raise PermissionError("Missing end boundary/qualified intervals")
    return intervals


def _retry(registration, retry, observations):
    if registration["attempt"] == "A1":
        if retry is not None:
            raise PermissionError("A1 cannot contain a retry handoff")
        return
    _closed(retry, {"first", "handoff"})
    first = _closed(retry["first"], {
        "attempt", "session_id", "support_end_us", "terminal_at_us", "terminal_sha256",
        "audit_head_sha256", "group_sha256", "data_valid", "independent_cause",
        "score_claimed", "cleanup_verified", "recovery_verified", "retry_count",
    })
    handoff = _closed(retry["handoff"], {
        "from_terminal_sha256", "to_registration_sha256", "before_us", "before_sha256", "identity",
        "audit_start_us", "audit_end_us", "audit_head_sha256", "prefix_sha256", "malformed_delta",
        "complete", "unexpected_mutations",
    })
    for key in ("terminal_sha256", "audit_head_sha256", "group_sha256"):
        _hash(first[key])
    _identity(handoff["identity"])
    _hash(handoff["before_sha256"])
    _hash(handoff["audit_head_sha256"])
    matching_before = [record for record in observations
                       if record["timestamp_us"] == handoff["before_us"]
                       and record["record_sha256"] == handoff["before_sha256"]
                       and record["identity"] == registration["identity"]
                       and record["audit"]["sha256"] == handoff["audit_head_sha256"]
                       and record["audit"]["malformed_delta"] == 0]
    if (first["attempt"] != "A1" or first["session_id"] != registration["session_id"]
            or first["group_sha256"] != frozen_group_hash(registration)
            or first["data_valid"] is not False or first["independent_cause"] is not True
            or first["score_claimed"] is not False or first["cleanup_verified"] is not True
            or first["recovery_verified"] is not True or _integer(first["retry_count"]) != 0
            or not _integer(first["support_end_us"]) <= _integer(first["terminal_at_us"])
            or not first["terminal_at_us"] < _integer(handoff["before_us"]) <= registration["support_start_us"]
            or handoff["identity"] != registration["identity"]
            or len(matching_before) != 1
            or handoff["from_terminal_sha256"] != first["terminal_sha256"]
            or handoff["to_registration_sha256"] != registration["registration_sha256"]
            or not _integer(handoff["audit_start_us"]) <= first["terminal_at_us"]
            or _integer(handoff["audit_end_us"]) != handoff["before_us"]
            or handoff["prefix_sha256"] != first["audit_head_sha256"]
            or _integer(handoff["malformed_delta"]) != 0 or handoff["complete"] is not True
            or _integer(handoff["unexpected_mutations"]) != 0):
        raise PermissionError("A2 frozen policy/cause/cleanup/audit handoff denied")


def assess_fixture(registration_bytes, registration_signature, projection_bytes, projection_signature,
                   observations, mapping, *, expected_registration_sha256, expected_projection_sha256,
                   expected_identity, public_key, trusted_key_id, verifier, now_us):
    """Validate fabricated inputs only; return no real execution/authentication rights."""
    _guard()
    for value in (observations, mapping):
        _bounded(value)
    options = {"public_key": public_key, "trusted_key_id": trusted_key_id, "verifier": verifier}
    registration = verify_fixture_document(
        registration_bytes, registration_signature, purpose="registration",
        expected_sha256=expected_registration_sha256, **options,
    )
    _registration(registration, expected_identity, now_us)
    _mapping(registration, mapping)
    projection = verify_fixture_document(
        projection_bytes, projection_signature, purpose="event_projection",
        expected_sha256=expected_projection_sha256, **options,
    )
    _closed(projection, {"schema", "provenance", "registration_sha256", "mapping_sha256", "observations_sha256",
                         "session_id", "attempt", "actor", "identity", "journal", "events", "audit", "retry"})
    _fixture(projection, "lab-domain-event-projection-fixture/1")
    if (projection["registration_sha256"] != expected_registration_sha256
            or projection["mapping_sha256"] != registration["mapping_sha256"]
            or projection["observations_sha256"] != digest(observations)
            or any(projection[key] != registration[key] for key in ("session_id", "attempt", "actor", "identity"))):
        raise PermissionError("Projection registration/identity binding mismatch")
    _events(registration, projection)
    intervals = _continuity(registration, observations)
    _retry(registration, projection["retry"], observations)
    return {"schema": "lab-domain-admission-fixture-result/1", "provenance": "synthetic_fixture",
            "fixture_checks_passed": True, "intervals_checked": intervals, "gap_limit_us": MAX_GAP_US,
            "gap_tolerance_us": 0, "continuity_scope": "per_attempt", "clean": False,
            "real_signature_verified": False, "source_authenticated": False,
            "capture_authorized": False, "model_load_authorized": False,
            "scoring_permitted": False, "fault_authorized": False, "fit_certified": False}
