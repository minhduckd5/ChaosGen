"""Journal fault-path tests on two synthetic directories; never a real session."""

import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from chaosgen.storage import demo_journal as j


def journal(tmp_path, **kwargs):
    return j.DemoJournal(
        tmp_path / "primary",
        tmp_path / "mirror",
        session_id="s",
        attempt_id="a",
        actor="synthetic",
        registration_sha256="a" * 64,
        target_sha256="b" * 64,
        **kwargs,
    )


def test_intent_double_ack_and_single_dispatch(tmp_path):
    store = journal(tmp_path)
    intent = store.begin_intent()
    assert store.begin_intent() == intent
    claimed = store.claim_dispatch()
    assert claimed["sequence"] == 1
    with pytest.raises(ValueError, match="duplicate dispatch"):
        store.claim_dispatch()
    assert store.verify()["receipt_unknown"]
    assert (tmp_path / "primary/journal.jsonl").read_bytes() == (
        tmp_path / "mirror/journal.jsonl"
    ).read_bytes()


def test_complete_owned_cleanup_and_recovery(tmp_path):
    store = journal(tmp_path)
    store.begin_intent()
    store.claim_dispatch()
    store.record("effect_confirmed", evidence_hashes=["c" * 64], cr_uid="owned-cr")
    store.record("cleanup_requested")
    store.record("cleanup_confirmed", evidence_hashes=["d" * 64])
    store.record("complete", evidence_hashes=["e" * 64])
    proof = store.verify()
    assert proof["records"] == 6
    assert not proof["receipt_unknown"]
    assert not proof["remote_durability"]
    assert not proof["infrastructure_action_performed"]


def test_receipt_uncertainty_reopen_never_repeats_fault(tmp_path):
    store = journal(tmp_path)
    store.begin_intent()
    store.claim_dispatch()
    store.record("receipt_uncertain")
    reopened = journal(tmp_path)
    assert reopened.verify()["receipt_unknown"]
    with pytest.raises(ValueError):
        reopened.claim_dispatch()
    reopened.record("cleanup_requested", cr_uid="owned-cr")
    reopened.record("cleanup_confirmed", evidence_hashes=["c" * 64])


@pytest.mark.parametrize("during_fault", [False, True])
def test_disk_full_or_second_volume_failure_blocks_ack(
    tmp_path, monkeypatch, during_fault
):
    store = journal(tmp_path)
    if during_fault:
        store.begin_intent()
        store.claim_dispatch()
    original = j.append_jsonl_line

    def fail_second(path, record):
        if path.parent == tmp_path / "mirror":
            raise OSError("synthetic ENOSPC")
        original(path, record)

    monkeypatch.setattr(j, "append_jsonl_line", fail_second)
    with pytest.raises(j.JournalUnavailable) as failure:
        store.record("receipt_uncertain") if during_fault else store.begin_intent()
    assert failure.value.cleanup_required == during_fault
    assert not failure.value.evidence_ready
    with pytest.raises(j.JournalUnavailable):
        store.verify()


def test_interrupted_line_and_missing_anchor_are_uncertain(tmp_path):
    store = journal(tmp_path)
    store.begin_intent()
    claimed = store.claim_dispatch()
    name = store._anchor_name(claimed)
    (tmp_path / "mirror" / name).unlink()
    with pytest.raises(j.JournalUnavailable) as failure:
        journal(tmp_path).verify()
    assert failure.value.cleanup_required
    for root in (tmp_path / "primary", tmp_path / "mirror"):
        with (root / "journal.jsonl").open("ab") as file:
            file.write(b'{"partial":')
    with pytest.raises(j.JournalUnavailable):
        store.claim_dispatch()


def test_foreign_session_and_cr_refusal(tmp_path):
    store = journal(tmp_path)
    store.begin_intent()
    other = j.DemoJournal(
        tmp_path / "primary",
        tmp_path / "mirror",
        session_id="other",
        attempt_id="a",
        actor="synthetic",
        registration_sha256="a" * 64,
        target_sha256="b" * 64,
    )
    with pytest.raises(j.JournalUnavailable):
        other.claim_dispatch()
    store.claim_dispatch()
    store.record("effect_confirmed", cr_uid="owned", evidence_hashes=["c" * 64])
    with pytest.raises(ValueError, match="identity changed"):
        store.record("cleanup_requested", cr_uid="foreign")


def test_no_completion_without_cleanup_or_proof(tmp_path):
    store = journal(tmp_path)
    store.begin_intent()
    with pytest.raises(ValueError):
        store.record("complete")
    store.claim_dispatch()
    store.record("cleanup_requested")
    with pytest.raises(ValueError, match="proof"):
        store.record("cleanup_confirmed")


def test_hash_chain_cannot_be_edited_silently(tmp_path):
    store = journal(tmp_path)
    store.begin_intent()
    for root in (tmp_path / "primary", tmp_path / "mirror"):
        path = root / "journal.jsonl"
        record = json.loads(path.read_bytes())
        record["actor"] = "edited"
        path.write_text(json.dumps(record) + "\n")
    with pytest.raises(j.JournalUnavailable):
        store.verify()


def test_backward_clock_and_non_hash_payload_rejected(tmp_path):
    stamps = iter([2, 1])
    store = journal(tmp_path, clock=lambda: next(stamps))
    store.begin_intent()
    with pytest.raises(ValueError, match="clock"):
        store.claim_dispatch()
    with pytest.raises(ValueError, match="SHA256"):
        store.record("aborted", evidence_hashes=["raw log not admitted"])


def test_real_mode_requires_two_volumes(tmp_path):
    with pytest.raises(ValueError, match="volumes"):
        journal(tmp_path, fixture=False)


def test_concurrent_intents_are_one_identical_record(tmp_path):
    with ThreadPoolExecutor(max_workers=2) as pool:
        heads = list(
            pool.map(
                lambda _: journal(tmp_path).begin_intent()["record_sha256"], range(2)
            )
        )
    assert heads[0] == heads[1]
    assert journal(tmp_path).verify()["records"] == 1
