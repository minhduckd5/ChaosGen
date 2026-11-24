"""Synthetic Advisor orchestration with an in-memory transport and queue only.

No provider factory, production store, inventory, execution API or credential
loader is reachable here. Compiler integration is injected by an isolated CLI.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict

from chaosgen.advisor.context_builder import ScenarioContext
from chaosgen.advisor.llm_advisor import LLMAdvisor, LLMProvider
from chaosgen.advisor.scenario_describer import ScenarioDescriber
from chaosgen.ml.gatekeeper import IncidentGatekeeper
from chaosgen.schemas.discovery import (
    ArchitectureType,
    EnvironmentProfile,
    EnvironmentType,
    ObservabilityProfile,
    ServiceMap,
    ServiceNode,
)
from chaosgen.schemas.faults import FaultType
from chaosgen.schemas.incidents import IncidentCandidate, IncidentVerdict
from chaosgen.schemas.scenarios import (
    AnomalyCluster,
    AnomalySummary,
    FaultHypothesis,
    UnknownScenarioDescription,
)

FIXTURE_SHA256 = "4c3813f035ba5b66b2495fdca26f981aeaaaec1c8ae2b757c242681787d5f48a"
DEMO_LABEL = "demo, gatekeeper bypassed"


def canonical_hash(value) -> str:
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


class SandboxAbort(BaseException):
    """Terminal cancellation, deliberately outside legacy Advisor repair loops.

    The runner catches this explicitly. Ordinary Exception handlers in Describe /
    Advisor must not turn schema/target/refusal failures into hidden retry calls.
    """


class Scope(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    synthetic: Literal[True] = True
    origin: Literal["synthetic_fixture"] = "synthetic_fixture"
    execution_authorized: Literal[False] = False
    gatekeeper_bypassed: bool = False
    label: str = "sandbox, ordinary gatekeeper"

    def check(self):
        expected = (
            DEMO_LABEL if self.gatekeeper_bypassed else "sandbox, ordinary gatekeeper"
        )
        if self.label != expected:
            raise ValueError("Conflicting visible scope marker")


@dataclass(frozen=True)
class FakeReply:
    body: dict | None = None
    status: int = 200
    headers_received: bool | None = True
    bytes_received: int = 1
    elapsed_seconds: float = 0
    delivery: Literal["sent", "not_sent", "unknown"] = "sent"
    failure: str | None = None


class FakeTransport:
    """No HTTP library, socket, DNS, subprocess or endpoint configuration."""

    def __init__(self, replies: list[FakeReply]):
        self.replies = list(replies)
        self.requests: list[dict] = []

    def send(self, request: dict) -> FakeReply:
        self.requests.append(request)
        if not self.replies:
            raise SandboxAbort("Fake transport exhausted")
        return self.replies.pop(0)


_RUNTIME_KEYS = {
    "uid",
    "pod_uid",
    "pod_uids",
    "entity_uid",
    "selector",
    "namespace",
    "manifest",
    "threshold",
    "duration",
    "rbac",
    "action",
    "faults",
    "cpu_percent",
    "memory_mb",
    "compile_revision",
    "target_snapshot",
}


def reject_runtime_fields(value):
    if isinstance(value, dict):
        for key, child in value.items():
            normalized = str(key).lower()
            if normalized in _RUNTIME_KEYS or normalized.endswith(
                ("_uid", "_selector", "_threshold")
            ):
                raise SandboxAbort("Declarative output contains runtime field")
            reject_runtime_fields(child)
    elif isinstance(value, list):
        for child in value:
            reject_runtime_fields(child)


class BoundedFakeProvider(LLMProvider):
    """Two phases, three sends, one no-response retry; never repairs a response."""

    def __init__(
        self, transport: FakeTransport, *, clock=time.monotonic, sleep=time.sleep
    ):
        if type(transport) is not FakeTransport:
            raise ValueError("Only the concrete in-memory fake transport is admitted")
        self.transport, self.clock, self.sleep = transport, clock, sleep
        self.started = clock()
        self.attempts = 0
        self.retried = False
        self.phases: list[str] = []
        self.prompt_specs: list[dict] = []
        self.audit: list[dict] = []

    def complete(self, system_prompt, user_prompt, response_model):
        expected = (UnknownScenarioDescription, FaultHypothesis)
        if len(self.phases) >= 2 or response_model is not expected[len(self.phases)]:
            raise SandboxAbort("Unexpected phase or hidden caller retry")
        phase = (
            "describe" if response_model is UnknownScenarioDescription else "interpret"
        )
        request = {
            "phase": phase,
            "system_prompt_sha256": hashlib.sha256(system_prompt.encode()).hexdigest(),
            "user_prompt_sha256": hashlib.sha256(user_prompt.encode()).hexdigest(),
            "schema_sha256": canonical_hash(response_model.model_json_schema()),
            "transport": "in_memory_fake",
            "timeout_seconds": 60,
        }
        # Pin this exact request before its first simulated send.
        self.prompt_specs.append(dict(request))
        self.phases.append(phase)
        if len(system_prompt.encode()) + len(user_prompt.encode()) > 64 * 1024:
            raise SandboxAbort("Prompt size budget exceeded")
        while True:
            remaining = 210 - (self.clock() - self.started)
            if self.attempts >= 3 or remaining <= 0:
                raise SandboxAbort("Wire budget or total deadline exhausted")
            request["timeout_seconds"] = min(60, remaining)
            self.attempts += 1
            reply = self.transport.send(dict(request))
            entry = {
                "phase": phase,
                "attempt": self.attempts,
                "delivery": reply.delivery,
                "headers_received": reply.headers_received,
                "bytes_received": reply.bytes_received,
                "possible_duplicate_upstream_inference": bool(
                    reply.failure and reply.delivery != "not_sent"
                ),
                "response_sha256": canonical_hash(reply.body)
                if reply.body is not None
                else None,
                "scope": Scope().model_dump(),
            }
            self.audit.append(entry)
            if reply.elapsed_seconds < 0 or reply.bytes_received < 0:
                raise SandboxAbort("Invalid fake transport observation")
            expired = (
                reply.elapsed_seconds > request["timeout_seconds"]
                or self.clock() - self.started >= 210
            )
            if reply.failure or expired:
                if (
                    reply.failure in ("timeout", "connection")
                    and reply.headers_received is False
                    and reply.bytes_received == 0
                    and not self.retried
                    and self.attempts < 3
                    and remaining > 1
                    and self.clock() - self.started + 1 < 210
                ):
                    self.retried = True
                    self.sleep(1)
                    continue
                raise SandboxAbort("Transport failure or ambiguous response receipt")
            if (
                reply.headers_received is not True
                or reply.bytes_received == 0
                or reply.status != 200
            ):
                raise SandboxAbort("Status or response evidence failure")
            if not isinstance(reply.body, dict) or "refusal" in reply.body:
                raise SandboxAbort("Refusal or malformed response")
            if len(json.dumps(reply.body).encode()) > 64 * 1024:
                raise SandboxAbort("Response size budget exceeded")
            reject_runtime_fields(reply.body)
            try:
                result = response_model.model_validate(reply.body)
            except Exception as exc:
                raise SandboxAbort("Schema rejected response") from exc
            if response_model is UnknownScenarioDescription:
                if (
                    result.source_incident_id != 9001
                    or result.confidence < 0.6
                    or result.suggested_fault_type != FaultType.RESOURCE_EXHAUSTION
                    or "frontend" not in result.blast_radius_estimate
                    or result.knowledge_state.value != "described"
                ):
                    raise SandboxAbort("Describe grounding mismatch")
            elif (
                result.source_cluster_id != 9001
                or result.target_hint != "frontend"
                or result.fault_type != FaultType.RESOURCE_EXHAUSTION
                or result.confidence < 0.6
            ):
                raise SandboxAbort("Hypothesis target/family mismatch")
            return result


class TemporaryQueue:
    """Ephemeral DTOs only; never an executable ChaosExperiment export."""

    def __init__(self):
        self.entries: list[dict] = []

    def stage(self, card: dict, scope: Scope):
        scope.check()
        if (
            card.get("scope") != scope.model_dump()
            or card.get("status") != "SANDBOX_READY"
        ):
            raise ValueError("Scope marker lost before temporary staging")
        if set(card) != {"status", "target", "inventory", "scope", "title"}:
            raise ValueError("Only non-executable card fields are admitted")
        encoded = json.loads(json.dumps(card, allow_nan=False))
        if encoded["scope"] != scope.model_dump():
            raise ValueError("Scope marker lost in serialization")
        self.entries.append(encoded)


def run_fixture(
    fixture_bytes: bytes,
    *,
    provider: BoundedFakeProvider,
    compile_hypothesis: Callable,
    demo_a=False,
) -> dict:
    """Ordinary fixture gate always runs; A is a separate visibly labeled context."""
    if hashlib.sha256(fixture_bytes).hexdigest() != FIXTURE_SHA256:
        raise ValueError("Preregistered fixture hash mismatch")
    fixture = json.loads(fixture_bytes)
    cluster = AnomalyCluster.model_validate(fixture["cluster"])
    summary = AnomalySummary.model_validate(fixture["summary"])
    candidates, dropped = IncidentGatekeeper().filter(
        [cluster],
        fixture["lookback_hours"],
        [summary],
        state_store=None,
    )
    if dropped or len(candidates) != 1:
        raise SandboxAbort("Fixture did not pass ordinary gate")
    candidate = candidates[0]
    if (
        candidate.verdict.value != "eligible"
        or candidate.frequency != 2
        or candidate.severity != 0.75
        or not candidate.passes_downstream
    ):
        raise SandboxAbort("Unexpected ordinary fixture verdict")
    scope = Scope(
        gatekeeper_bypassed=demo_a,
        label=DEMO_LABEL if demo_a else "sandbox, ordinary gatekeeper",
    )
    scope.check()
    if demo_a:
        # A separate demo context bypasses routing. The control fixture above
        # still verifies the unmodified ordinary gate; no real model is used.
        candidate = IncidentCandidate(
            cluster_id=9001,
            frequency=2,
            severity=0.75,
            service_target="frontend",
            verdict=IncidentVerdict.ELIGIBLE,
            rationale="Owner-approved synthetic demo A bypass",
            metadata={"skip_gatekeeper": True},
        )
    candidate.metadata["scope"] = scope.model_dump()
    context = ScenarioContext(
        architecture_type=ArchitectureType.MICROSERVICES,
        service_map=ServiceMap(nodes=[ServiceNode(id="frontend", name="frontend")]),
        environment=EnvironmentProfile(type=EnvironmentType.KUBERNETES),
        observability=ObservabilityProfile(has_metrics=True),
        anomalies=[summary],
        safety_summary="synthetic compiler doubles; execution forbidden",
    )
    description = ScenarioDescriber(provider=provider, max_retries=1).describe(
        candidate, summary, context
    )
    if (
        description.metadata.get("describe_fallback")
        or description.knowledge_state.value != "described"
        or description.confidence < 0.6
    ):
        raise SandboxAbort("Describe fallback is not a sandbox success")
    hypotheses = LLMAdvisor(provider=provider).interpret_anomalies(
        [summary],
        context,
        {9001: description},
    )
    if len(hypotheses) != 1:
        raise SandboxAbort("No grounded declarative hypothesis")
    compiled = compile_hypothesis(hypotheses[0])
    if compiled != {
        "status": "SANDBOX_READY",
        "target": "frontend",
        "inventory": "synthetic",
    }:
        raise SandboxAbort("Compiler double escaped its admitted scope")
    card = {**compiled, "scope": scope.model_dump(), "title": description.title}
    queue = TemporaryQueue()
    queue.stage(card, scope)
    audit = [{**event, "scope": scope.model_dump()} for event in provider.audit]
    result = {
        "status": "mock_pass",
        "scope": scope.model_dump(),
        "candidate": candidate.model_dump(mode="json"),
        "card": card,
        "temporary_queue": queue.entries,
        "audit": audit,
        "ordinary_fixture_gate_verified": True,
        "model_generated_anomaly": False,
        "real_provider_called": False,
        "real_cluster_verified": False,
        "web_visible_label_verified": False,
        "run_spec": {
            "prompt_specs": provider.prompt_specs,
            "fixture_sha256": FIXTURE_SHA256,
            "authorization_ready": False,
            "routing_status": "upstream_unverified",
            "transport": "in_memory_fake",
            "wire_attempts": provider.attempts,
        },
    }
    result["run_spec_sha256"] = canonical_hash(result["run_spec"])
    return result


def success_replies() -> list[FakeReply]:
    """Invented software responses; not model outputs or measured fault evidence."""
    return [
        FakeReply(
            body={
                "title": "Synthetic frontend CPU incident",
                "root_cause_hypothesis": "Declared fixture CPU deviation motivates a resource hypothesis",
                "repro_steps": [
                    "Observe the declared frontend CPU signal",
                    "Compare frontend response health",
                ],
                "blast_radius_estimate": "frontend only in a synthetic fixture",
                "suggested_fault_type": FaultType.RESOURCE_EXHAUSTION.value,
                "confidence": 0.8,
                "source_incident_id": 9001,
                "knowledge_state": "described",
            }
        ),
        FakeReply(
            body={
                "fault_type": FaultType.RESOURCE_EXHAUSTION.value,
                "target_hint": "frontend",
                "rationale": "Synthetic CPU feature supports a resource exhaustion hypothesis",
                "confidence": 0.8,
                "source_cluster_id": 9001,
                "expected_effect": "Frontend responsiveness degrades under resource pressure",
                "sli_reference": "frontend responsiveness",
                "rollback_intent": "Release resource pressure",
            }
        ),
    ]
