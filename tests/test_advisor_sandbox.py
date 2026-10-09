"""Synthetic-only sandbox budget, declarative boundary and queue tests."""

import json
from dataclasses import replace

import pytest

from chaosgen.advisor.sandbox import (
    DEMO_LABEL,
    BoundedFakeProvider,
    FakeReply,
    FakeTransport,
    SandboxAbort,
    Scope,
    TemporaryQueue,
    run_fixture,
    success_replies,
)
from chaosgen.schemas.scenarios import UnknownScenarioDescription


@pytest.fixture
def fixture_bytes():
    from pathlib import Path

    # Registered invented software fixture, no telemetry or secret values.
    return (
        Path(__file__).resolve().parents[1]
        / "scratch/lab-domain-backend-diagnostic-20261009/followup-drafts/advisor-fixture-v1.json"
    ).read_bytes()


def fake_compile(hypothesis):
    assert hypothesis.target_hint == "frontend"
    return {"status": "SANDBOX_READY", "target": "frontend", "inventory": "synthetic"}


@pytest.mark.parametrize("demo_a", [False, True])
def test_real_gate_describe_advisor_and_scope_roundtrip(fixture_bytes, demo_a):
    transport = FakeTransport(success_replies())
    result = run_fixture(
        fixture_bytes,
        provider=BoundedFakeProvider(transport),
        compile_hypothesis=fake_compile,
        demo_a=demo_a,
    )
    assert result["ordinary_fixture_gate_verified"]
    assert [x["phase"] for x in transport.requests] == ["describe", "interpret"]
    assert result["run_spec"]["authorization_ready"] is False
    assert result["web_visible_label_verified"] is False
    serialized = json.loads(json.dumps(result))
    for section in [
        serialized,
        serialized["candidate"]["metadata"],
        serialized["card"],
        *serialized["temporary_queue"],
        *serialized["audit"],
    ]:
        assert section["scope"] == result["scope"]
        assert section["scope"]["execution_authorized"] is False
    if demo_a:
        assert serialized["card"]["scope"]["label"] == DEMO_LABEL
        assert serialized["candidate"]["metadata"]["skip_gatekeeper"] is True
    else:
        assert "skip_gatekeeper" not in serialized["candidate"]["metadata"]


def test_hash_mismatch_precedes_any_send(fixture_bytes):
    transport = FakeTransport(success_replies())
    with pytest.raises(ValueError, match="hash mismatch"):
        run_fixture(
            fixture_bytes + b" ",
            provider=BoundedFakeProvider(transport),
            compile_hypothesis=fake_compile,
        )
    assert not transport.requests


def test_only_no_response_retry_is_admitted(fixture_bytes):
    sleeps = []
    transport = FakeTransport(
        [
            FakeReply(
                failure="timeout",
                headers_received=False,
                bytes_received=0,
                delivery="unknown",
            ),
            *success_replies(),
        ]
    )
    result = run_fixture(
        fixture_bytes,
        provider=BoundedFakeProvider(transport, sleep=sleeps.append),
        compile_hypothesis=fake_compile,
    )
    assert len(transport.requests) == 3 and sleeps == [1]
    assert result["audit"][0]["possible_duplicate_upstream_inference"]
    assert transport.requests[0] == transport.requests[1]


@pytest.mark.parametrize(
    "failure",
    [
        FakeReply(failure="timeout", headers_received=None, bytes_received=0),
        FakeReply(failure="timeout", headers_received=True, bytes_received=0),
        FakeReply(failure="timeout", headers_received=False, bytes_received=1),
        FakeReply(failure="status", headers_received=False, bytes_received=0),
        FakeReply(status=500, body={}),
        FakeReply(body={"refusal": "declined"}),
        FakeReply(body={}),
        FakeReply(body=None),
    ],
)
def test_failure_stops_no_hidden_retry(fixture_bytes, failure):
    transport = FakeTransport([failure, *success_replies()])
    with pytest.raises(SandboxAbort):
        run_fixture(
            fixture_bytes,
            provider=BoundedFakeProvider(transport),
            compile_hypothesis=fake_compile,
        )
    assert len(transport.requests) == 1


@pytest.mark.parametrize("phase", [0, 1])
@pytest.mark.parametrize(
    "field", ["uid", "selector", "manifest", "threshold", "namespace"]
)
def test_adversarial_concrete_fields_rejected_in_both_phases(
    fixture_bytes, phase, field
):
    replies = success_replies()
    body = dict(replies[phase].body)
    if phase == 0:
        body["metadata"] = {"nested": {field: "not admissible"}}
    else:
        body[field] = "not admissible"
    replies[phase] = replace(replies[phase], body=body)
    transport = FakeTransport(replies)
    with pytest.raises(SandboxAbort, match="runtime field"):
        run_fixture(
            fixture_bytes,
            provider=BoundedFakeProvider(transport),
            compile_hypothesis=fake_compile,
        )
    assert len(transport.requests) == phase + 1


@pytest.mark.parametrize(
    "phase,key,value",
    [
        (0, "source_incident_id", 1),
        (0, "blast_radius_estimate", "cartservice only"),
        (1, "target_hint", "cartservice"),
        (1, "source_cluster_id", 1),
        (1, "fault_type", "network_latency"),
    ],
)
def test_grounding_failures_not_silently_repaired(fixture_bytes, phase, key, value):
    replies = success_replies()
    replies[phase] = replace(replies[phase], body={**replies[phase].body, key: value})
    transport = FakeTransport(replies)
    with pytest.raises(SandboxAbort):
        run_fixture(
            fixture_bytes,
            provider=BoundedFakeProvider(transport),
            compile_hypothesis=fake_compile,
        )
    assert len(transport.requests) == phase + 1


def test_retry_and_total_deadline_budgets():
    timeout = FakeReply(failure="timeout", headers_received=False, bytes_received=0)
    transport = FakeTransport([timeout, timeout, *success_replies()])
    provider = BoundedFakeProvider(transport, sleep=lambda seconds: None)
    with pytest.raises(SandboxAbort):
        provider.complete("system", "user", UnknownScenarioDescription)
    assert len(transport.requests) == 2
    ticks = iter([0, 211])
    provider = BoundedFakeProvider(
        FakeTransport(success_replies()), clock=lambda: next(ticks)
    )
    with pytest.raises(SandboxAbort, match="deadline"):
        provider.complete("system", "user", UnknownScenarioDescription)
    assert not provider.transport.requests


def test_disallows_other_transport_and_duplicate_phase():
    class NetworkCapableTransport(FakeTransport):
        pass

    with pytest.raises(ValueError, match="concrete"):
        BoundedFakeProvider(NetworkCapableTransport([]))
    provider = BoundedFakeProvider(FakeTransport(success_replies()))
    provider.complete("s", "u", UnknownScenarioDescription)
    with pytest.raises(SandboxAbort, match="phase"):
        provider.complete("s", "u", UnknownScenarioDescription)
    assert len(provider.transport.requests) == 1


def test_queue_rejects_marker_loss_and_never_stores_executable_export():
    scope = Scope(gatekeeper_bypassed=True, label=DEMO_LABEL)
    queue = TemporaryQueue()
    with pytest.raises(ValueError, match="Scope"):
        queue.stage({"status": "SANDBOX_READY"}, scope)
    with pytest.raises(ValueError, match="Conflicting"):
        Scope(gatekeeper_bypassed=True).check()
    assert queue.entries == []


def test_compiler_scope_escape_stops(fixture_bytes):
    with pytest.raises(SandboxAbort, match="Compiler double"):
        run_fixture(
            fixture_bytes,
            provider=BoundedFakeProvider(FakeTransport(success_replies())),
            compile_hypothesis=lambda h: {"status": "READY", "target": "real-cluster"},
        )


def test_cli_audit_hook_blocks_network_secret_and_protected_reads(tmp_path):
    from scripts.run_advisor_sandbox import OfflineBoundary

    boundary = OfflineBoundary(tmp_path / "output", tmp_path / "fixture.json")
    for event in [
        "socket.connect",
        "socket.getaddrinfo",
        "subprocess.Popen",
        "os.system",
    ]:
        with pytest.raises(PermissionError):
            boundary.hook(event, ())
    for path in [
        tmp_path / ".env",
        tmp_path / "scratch/prospective-holdout/evidence.json",
    ]:
        with pytest.raises(PermissionError):
            boundary.hook("open", (str(path), "r", 0))
    assert len(boundary.denied) == 6


def test_size_budgets_stop_without_hidden_repair():
    transport = FakeTransport(success_replies())
    with pytest.raises(SandboxAbort, match="Prompt size"):
        BoundedFakeProvider(transport).complete(
            "s" * 65537, "u", UnknownScenarioDescription
        )
    assert not transport.requests
    transport = FakeTransport([FakeReply(body={"title": "x" * 65537})])
    with pytest.raises(SandboxAbort, match="Response size"):
        BoundedFakeProvider(transport).complete("s", "u", UnknownScenarioDescription)
    assert len(transport.requests) == 1


def test_describe_fallback_never_reaches_interpret(fixture_bytes):
    replies = success_replies()
    replies[0] = replace(
        replies[0], body={**replies[0].body, "metadata": {"describe_fallback": True}}
    )
    transport = FakeTransport(replies)
    with pytest.raises(SandboxAbort, match="Describe fallback"):
        run_fixture(
            fixture_bytes,
            provider=BoundedFakeProvider(transport),
            compile_hypothesis=fake_compile,
        )
    assert len(transport.requests) == 1
