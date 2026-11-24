"""Demo-only local/two-volume audit evidence; not remote durability or authority.

No Kubernetes operation is performed here. A signed session/freeze release and
owned cleanup remain separate. A crash after dispatch intent is UNKNOWN, never
permission to repeat. Two disks and local anchors are not tamper-proof.
"""

from __future__ import annotations

import json
import math
import re
import time
from contextlib import contextmanager

from chaosgen.ingestion.lab_domain_bundle import (
    canonical,
    digest,
    mirrored_write,
    safe_folder,
)
from chaosgen.storage.atomic_io import ExclusiveFileLock, append_jsonl_line

ACTIVE = {
    "dispatch_started",
    "effect_confirmed",
    "receipt_uncertain",
    "cleanup_requested",
}
TRANSITIONS = {
    None: {"intent"},
    "intent": {"dispatch_started", "aborted"},
    "dispatch_started": {"effect_confirmed", "receipt_uncertain", "cleanup_requested"},
    "effect_confirmed": {"cleanup_requested"},
    "receipt_uncertain": {"effect_confirmed", "cleanup_requested"},
    "cleanup_requested": {"cleanup_confirmed"},
    "cleanup_confirmed": {"complete"},
    "complete": set(),
    "aborted": set(),
}


class JournalUnavailable(RuntimeError):
    def __init__(self, cleanup_required):
        super().__init__(
            "Journal unavailable: stop; reconcile owned cleanup without repeating dispatch"
        )
        self.cleanup_required = cleanup_required
        self.evidence_ready = False


def hash_ref(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("SHA256 evidence reference required")
    return value


class DemoJournal:
    def __init__(
        self,
        primary,
        backup,
        *,
        session_id,
        attempt_id,
        actor,
        registration_sha256,
        target_sha256,
        fixture=True,
        clock=time.time,
    ):
        self.primary, self.backup = safe_folder(primary), safe_folder(backup)
        if (
            self.primary == self.backup
            or self.primary.is_relative_to(self.backup)
            or self.backup.is_relative_to(self.primary)
        ):
            raise ValueError("Distinct non-nested audit roots required")
        if not fixture and self.primary.drive.lower() == self.backup.drive.lower():
            raise ValueError("Real demo journal requires distinct volumes")
        for value in (session_id, attempt_id, actor):
            if not isinstance(value, str) or not re.fullmatch(
                r"[A-Za-z0-9_-]{1,64}", value
            ):
                raise ValueError("Bounded audit identity required")
        self.identity = {
            "session_id": session_id,
            "attempt_id": attempt_id,
            "actor": actor,
            "registration_sha256": hash_ref(registration_sha256),
            "target_sha256": hash_ref(target_sha256),
            "context": "fixture" if fixture else "demo_only_local_two_volumes",
        }
        self.clock, self.last_phase = clock, None

    @contextmanager
    def _locked(self):
        try:
            with ExclusiveFileLock(self.primary / "transaction.lock"):
                yield
        except OSError:
            raise JournalUnavailable(
                self.last_phase in ACTIVE or (self.primary / "journal.jsonl").exists()
            ) from None

    def _read(self):
        """Strict chain/identity/state/anchor verification; never skip malformed rows."""
        paths = [root / "journal.jsonl" for root in (self.primary, self.backup)]
        present = [path.exists() for path in paths]
        if not any(present):
            return []
        if not all(present):
            raise JournalUnavailable(True)
        a, d = (p.read_bytes() for p in paths)
        if a != d or not a.endswith(b"\n"):
            raise JournalUnavailable(True)
        records, previous, phase = [], None, None
        for line in a.splitlines():
            try:
                record = json.loads(line)
                body = {k: v for k, v in record.items() if k != "record_sha256"}
                if (
                    record["record_sha256"] != digest(body)
                    or canonical(record) != line
                    or record["previous_sha256"] != previous
                    or record["sequence"] != len(records)
                    or any(record.get(k) != v for k, v in self.identity.items())
                    or record["phase"] not in TRANSITIONS[phase]
                ):
                    raise ValueError("Invalid chain/identity/state")
                previous, phase = record["record_sha256"], record["phase"]
                records.append(record)
            except (ValueError, KeyError, TypeError):
                raise JournalUnavailable(True) from None
        self.last_phase = phase
        if not records:
            raise JournalUnavailable(False)
        expected = self._anchor(records[-1])
        name = self._anchor_name(records[-1])
        for root in (self.primary, self.backup):
            path = root / name
            if not path.exists() or path.read_bytes() != canonical(expected):
                raise JournalUnavailable(phase in ACTIVE)
        return records

    @staticmethod
    def _anchor(record):
        return {
            "schema": "demo-local-anchor/1",
            "sequence": record["sequence"],
            "head_sha256": record["record_sha256"],
            "phase": record["phase"],
            "registration_sha256": record["registration_sha256"],
            "assurance": "same-workstation; locally retained hash anchor; not remote or tamper-proof",
        }

    @staticmethod
    def _anchor_name(record):
        return f"anchor-{record['sequence']}-{record['record_sha256']}.json"

    def record(self, phase, *, evidence_hashes=(), cr_uid=None):
        """Double fsync plus anchor precedes success; failures block further dispatch."""
        if phase not in TRANSITIONS:
            raise ValueError("Unknown journal transition")
        evidence_hashes = [hash_ref(value) for value in evidence_hashes]
        if cr_uid is not None and not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", cr_uid):
            raise ValueError("Invalid owned CR identifier")
        with self._locked():
            records = self._read()
            previous = records[-1] if records else None
            old_phase = previous["phase"] if previous else None
            if phase == "intent" and old_phase == "intent":
                if evidence_hashes or cr_uid:
                    raise ValueError("Intent cannot be changed on retry")
                return previous
            if phase not in TRANSITIONS[old_phase]:
                raise ValueError(
                    "Invalid state or duplicate dispatch; manual reconciliation required"
                )
            owned = next(
                (r["cr_uid"] for r in reversed(records) if r["cr_uid"] is not None),
                None,
            )
            if owned is not None and cr_uid is not None and owned != cr_uid:
                raise ValueError("Owned CR identity changed")
            cr_uid = cr_uid or owned
            if phase in ("effect_confirmed", "cleanup_confirmed") and (
                not cr_uid or not evidence_hashes
            ):
                raise ValueError("Independent owned-effect/cleanup proof required")
            if phase == "complete" and not evidence_hashes:
                raise ValueError("Recovery health proof required")
            stamp = self.clock()
            if (
                not math.isfinite(stamp)
                or stamp < 0
                or (previous and stamp < previous["timestamp"])
            ):
                raise ValueError("Invalid/backward audit clock")
            body = {
                "schema": "demo-local-journal/1",
                **self.identity,
                "sequence": len(records),
                "previous_sha256": previous["record_sha256"] if previous else None,
                "timestamp": stamp,
                "phase": phase,
                "cr_uid": cr_uid,
                "evidence_hashes": evidence_hashes,
            }
            record = {**body, "record_sha256": digest(body)}
            # append_jsonl_line preserves insertion order; canonicalize that order first.
            record = json.loads(canonical(record))
            if len(canonical(record)) > 16384:
                raise ValueError("Audit record byte limit")
            try:
                for root in (self.primary, self.backup):
                    path = root / "journal.jsonl"
                    if (
                        path.exists()
                        and path.stat().st_size + len(canonical(record)) + 1 > 2**20
                    ):
                        raise OSError("One-session audit quota exhausted")
                    append_jsonl_line(path, record)
                mirrored_write(
                    self.primary,
                    self.backup,
                    self._anchor_name(record),
                    self._anchor(record),
                )
                self.last_phase = phase
                if self._read()[-1]["record_sha256"] != record["record_sha256"]:
                    raise ValueError("Journal head acknowledgement mismatch")
            except (OSError, ValueError, JournalUnavailable):
                raise JournalUnavailable(
                    old_phase in ACTIVE or phase in ACTIVE
                ) from None
            return record

    def begin_intent(self):
        return self.record("intent")

    def claim_dispatch(self):
        """Claim once before the separately authorized action; not a capability token."""
        return self.record("dispatch_started")

    def verify(self):
        with self._locked():
            records = self._read()
            return {
                "records": len(records),
                "head_sha256": records[-1]["record_sha256"] if records else None,
                "phase": self.last_phase,
                "receipt_unknown": self.last_phase in ACTIVE,
                "remote_durability": False,
                "infrastructure_action_performed": False,
            }
