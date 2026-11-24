"""Invented in-memory admission documents and an exact-match verifier double.

There are no keys, models, signatures or journal reads from outside the fixture.
Fake signatures below exercise control flow, never Ed25519 cryptography.
"""

import copy
import hashlib
import json
import sys

import pytest

from chaosgen.evaluation import lab_domain_admission as a
from chaosgen.evaluation.baseline_attestation import AttestationPolicy

SECOND = 1_000_000


def h(value):
    return hashlib.sha256(value.encode()).hexdigest()


class FakeVerifier:
    provenance = "synthetic_fixture"

    def __init__(self):
        self.allowed = set()
        self.calls = 0

    def verify(self, key, signature, message):
        self.calls += 1
        return (key, signature, message) in self.allowed


def seal(body):
    return {**body, "record_sha256": a.digest(body)}


def observations(registration, *, spacing=120 * SECOND, outside_gap=False):
    start, end = registration["support_start_us"], registration["support_end_us"]
    times = list(range(start, end, spacing)) + [end]
    if outside_gap:
        times.insert(0, start - 22 * 3600 * SECOND)
    records = []
    for index, stamp in enumerate(times):
        records.append(seal({
            "timestamp_us": stamp,
            "previous_sha256": records[-1]["record_sha256"] if records else None,
            "identity": copy.deepcopy(registration["identity"]),
            "audit": {"size": index, "sha256": h(f"audit-{index}"),
                      "prefix_sha256": h(f"audit-{index - 1}"), "malformed_delta": 0},
        }))
    return records


def make_fixture(*, attempt="A1", spacing=120 * SECOND, outside_gap=False):
    start = (100_000 if attempt == "A1" else 186_400) * SECOND
    identity = {key: "invented-" + key for key in a.IDENTITY_FIELDS}
    identity.update({"namespace": "invented", "entity_name": "service",
                     "entity_uid": "deployment-1", "entity_key": "invented/Deployment/service/deployment-1",
                     "target_sha256": h("target"), "boundary_manifest_sha256": h("boundary")})
    mapping = {"schema": "lab-domain-demo-event-map/1", "audit_schema_version": 1,
               "journal_schema": "demo-local-journal/1", "projector_sha256": h("projector"),
               "rules": copy.deepcopy(a.EVENT_PHASES)}
    reg = {key: h(key) for key in a.PIN_FIELDS}
    reg.update({"schema": "lab-domain-admission-fixture/1", "provenance": "synthetic_fixture",
                "session_id": "invented-session", "attempt": attempt, "actor": "fixture-owner",
                "identity": identity, "approved_at_us": start - SECOND,
                "expires_at_us": start + 8000 * SECOND,
                "support_start_us": start, "support_end_us": start + 7200 * SECOND,
                "fault_start_us": start + 3600 * SECOND, "fault_end_us": start + 4200 * SECOND,
                "cleanup_events": ["rollback"], "mapping_sha256": a.digest(mapping),
                "projector_sha256": mapping["projector_sha256"],
                "prerequisites": {key: h(key) for key in a.PREREQUISITES}})
    journal = []
    for phase, stamp in (
        ("intent", reg["approved_at_us"]), ("dispatch_started", reg["fault_start_us"]),
        ("effect_confirmed", reg["fault_start_us"] + SECOND),
        ("cleanup_requested", reg["fault_end_us"]),
        ("cleanup_confirmed", reg["fault_end_us"] + SECOND),
        ("complete", reg["support_end_us"]),
    ):
        journal.append(seal({"sequence": len(journal),
                             "previous_sha256": journal[-1]["record_sha256"] if journal else None,
                             "timestamp_us": stamp, "phase": phase,
                             "cr_uid": None if phase in {"intent", "dispatch_started"} else "fixture-cr",
                             "evidence_hashes": [h("receipt-" + phase)]}))
    events = []
    for kind, sequence in (("approved", 0), ("inject_started", 1), ("inject_finished", 2), ("rollback", 3)):
        events.append({"event_id": kind, "action_id": "action-" + kind,
                       "kind": kind, "actor": reg["actor"], "target_sha256": identity["target_sha256"],
                       "registration_sha256": reg["registration_sha256"],
                       "timestamp_us": journal[sequence]["timestamp_us"], "journal_sequence": sequence,
                       "receipt_sha256": h("receipt-" + kind), "outcome": "success"})
    projection = {"schema": "lab-domain-event-projection-fixture/1", "provenance": "synthetic_fixture",
                  "registration_sha256": a.digest(reg), "mapping_sha256": reg["mapping_sha256"],
                  **{key: copy.deepcopy(reg[key]) for key in ("session_id", "attempt", "actor", "identity")},
                  "journal": journal, "events": events,
                  "audit": {"start_us": reg["approved_at_us"], "end_us": reg["support_end_us"],
                            "start_size": 10, "end_size": 100, "previous_sha256": h("prior"),
                            "prefix_sha256": h("prior"), "head_sha256": h("head"),
                            "malformed_delta": 0, "accounted_event_ids": [x["event_id"] for x in events]},
                  "retry": None}
    obs = observations(reg, spacing=spacing, outside_gap=outside_gap)
    if attempt == "A2":
        first_end = 107_200 * SECOND
        projection["retry"] = {
            "first": {"attempt": "A1", "session_id": reg["session_id"], "support_end_us": first_end,
                      "terminal_at_us": first_end, "terminal_sha256": h("terminal"),
                      "audit_head_sha256": h("first-head"), "group_sha256": a.frozen_group_hash(reg),
                      "data_valid": False, "independent_cause": True, "score_claimed": False,
                      "cleanup_verified": True, "recovery_verified": True, "retry_count": 0},
            "handoff": {"from_terminal_sha256": h("terminal"),
                        "to_registration_sha256": reg["registration_sha256"], "before_us": start,
                        "before_sha256": next(record["record_sha256"] for record in obs if record["timestamp_us"] == start),
                        "audit_head_sha256": next(record["audit"]["sha256"] for record in obs if record["timestamp_us"] == start),
                        "identity": copy.deepcopy(identity), "audit_start_us": first_end,
                        "audit_end_us": start, "prefix_sha256": h("first-head"),
                        "malformed_delta": 0, "complete": True, "unexpected_mutations": 0},
        }
    return reg, projection, obs, mapping


def signed(body, purpose, verifier, key):
    payload = a.canonical(body)
    value_hash = hashlib.sha256(payload).hexdigest()
    # Deterministic fake bytes; no private key or crypto implementation exists here.
    signature = hashlib.sha512((purpose + value_hash).encode()).digest()
    verifier.allowed.add((key, signature, a.DOMAINS[purpose] + bytes.fromhex(value_hash)))
    return payload, {"schema": "lab-domain-owner-signature/1", "purpose": purpose,
                     "key_id": hashlib.sha256(key).hexdigest(), "payload_sha256": value_hash,
                     "signature_hex": signature.hex()}


def arguments(fixture):
    reg, projection, obs, mapping = fixture
    projection["registration_sha256"] = a.digest(reg)
    projection["mapping_sha256"] = reg["mapping_sha256"]
    projection["observations_sha256"] = a.digest(obs)
    verifier, key = FakeVerifier(), b"invented-fixture-public-key-00000"[:32]
    assert len(key) == 32
    reg_bytes, reg_sig = signed(reg, "registration", verifier, key)
    proj_bytes, proj_sig = signed(projection, "event_projection", verifier, key)
    args = [reg_bytes, reg_sig, proj_bytes, proj_sig, obs, mapping]
    options = {"expected_registration_sha256": a.digest(reg), "expected_projection_sha256": a.digest(projection),
               "expected_identity": copy.deepcopy(reg["identity"]), "public_key": key,
               "trusted_key_id": hashlib.sha256(key).hexdigest(), "verifier": verifier,
               "now_us": reg["support_end_us"]}
    return args, options


def run(fixture):
    args, options = arguments(fixture)
    return a.assess_fixture(*args, **options)


def rechain(records):
    for index, record in enumerate(records):
        record["previous_sha256"] = records[index - 1]["record_sha256"] if index else None
        body = {key: value for key, value in record.items() if key != "record_sha256"}
        record["record_sha256"] = a.digest(body)


def test_fixture_pass_retains_every_real_gate_and_is_deterministic():
    fixture = make_fixture()
    fixture[1]["observations_sha256"] = a.digest(fixture[2])
    before = copy.deepcopy(fixture)
    result = run(fixture)
    assert result == run(fixture)
    assert fixture == before
    assert result["fixture_checks_passed"] is True
    assert result["intervals_checked"] == 60
    for flag in ("clean", "real_signature_verified", "source_authenticated", "capture_authorized",
                 "model_load_authorized", "scoring_permitted", "fault_authorized", "fit_certified"):
        assert result[flag] is False
    assert AttestationPolicy().max_interval_seconds == 300


def test_guard_is_mandatory_even_with_correct_fixture_documents(monkeypatch):
    args, options = arguments(make_fixture())
    monkeypatch.delattr(sys, "_repository_synthetic_guard")
    with pytest.raises(PermissionError, match="runner"):
        a.assess_fixture(*args, **options)


@pytest.mark.parametrize("gap", [240_000_000, 240_001_000, 300_000_000, 360_000_000])
def test_exact_integer_d7_boundary(gap):
    fixture = make_fixture(spacing=gap)
    if gap == 240_000_000:
        assert run(fixture)["gap_tolerance_us"] == 0
    else:
        with pytest.raises(PermissionError, match="D7"):
            run(fixture)


@pytest.mark.parametrize("bad", [True, 240.0, float("nan"), float("inf"), -1, "240"])
def test_timestamp_does_not_accept_float_boolean_or_rounding(bad):
    fixture = make_fixture()
    fixture[2][1]["timestamp_us"] = bad
    with pytest.raises((ValueError, PermissionError)):
        run(fixture)


@pytest.mark.parametrize("field", sorted(a.IDENTITY_FIELDS))
def test_registered_source_entity_and_target_substitution_denied(field):
    args, options = arguments(make_fixture())
    options["expected_identity"][field] = h("other") if field.endswith("_sha256") else "other"
    with pytest.raises((ValueError, PermissionError)):
        a.assess_fixture(*args, **options)


@pytest.mark.parametrize("key", sorted(a.PREREQUISITES))
def test_missing_d1_d2_or_live_contract_bindings_denied(key):
    fixture = make_fixture()
    fixture[0]["prerequisites"][key] = None
    with pytest.raises(ValueError, match="SHA256"):
        run(fixture)


@pytest.mark.parametrize("kind", ["signature", "key", "purpose", "payload", "verifier", "exception", "truthy"])
def test_mock_signature_failure_paths(kind):
    args, options = arguments(make_fixture())
    if kind == "signature":
        args[1]["signature_hex"] = "00" * 64
    elif kind == "key":
        options["public_key"] = b"x" * 32
    elif kind == "purpose":
        args[1]["purpose"] = "event_projection"
    elif kind == "payload":
        args[0] += b" "
    elif kind == "verifier":
        options["verifier"].provenance = "actual"
    elif kind == "exception":
        def fail(*_):
            raise RuntimeError("do-not-retain-secret-marker")
        options["verifier"].verify = fail
    else:
        options["verifier"].verify = lambda *_: 1
    with pytest.raises(PermissionError) as caught:
        a.assess_fixture(*args, **options)
    assert "do-not-retain" not in str(caught.value)


@pytest.mark.parametrize("raw", [b'{"provenance":"synthetic_fixture","provenance":"synthetic_fixture"}',
                                  b'{"provenance":"synthetic_fixture","x":NaN}',
                                  b'{ "provenance": "synthetic_fixture" }', b'[]', b'{}'])
def test_noncanonical_duplicate_or_unqualified_signed_document_denied(raw):
    args, options = arguments(make_fixture())
    value_hash = hashlib.sha256(raw).hexdigest()
    args[0], args[1]["payload_sha256"] = raw, value_hash
    options["expected_registration_sha256"] = value_hash
    with pytest.raises((ValueError, PermissionError)):
        a.assess_fixture(*args, **options)


@pytest.mark.parametrize("mutation", ["version", "projector", "rules", "extra"])
def test_mapping_is_pinned_and_closed(mutation):
    fixture = make_fixture()
    mapping = fixture[3]
    if mutation == "version":
        mapping["schema"] = "lab-domain-demo-event-map/2"
    elif mutation == "projector":
        mapping["projector_sha256"] = h("wrong")
    elif mutation == "rules":
        mapping["rules"]["hatch_used"] = ["intent"]
    else:
        mapping["wildcard"] = True
    # Re-hashing an unregistered mapping must not create an allowed rule.
    fixture[0]["mapping_sha256"] = a.digest(mapping)
    with pytest.raises((PermissionError, ValueError)):
        run(fixture)


@pytest.mark.parametrize("mutation", ["actor", "target", "event", "time", "join", "missing", "duplicate", "accounting", "outcome"])
def test_resigned_projection_cannot_bypass_event_rules(mutation):
    fixture = make_fixture()
    projection = fixture[1]
    event = projection["events"][1]
    if mutation == "actor":
        event["actor"] = "different-actor"
    elif mutation == "target":
        event["target_sha256"] = h("different-target")
    elif mutation == "event":
        event["kind"] = "hatch_used"
    elif mutation == "time":
        event["timestamp_us"] = fixture[0]["fault_start_us"] - 1
    elif mutation == "join":
        event["journal_sequence"] = 0
    elif mutation == "missing":
        projection["events"].pop(1)
    elif mutation == "duplicate":
        projection["events"].insert(1, copy.deepcopy(event))
    elif mutation == "accounting":
        projection["audit"]["accounted_event_ids"].pop()
    else:
        event["outcome"] = "failure"
    with pytest.raises(PermissionError):
        run(fixture)


@pytest.mark.parametrize("mutation", ["chain", "boundary", "audit", "source", "reset", "same_size_rewrite", "union"])
def test_interval_failure_cannot_be_hidden_by_complete_projection_audit(mutation):
    fixture = make_fixture()
    obs = fixture[2]
    if mutation == "chain":
        obs[1]["previous_sha256"] = h("bad-chain")
        obs[1]["record_sha256"] = a.digest({k: v for k, v in obs[1].items() if k != "record_sha256"})
    elif mutation == "boundary":
        obs.pop()
    else:
        if mutation == "audit":
            obs[1]["audit"]["malformed_delta"] = 1
        elif mutation == "source":
            obs[1]["identity"]["boundary_fingerprint"] = "other-boundary"
        elif mutation == "reset":
            obs[2]["audit"]["size"] = 0
        elif mutation == "same_size_rewrite":
            obs[1]["audit"]["size"] = 0
        else:
            obs.pop(1)
            obs.pop(1)
        rechain(obs)
    with pytest.raises(PermissionError):
        run(fixture)


@pytest.mark.parametrize("mutation", ["receipt", "owned_uid", "order", "unknown", "terminal"])
def test_journal_requires_effect_cleanup_recovery_and_valid_state(mutation):
    fixture = make_fixture()
    records = fixture[1]["journal"]
    if mutation == "receipt":
        records[4]["evidence_hashes"] = []
    elif mutation == "owned_uid":
        records[4]["cr_uid"] = "other-cr"
    elif mutation == "order":
        records[2]["phase"] = "cleanup_confirmed"
    elif mutation == "unknown":
        records[2]["phase"] = "receipt_uncertain"
    else:
        records.pop()
    rechain(records)
    with pytest.raises(PermissionError):
        run(fixture)


def test_a2_allows_gap_outside_support_but_requires_fresh_before_and_handoff():
    fixture = make_fixture(attempt="A2", outside_gap=True)
    result = run(fixture)
    assert result["continuity_scope"] == "per_attempt"
    assert result["intervals_checked"] == 60
    fixture[1]["retry"]["handoff"]["complete"] = False
    with pytest.raises(PermissionError, match="handoff"):
        run(fixture)


@pytest.mark.parametrize("field,value", [
    ("data_valid", True), ("independent_cause", False), ("score_claimed", True),
    ("cleanup_verified", False), ("recovery_verified", False), ("retry_count", 1),
    ("group_sha256", h("changed-policy")), ("support_end_us", 999_999 * SECOND),
])
def test_a2_denies_invalid_retry_eligibility(field, value):
    fixture = make_fixture(attempt="A2")
    fixture[1]["retry"]["first"][field] = value
    with pytest.raises(PermissionError):
        run(fixture)


@pytest.mark.parametrize("field,value", [
    ("before_us", 1), ("from_terminal_sha256", h("wrong-terminal")),
    ("to_registration_sha256", h("wrong-registration")), ("audit_start_us", 999_999 * SECOND),
    ("audit_end_us", 1), ("prefix_sha256", h("wrong-prefix")),
    ("malformed_delta", 1), ("unexpected_mutations", 1),
    ("before_sha256", h("copied-before")),
    ("audit_head_sha256", h("different-before-audit-head")),
    ("audit_end_us", 999_999 * SECOND),
])
def test_a2_denies_stale_or_incomplete_handoff(field, value):
    fixture = make_fixture(attempt="A2")
    fixture[1]["retry"]["handoff"][field] = value
    with pytest.raises(PermissionError):
        run(fixture)


@pytest.mark.parametrize("mutation", ["real_candidate", "live_provenance", "expired", "short_support", "duration", "A3", "extra"])
def test_fixture_cannot_enable_real_or_unregistered_paths(mutation):
    fixture = make_fixture()
    reg = fixture[0]
    if mutation == "real_candidate":
        reg["candidate_manifest_sha256"] = a.REAL_CANDIDATE
    elif mutation == "live_provenance":
        reg["provenance"] = "direct_owner"
    elif mutation == "expired":
        reg["expires_at_us"] = reg["approved_at_us"]
    elif mutation == "short_support":
        reg["support_start_us"] = reg["fault_start_us"] - SECOND
    elif mutation == "duration":
        reg["fault_end_us"] += SECOND
    elif mutation == "A3":
        reg["attempt"] = "A3"
    else:
        reg["scoring_permitted"] = True
    with pytest.raises((PermissionError, ValueError)):
        run(fixture)


def test_changed_projection_denied_before_second_mock_signature_call():
    args, options = arguments(make_fixture())
    body = json.loads(args[2])
    body["actor"] = "tampered"
    args[2] = a.canonical(body)
    with pytest.raises(PermissionError, match="payload"):
        a.assess_fixture(*args, **options)
    assert options["verifier"].calls == 1


def test_oversized_input_rejected_before_verifier():
    args, options = arguments(make_fixture())
    args[0] = b"x" * (a.MAX_BYTES + 1)
    with pytest.raises(ValueError, match="Bounded"):
        a.assess_fixture(*args, **options)
    assert options["verifier"].calls == 0


def test_rehashed_observations_cannot_replace_signed_projection_support():
    args, options = arguments(make_fixture())
    args[4][1]["audit"]["head"] = "extra-unregistered-field"
    rechain(args[4])
    with pytest.raises(PermissionError, match="Projection"):
        a.assess_fixture(*args, **options)


def test_journal_time_outside_registration_denied_even_after_rehash_and_fake_sign():
    fixture = make_fixture()
    fixture[1]["journal"][-1]["timestamp_us"] = fixture[0]["support_end_us"] + 1
    rechain(fixture[1]["journal"])
    with pytest.raises(PermissionError, match="Journal action"):
        run(fixture)


def test_a1_cannot_be_given_a_retry_handoff():
    fixture = make_fixture()
    fixture[1]["retry"] = make_fixture(attempt="A2")[1]["retry"]
    with pytest.raises(PermissionError, match="A1 cannot"):
        run(fixture)


def test_gap_straddling_a2_support_start_cannot_be_excused_as_overnight():
    fixture = make_fixture(attempt="A2", outside_gap=True)
    fixture[2].pop(1)  # Removes the fresh observation exactly at A2 start.
    rechain(fixture[2])
    with pytest.raises(PermissionError, match="D7"):
        run(fixture)


def test_bad_before_audit_delta_cannot_be_hidden_in_gap_outside_a2_support():
    fixture = make_fixture(attempt="A2", outside_gap=True)
    before = fixture[2][1]
    before["audit"]["malformed_delta"] = 1
    rechain(fixture[2])
    fixture[1]["retry"]["handoff"]["before_sha256"] = before["record_sha256"]
    with pytest.raises(PermissionError, match="handoff"):
        run(fixture)
