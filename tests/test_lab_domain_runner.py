"""Synthetic-only admission, one-attempt capture, and transport-free sealing."""

import copy
import threading
from pathlib import Path

import pytest

from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ingestion import lab_domain_runner as r
from chaosgen.ingestion import lab_domain_source as s
from scripts.run_lab_domain_collector import main
from tests.test_lab_domain_window import fixture_registration, fixture_response


def inputs(primary=None, backup=None):
    registration = fixture_registration()
    catalogue = {
        "schema": "lab-domain-query-catalogue/1",
        "provenance": "synthetic_fixture",
        "queries": copy.deepcopy(registration["queries"]),
        "semantics": [
            {
                "role": q["role"],
                "unit": "synthetic",
                "conversion": "identity",
                "aggregation": "synthetic fixture",
                "timestamp_pairing": "synthetic exact",
                "support_seconds": q["lookback_seconds"],
                "source_reference": "synthetic fixture source",
            }
            for q in registration["queries"]
        ],
    }
    approval = {
        "schema": "lab-domain-run-approval/1",
        "provenance": "synthetic_fixture",
        "action": "capture_and_seal",
        "owner_confirmed": True,
        "run_id": "fixture-run",
        "challenge": "fixture-challenge",
        "registration_sha256": b.digest(registration),
        "catalogue_sha256": b.digest(catalogue),
        "code_sha256": r.code_closure(),
        "versions": r.versions(),
        "mapping_sha256": registration["mapping_sha256"],
        "policy_sha256": registration["policy_sha256"],
        "approved_at": registration["approved_at"],
        "expires_at": registration["support_end"] + 1000,
        "output_roots": {
            "primary": str(Path(primary or "synthetic-primary").resolve()),
            "backup": str(Path(backup or "synthetic-backup").resolve()),
        },
        "configuration_evidence": [{"name": "native-pipeline", "sha256": "a" * 64}],
    }
    hashes = {
        "registration": b.digest(registration),
        "catalogue": b.digest(catalogue),
        "approval": b.digest(approval),
    }
    return registration, catalogue, approval, hashes


def observation(registration, approval, phase, stamp):
    return {
        "schema": s.SCHEMA,
        "phase": phase,
        "window_id": registration["window_id"],
        "run_id": approval["run_id"],
        "registration_sha256": b.digest(registration),
        "window": {
            "start": registration["support_start"],
            "end": registration["support_end"],
        },
        "challenge": approval["challenge"],
        "captured_at": stamp,
        "proof": copy.deepcopy(registration["source_proof"]),
        "configuration_evidence": [{"name": "native-pipeline", "sha256": "a" * 64}],
        "observations": [
            {
                "name": "uid-observation",
                "sha256": b.digest({"phase": phase, "stamp": stamp}),
                "observed_at": stamp,
            }
        ],
    }


def captured(tmp_path, transport=fixture_response):
    registration, catalogue, approval, hashes = inputs(
        tmp_path / "primary", tmp_path / "backup"
    )
    stamp = registration["support_end"] + 10
    before = observation(registration, approval, "before", stamp - 1)
    primary, backup = tmp_path / "primary", tmp_path / "backup"
    ref = r.capture(
        registration,
        catalogue,
        approval,
        hashes,
        before,
        primary,
        backup,
        transport=transport,
        now=lambda: stamp + 1,
    )
    return registration, catalogue, approval, hashes, primary, backup, ref, stamp


def test_capture_seal_reuses_legacy_manifest_and_feature_bytes(tmp_path):
    registration, _, approval, _, primary, backup, ref, stamp = captured(tmp_path)
    assert not (primary / "manifest.json").exists()
    after = observation(registration, approval, "after", stamp + 2)
    result = r.seal(primary, backup, ref["sha256"], after, now=lambda: stamp + 3)
    admitted, responses = b.load_bundle(primary, backup, result["sha256"])
    assert admitted == registration and len(responses) == len(
        b.plan_requests(registration)
    )
    old = b.collect_bundle(
        registration,
        b.digest(registration),
        fixture_response,
        lambda: registration["source_proof"],
        tmp_path / "old-a",
        tmp_path / "old-d",
    )
    assert old["sha256"] == result["sha256"]
    assert (
        r.seal(primary, backup, ref["sha256"], after, now=lambda: stamp + 3) == result
    )


@pytest.mark.parametrize(
    "change,match",
    [
        (lambda a: a["code_sha256"].update({r.CODE[0]: "b" * 64}), "closure"),
        (lambda a: a.update(owner_confirmed=False), "owner"),
        (lambda a: a.update(expires_at=0), "expired"),
        (lambda a: a.update(provenance="direct_owner"), "boundary"),
        (lambda a: a.update(versions={}), "closure"),
    ],
)
def test_admission_rejects_mutated_approval(change, match):
    registration, catalogue, approval, hashes = inputs()
    change(approval)
    hashes["approval"] = b.digest(approval)
    with pytest.raises((ValueError, PermissionError), match=match):
        r.validate_inputs(
            registration, catalogue, approval, hashes, now=registration["support_end"]
        )


def test_catalogue_mismatch_precedes_dispatch(tmp_path):
    registration, catalogue, approval, hashes = inputs()
    catalogue["queries"][0]["query"] = "changed"
    hashes["catalogue"] = b.digest(catalogue)
    with pytest.raises(ValueError, match="inventory"):
        r.capture(
            registration,
            catalogue,
            approval,
            hashes,
            {},
            tmp_path / "p",
            tmp_path / "d",
            transport=lambda q: pytest.fail("dispatch"),
            now=lambda: registration["support_end"],
        )


def test_capture_never_resumes_after_request_failure(tmp_path):
    calls = []

    def fail(request):
        calls.append(request)
        raise TimeoutError("synthetic timeout")

    registration, catalogue, approval, hashes = inputs(tmp_path / "p", tmp_path / "d")
    stamp = registration["support_end"] + 10
    before = observation(registration, approval, "before", stamp - 1)
    arguments = (
        registration,
        catalogue,
        approval,
        hashes,
        before,
        tmp_path / "p",
        tmp_path / "d",
    )
    with pytest.raises(TimeoutError):
        r.capture(*arguments, transport=fail, now=lambda: stamp)
    with pytest.raises(PermissionError, match="claimed"):
        r.capture(*arguments, transport=fail, now=lambda: stamp)
    assert len(calls) == 1
    assert not (tmp_path / "p/manifest.json").exists()


@pytest.mark.parametrize(
    "mutation,match",
    [
        (lambda a: a.update(captured_at=1800001260), "premature"),
        (lambda a: a["proof"].update(source_fingerprint="changed"), "binding|mismatch"),
        (
            lambda a: a["observations"][0].update(
                sha256=b.digest({"phase": "before", "stamp": 1800001269}),
                observed_at=1800001269,
            ),
            "Stale|Copied",
        ),
        (lambda a: a["configuration_evidence"][0].update(sha256="c" * 64), "revision"),
    ],
)
def test_seal_rejects_bad_after_without_manifest(tmp_path, mutation, match):
    registration, _, approval, _, primary, backup, ref, stamp = captured(tmp_path)
    after = observation(registration, approval, "after", stamp + 2)
    mutation(after)
    with pytest.raises(ValueError, match=match):
        r.seal(primary, backup, ref["sha256"], after, now=lambda: stamp + 3)
    assert not (primary / "manifest.json").exists()


def test_seal_rejects_mirror_corruption(tmp_path):
    registration, _, approval, _, primary, backup, ref, stamp = captured(tmp_path)
    (backup / "capture-index.json").write_text("{}")
    with pytest.raises(ValueError, match="mirror|hash"):
        r.seal(
            primary,
            backup,
            ref["sha256"],
            observation(registration, approval, "after", stamp + 2),
            now=lambda: stamp + 3,
        )


def test_before_finished_and_fixture_http_are_closed(tmp_path):
    registration, catalogue, approval, hashes = inputs(tmp_path / "p", tmp_path / "d")
    before = observation(
        registration, approval, "before", registration["support_start"]
    )
    with pytest.raises(PermissionError, match="finished"):
        r.capture(
            registration,
            catalogue,
            approval,
            hashes,
            before,
            tmp_path / "p",
            tmp_path / "d",
            transport=fixture_response,
            now=lambda: registration["support_start"],
        )
    with pytest.raises(PermissionError, match="synthetic"):
        r.capture(
            registration,
            catalogue,
            approval,
            hashes,
            before,
            tmp_path / "p",
            tmp_path / "d",
            now=lambda: registration["support_end"],
        )


def test_cli_defaults_to_offline_validation(tmp_path, monkeypatch, capsys):
    registration, catalogue, approval, hashes = inputs()
    monkeypatch.setattr(r.time, "time", lambda: registration["support_end"])
    argv = []
    for key, value in (
        ("registration", registration),
        ("catalogue", catalogue),
        ("approval", approval),
    ):
        path = tmp_path / (key + ".json")
        path.write_bytes(b.canonical(value))
        argv.extend(("--" + key, str(path), "--" + key + "-sha256", hashes[key]))
    assert main(argv) == 0
    assert '"network_calls": 0' in capsys.readouterr().out


def test_capture_mirror_failure_burns_claim_before_dispatch(tmp_path, monkeypatch):
    registration, catalogue, approval, hashes = inputs(tmp_path / "p", tmp_path / "d")
    stamp = registration["support_end"] + 10
    before = observation(registration, approval, "before", stamp - 1)
    original = b.mirrored_write

    def fail(primary, backup, name, value):
        if name == "before-envelope.json":
            raise OSError("synthetic disk full")
        return original(primary, backup, name, value)

    monkeypatch.setattr(b, "mirrored_write", fail)
    calls = []
    with pytest.raises(OSError):
        r.capture(
            registration,
            catalogue,
            approval,
            hashes,
            before,
            tmp_path / "p",
            tmp_path / "d",
            transport=lambda q: calls.append(q),
            now=lambda: stamp,
        )
    assert calls == []
    with pytest.raises(PermissionError, match="claimed"):
        r.capture(
            registration,
            catalogue,
            approval,
            hashes,
            before,
            tmp_path / "p",
            tmp_path / "d",
            transport=fixture_response,
            now=lambda: stamp,
        )


def test_concurrent_capture_cannot_duplicate_dispatch(tmp_path):
    registration, catalogue, approval, hashes = inputs(tmp_path / "p", tmp_path / "d")
    stamp = registration["support_end"] + 10
    before = observation(registration, approval, "before", stamp - 1)
    entered, release = threading.Event(), threading.Event()
    errors = []

    def transport(request):
        entered.set()
        assert release.wait(5)
        return fixture_response(request)

    def first():
        try:
            r.capture(
                registration,
                catalogue,
                approval,
                hashes,
                before,
                tmp_path / "p",
                tmp_path / "d",
                transport=transport,
                now=lambda: stamp,
            )
        except (ValueError, PermissionError, OSError, AssertionError) as error:
            errors.append(error)

    thread = threading.Thread(target=first)
    thread.start()
    try:
        assert entered.wait(5)
        with pytest.raises(PermissionError, match="claimed"):
            r.capture(
                registration,
                catalogue,
                approval,
                hashes,
                before,
                tmp_path / "p",
                tmp_path / "d",
                transport=lambda q: pytest.fail("duplicate dispatch"),
                now=lambda: stamp,
            )
    finally:
        release.set()
        thread.join(5)
    assert not thread.is_alive() and not errors


def test_same_approval_cannot_move_to_new_output_roots(tmp_path):
    registration, _, approval, _, _, _, _, stamp = captured(tmp_path)
    catalogue = inputs()[1]
    hashes = {
        "registration": b.digest(registration),
        "catalogue": b.digest(catalogue),
        "approval": b.digest(approval),
    }
    with pytest.raises(ValueError, match="Output roots"):
        r.capture(
            registration,
            catalogue,
            approval,
            hashes,
            observation(registration, approval, "before", stamp),
            tmp_path / "other",
            tmp_path / "other-backup",
            transport=lambda q: pytest.fail("repeat"),
            now=lambda: stamp,
        )


def test_copied_receipt_hash_with_new_time_is_not_fresh_observation(tmp_path):
    registration, _, approval, _, primary, backup, ref, stamp = captured(tmp_path)
    before_hash = observation(registration, approval, "before", stamp - 1)[
        "observations"
    ][0]["sha256"]
    after = observation(registration, approval, "after", stamp + 2)
    after["observations"][0]["sha256"] = before_hash
    with pytest.raises(ValueError, match="Copied"):
        r.seal(primary, backup, ref["sha256"], after, now=lambda: stamp + 3)


def test_expiry_stops_before_second_get(tmp_path):
    registration, catalogue, approval, hashes = inputs(tmp_path / "p", tmp_path / "d")
    stamp = registration["support_end"] + 10
    approval["expires_at"] = stamp + 2
    hashes["approval"] = b.digest(approval)
    before = observation(registration, approval, "before", stamp - 1)
    clock_values = iter((stamp, stamp + 1, stamp + 3))
    calls = []

    def send(request):
        calls.append(request)
        return fixture_response(request)

    with pytest.raises(PermissionError, match="expired"):
        r.capture(
            registration,
            catalogue,
            approval,
            hashes,
            before,
            tmp_path / "p",
            tmp_path / "d",
            transport=send,
            now=lambda: next(clock_values),
        )
    assert len(calls) == 1
    assert not (tmp_path / "p/capture-index.json").exists()


def test_seal_rejects_oversized_capture_index_before_parsing(tmp_path):
    registration, _, approval, _, primary, backup, _, stamp = captured(tmp_path)
    payload = b"x" * (2**20 + 1)
    for root in (primary, backup):
        (root / "capture-index.json").write_bytes(payload)
    with pytest.raises(ValueError, match="budget"):
        r.seal(
            primary,
            backup,
            b.file_digest(primary / "capture-index.json"),
            observation(registration, approval, "after", stamp + 2),
            now=lambda: stamp + 3,
        )


def test_configuration_reference_must_match_owner_approval_before_dispatch(tmp_path):
    registration, catalogue, approval, hashes = inputs(tmp_path / "p", tmp_path / "d")
    stamp = registration["support_end"] + 10
    before = observation(registration, approval, "before", stamp - 1)
    before["configuration_evidence"][0]["sha256"] = "b" * 64
    with pytest.raises(ValueError, match="owner approval"):
        r.capture(
            registration,
            catalogue,
            approval,
            hashes,
            before,
            tmp_path / "p",
            tmp_path / "d",
            transport=lambda q: pytest.fail("dispatch"),
            now=lambda: stamp,
        )
    assert not (tmp_path / "p/capture-intent.json").exists()


def test_http_timeouts_are_capped_to_remaining_approval(monkeypatch):
    registration = fixture_registration()
    registration.update(
        context="read_only_demo",
        collection_approved=True,
        collector_sha256=b.file_digest(b.__file__),
    )
    current = registration["support_end"] + 10
    monkeypatch.setattr(b.time, "time", lambda: current)
    calls = []

    class Response:
        status_code = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def iter_content(self, size):
            yield b.canonical(
                {"status": "success", "data": {"resultType": "matrix", "result": []}}
            )

    class FakeSession:
        def get(self, url, **kwargs):
            calls.append(kwargs)
            return Response()

        def close(self):
            pass

    monkeypatch.setattr(b.requests, "Session", FakeSession)
    client = b.AggregateHTTPTransport(
        registration, b.digest(registration), expires_at=current + 1
    )
    request = b.plan_requests(registration)[0]
    assert client(request)["status"] == "success"
    assert calls[0]["timeout"] == (1, 1)
    assert calls[0]["allow_redirects"] is False and client.session.trust_env is False
    client.expires_at = current
    with pytest.raises(PermissionError, match="expired"):
        client(request)
    assert len(calls) == 1


def test_immutable_existing_growth_is_compared_with_bounded_read(tmp_path, monkeypatch):
    path = tmp_path / "artifact.json"
    payload = b.canonical({"synthetic": True})
    path.write_bytes(payload + b"x" * 2**20)
    original = Path.open
    sizes = []

    class BoundedReader:
        def __init__(self, handle):
            self.handle = handle

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.handle.close()

        def read(self, size):
            assert size == len(payload) + 1
            sizes.append(size)
            return self.handle.read(size)

    def open_bounded(self, mode="r", *args, **kwargs):
        handle = original(self, mode, *args, **kwargs)
        return BoundedReader(handle) if mode == "rb" else handle

    monkeypatch.setattr(Path, "open", open_bounded)
    monkeypatch.setattr(
        Path, "read_bytes", lambda self: pytest.fail("Unbounded collision read")
    )
    with pytest.raises(ValueError, match="collision"):
        b.write_new(path, payload)
    assert sizes == [len(payload) + 1]


@pytest.mark.parametrize("same", [True, False])
def test_exclusive_create_race_accepts_only_identical_payload(
    tmp_path, monkeypatch, same
):
    path = tmp_path / "race.json"
    payload = b.canonical({"synthetic": True})
    original = Path.open

    def race(self, mode="r", *args, **kwargs):
        if self == path and mode == "xb":
            with original(self, "wb") as handle:
                handle.write(payload if same else b"other")
            raise FileExistsError("Synthetic exclusive-create race")
        return original(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", race)
    if same:
        b.write_new(path, payload)
    else:
        with pytest.raises(ValueError, match="collision"):
            b.write_new(path, payload)


def test_postwrite_mirror_growth_is_bounded_and_rejected(tmp_path, monkeypatch):
    primary, backup = tmp_path / "p", tmp_path / "d"
    value = {"synthetic": True}
    payload = b.canonical(value)
    original_write = b.write_new
    original_open = Path.open
    sizes = []

    def tamper(path, raw):
        original_write(path, raw)
        if path.parent == backup:
            with original_open(path, "ab") as handle:
                handle.write(b"x" * 2**20)

    class BoundedReader:
        def __init__(self, handle):
            self.handle = handle

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.handle.close()

        def read(self, size):
            assert size == len(payload) + 1
            sizes.append(size)
            return self.handle.read(size)

    def open_bounded(self, mode="r", *args, **kwargs):
        handle = original_open(self, mode, *args, **kwargs)
        return BoundedReader(handle) if mode == "rb" else handle

    monkeypatch.setattr(b, "write_new", tamper)
    monkeypatch.setattr(Path, "open", open_bounded)
    monkeypatch.setattr(
        b, "file_digest", lambda path: pytest.fail("Unbounded mirror rehash")
    )
    with pytest.raises(ValueError, match="Backup hash"):
        b.mirrored_write(primary, backup, "artifact.json", value)
    assert sizes == [len(payload) + 1, len(payload) + 1]
