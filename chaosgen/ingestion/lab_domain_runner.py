"""Explicit admission and one-attempt capture/seal; no discovery or scheduling."""

from __future__ import annotations

import platform
import time
from importlib.metadata import version
from pathlib import Path

from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ingestion import lab_domain_source as s
from chaosgen.storage.atomic_io import ExclusiveFileLock

ROOT = Path(__file__).resolve().parents[2]
CODE = (
    "chaosgen/ingestion/lab_domain_bundle.py",
    "chaosgen/ingestion/lab_domain_source.py",
    "chaosgen/ingestion/lab_domain_runner.py",
    "chaosgen/storage/atomic_io.py",
    "scripts/run_lab_domain_collector.py",
    "chaosgen/ingestion/lab_domain_contract.py",
    "chaosgen/ingestion/lab_domain_observer.py",
    "chaosgen/ml/lab_domain_quality.py",
    "chaosgen/ml/lab_domain_window.py",
    "chaosgen/ml/lab_domain_transform.py",
    "chaosgen/ml/entity_corpus_features.py",
)
APPROVAL_FIELDS = {
    "schema",
    "provenance",
    "action",
    "owner_confirmed",
    "run_id",
    "challenge",
    "registration_sha256",
    "catalogue_sha256",
    "code_sha256",
    "versions",
    "mapping_sha256",
    "policy_sha256",
    "approved_at",
    "expires_at",
    "output_roots",
    "configuration_evidence",
}
CATALOGUE_FIELDS = {"schema", "provenance", "queries", "semantics"}
SEMANTICS = {
    "role",
    "unit",
    "conversion",
    "aggregation",
    "timestamp_pairing",
    "support_seconds",
    "source_reference",
}


def code_closure():
    return {name: b.file_digest(ROOT / name) for name in CODE}


def versions():
    return {
        "python": platform.python_version(),
        **{
            name: version(name)
            for name in ("requests", "urllib3", "certifi", "idna", "charset-normalizer", "numpy", "pandas")
        },
    }


def checked_json(path, expected, *, maximum_bytes=2**20):
    path = s.safe_input_path(path)
    s.sha256(expected)
    return b.read_hashed_json(path, expected, maximum_bytes=maximum_bytes)


def admit(
    registration,
    registration_hash,
    catalogue,
    catalogue_hash,
    approval,
    approval_hash,
    *,
    now,
):
    b.validate_registration(registration, registration_hash)
    s.validate_core(registration["source_proof"])
    if (
        b.digest(catalogue) != catalogue_hash
        or set(catalogue) != CATALOGUE_FIELDS
        or catalogue["schema"] != "lab-domain-query-catalogue/1"
    ):
        raise ValueError("Exact query catalogue required")
    if catalogue["queries"] != registration["queries"]:
        raise ValueError("Catalogue query inventory differs from registration")
    semantics = catalogue["semantics"]
    if not isinstance(semantics, list) or len(semantics) != len(
        registration["queries"]
    ):
        raise ValueError("Complete query units/selection/support required")
    if {item.get("role") for item in semantics} != {
        q["role"] for q in registration["queries"]
    }:
        raise ValueError("Incomplete or duplicate semantic roles")
    for item, query in zip(
        sorted(semantics, key=lambda x: x["role"]),
        sorted(registration["queries"], key=lambda x: x["role"]),
    ):
        if (
            set(item) != SEMANTICS
            or item["support_seconds"] != query["lookback_seconds"]
        ):
            raise ValueError("Query semantic support mismatch")
        for field in SEMANTICS - {"support_seconds"}:
            if (
                not isinstance(item[field], str)
                or not item[field]
                or len(item[field]) > 1024
            ):
                raise ValueError("Explicit bounded query semantics required")
    if (
        b.digest(approval) != approval_hash
        or set(approval) != APPROVAL_FIELDS
        or approval["schema"] != "lab-domain-run-approval/1"
    ):
        raise ValueError("Exact external run approval required")
    if (
        approval["action"] != "capture_and_seal"
        or approval["owner_confirmed"] is not True
    ):
        raise PermissionError("Direct owner capture/finalize approval required")
    fixture = registration["context"] == "fixture"
    expected_provenance = "synthetic_fixture" if fixture else "direct_owner"
    if approval["provenance"] != expected_provenance or catalogue["provenance"] != (
        "synthetic_fixture" if fixture else "reviewed_source"
    ):
        raise PermissionError("Fixture/actual provenance boundary")
    for key, expected in (
        ("registration_sha256", registration_hash),
        ("catalogue_sha256", catalogue_hash),
        ("mapping_sha256", registration["mapping_sha256"]),
        ("policy_sha256", registration["policy_sha256"]),
    ):
        if approval[key] != expected:
            raise ValueError("Approval immutable binding mismatch")
    if approval["code_sha256"] != code_closure() or approval["versions"] != versions():
        raise ValueError("Runner dependency/runtime closure mismatch")
    s.bounded_name(approval["run_id"])
    s.bounded_name(approval["challenge"])
    roots = approval["output_roots"]
    if not isinstance(roots, dict) or set(roots) != {"primary", "backup"}:
        raise ValueError("Approved output roots required")
    b.validate_roots(registration, roots["primary"], roots["backup"])
    references = approval["configuration_evidence"]
    if not isinstance(references, list) or not references or len(references) > 64:
        raise ValueError("Pinned configuration source references required")
    names = set()
    for reference in references:
        if not isinstance(reference, dict) or set(reference) != {"name", "sha256"}:
            raise ValueError("Closed approved configuration reference schema required")
        name = s.bounded_name(reference["name"])
        s.sha256(reference["sha256"])
        if name in names:
            raise ValueError("Duplicate approved configuration reference")
        names.add(name)
    approved = s.timestamp(approval["approved_at"])
    expires = s.timestamp(approval["expires_at"])
    if (
        not approved < registration["support_start"]
        or not approved <= s.timestamp(now) <= expires
    ):
        raise PermissionError("Backdated or expired run approval")
    return b.plan_requests(registration)


def validate_inputs(registration, catalogue, approval, hashes, *, now):
    planned = admit(
        registration,
        hashes["registration"],
        catalogue,
        hashes["catalogue"],
        approval,
        hashes["approval"],
        now=now,
    )
    return {
        "status": "admitted_not_captured",
        "requests": planned,
        "network_calls": 0,
        "fit_certified": False,
    }


def _read_mirror(primary, backup, ref, *, maximum_bytes=2**20):
    name = Path(ref["name"])
    if name.is_absolute() or ".." in name.parts:
        raise ValueError("Unsafe capture reference")
    values = []
    for root in (primary, backup):
        path = (root / name).resolve()
        if not path.is_relative_to(root):
            raise ValueError("Capture/mirror hash mismatch")
        values.append(b.read_hashed_json(path, ref["sha256"], maximum_bytes=maximum_bytes))
    if values[0] != values[1]:
        raise ValueError("Capture mirror divergence")
    return values[0]


def capture(
    registration,
    catalogue,
    approval,
    hashes,
    before,
    primary,
    backup,
    *,
    transport=None,
    now=time.time,
    clock=time.monotonic,
    observer_before=None,
):
    dispatch = now()
    admit(
        registration,
        hashes["registration"],
        catalogue,
        hashes["catalogue"],
        approval,
        hashes["approval"],
        now=dispatch,
    )
    if dispatch < registration["support_end"]:
        raise PermissionError("Batch window has not finished")
    earliest = (
        registration["approved_at"]
        if registration["context"] == "fixture"
        else b.PROTECTED[-1][1]
    )
    s.validate_observation(
        before,
        registration,
        phase="before",
        run_id=approval["run_id"],
        challenge=approval["challenge"],
        earliest=earliest,
        latest=dispatch,
    )
    if before["configuration_evidence"] != approval["configuration_evidence"]:
        raise ValueError("Source configuration evidence differs from owner approval")
    if registration.get("source_contract") is not None:
        from chaosgen.ingestion.lab_domain_contract import validate_observer

        if observer_before is None:
            raise ValueError("Typed before observer result required")
        validate_observer(registration, before, observer_before, phase="before", now=dispatch)
    elif observer_before is not None:
        raise ValueError("Unexpected typed observer result for legacy registration")
    primary, backup = b.validate_roots(registration, primary, backup)
    if approval["output_roots"] != {"primary": str(primary), "backup": str(backup)}:
        raise ValueError("Output roots differ from one-attempt approval")
    if registration["context"] == "fixture":
        if transport is None or isinstance(transport, b.AggregateHTTPTransport):
            raise PermissionError("Explicit synthetic transport required")
    elif transport is not None:
        raise PermissionError("Actual capture transport cannot be replaced")
    primary.mkdir(parents=True, exist_ok=True)
    # The persistent intent plus kernel lock forbids a second dispatch after any
    # partial write/crash. Mirror failure burns the attempt rather than resuming.
    with ExclusiveFileLock(primary / "capture.lock", timeout=0):
        if (primary / "capture-intent.json").exists() or (
            backup / "capture-intent.json"
        ).exists():
            raise PermissionError("Capture already claimed; no automatic retry/resume")
        intent = {
            "schema": "lab-domain-capture-intent/1",
            "run_id": approval["run_id"],
            "approval_sha256": hashes["approval"],
            "registration_sha256": hashes["registration"],
            "first_dispatch_at": dispatch,
        }
        intent_ref = b.mirrored_write(primary, backup, "capture-intent.json", intent)
    for name, value in (
        ("run-approval.json", approval),
        ("query-catalogue.json", catalogue),
        ("before-envelope.json", before),
    ):
        b.mirrored_write(primary, backup, name, value)
    client = (
        transport
        if transport is not None
        else b.AggregateHTTPTransport(
            registration, hashes["registration"], expires_at=approval["expires_at"]
        )
    )

    def dispatch_once(request):
        if now() >= approval["expires_at"]:
            raise PermissionError("Run approval expired before dispatch")
        return client(request)

    try:
        payload = b.capture_payloads(
            registration,
            hashes["registration"],
            dispatch_once,
            before["proof"],
            primary,
            backup,
            clock=clock,
            observer_before=observer_before,
        )
        if observer_before is not None:
            payload["typed_observer_before"] = b.mirrored_write(
                primary, backup, "typed-observer-before.json", observer_before
            )
    finally:
        if isinstance(client, b.AggregateHTTPTransport):
            client.session.close()
    last = now()
    if last < dispatch or last > approval["expires_at"]:
        raise PermissionError("Capture elapsed approval or invalid clock")
    index = {
        "schema": "lab-domain-provisional-capture/1",
        "intent": intent_ref,
        "hashes": hashes,
        "approval": {"name": "run-approval.json", "sha256": hashes["approval"]},
        "catalogue": {"name": "query-catalogue.json", "sha256": hashes["catalogue"]},
        "before": {"name": "before-envelope.json", "sha256": b.digest(before)},
        "payload": payload,
        "last_response_at": last,
        "status": "unsealed",
        "network_attempts": len(payload["responses"]),
    }
    return b.mirrored_write(primary, backup, "capture-index.json", index)


def seal(primary, backup, capture_hash, after, *, now=time.time, observer_after=None):
    primary, backup = b.safe_folder(primary), b.safe_folder(backup)
    index = _read_mirror(
        primary, backup, {"name": "capture-index.json", "sha256": capture_hash}
    )
    if (
        index["schema"] != "lab-domain-provisional-capture/1"
        or index["status"] != "unsealed"
    ):
        raise ValueError("Provisional capture schema mismatch")
    intent = _read_mirror(primary, backup, index["intent"])
    approval = _read_mirror(primary, backup, index["approval"])
    catalogue = _read_mirror(primary, backup, index["catalogue"])
    before = _read_mirror(primary, backup, index["before"])
    registration = _read_mirror(primary, backup, index["payload"]["registration"])
    primary, backup = b.validate_roots(registration, primary, backup)
    if approval["output_roots"] != {"primary": str(primary), "backup": str(backup)}:
        raise ValueError("Seal roots differ from one-attempt approval")
    current = now()
    admit(
        registration,
        index["hashes"]["registration"],
        catalogue,
        index["hashes"]["catalogue"],
        approval,
        index["hashes"]["approval"],
        now=current,
    )
    if (
        intent["approval_sha256"] != index["hashes"]["approval"]
        or intent["run_id"] != approval["run_id"]
    ):
        raise ValueError("Capture intent mismatch")
    earliest = (
        registration["approved_at"]
        if registration["context"] == "fixture"
        else b.PROTECTED[-1][1]
    )
    context = {"run_id": approval["run_id"], "challenge": approval["challenge"]}
    s.validate_observation(
        before,
        registration,
        phase="before",
        earliest=earliest,
        latest=intent["first_dispatch_at"],
        **context,
    )
    if before["configuration_evidence"] != approval["configuration_evidence"]:
        raise ValueError("Sealed configuration evidence differs from owner approval")
    s.validate_observation(
        after,
        registration,
        phase="after",
        earliest=index["last_response_at"],
        latest=current,
        **context,
    )
    if (
        after["captured_at"] <= before["captured_at"]
        or after["configuration_evidence"] != before["configuration_evidence"]
        or {r["sha256"] for r in after["observations"]}
        & {r["sha256"] for r in before["observations"]}
    ):
        raise ValueError("Copied observation or source revision changed")
    if registration.get("source_contract") is not None:
        from chaosgen.ingestion.lab_domain_contract import validate_pair

        if observer_after is None:
            raise ValueError("Typed after observer result required")
        observer_before = _read_mirror(primary, backup, index["payload"]["typed_observer_before"], maximum_bytes=9 * 2**20)
        validate_pair(registration, before, after, observer_before, observer_after, now=current)
        index["payload"]["typed_observer_after"] = b.mirrored_write(
            primary, backup, "typed-observer-after.json", observer_after
        )
    elif observer_after is not None:
        raise ValueError("Unexpected typed observer result for legacy registration")
    b.mirrored_write(primary, backup, "after-envelope.json", after)
    # Shared finalization checks every planned response and both mirrors before
    # creating the same manifest consumed by the established bundle adapter.
    result = b.finalize_payloads(
        registration, index["payload"], after["proof"], primary, backup
    )
    b.mirrored_write(
        primary,
        backup,
        "seal-receipt.json",
        {
            "capture_sha256": capture_hash,
            "manifest": result,
            "after_sha256": b.digest(after),
            "status": "captured_not_certified",
            "limitation": "Operator observations are assertions; hashes do not authenticate source observation.",
        },
    )
    return result
