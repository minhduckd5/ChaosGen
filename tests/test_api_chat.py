"""Stage 2b chat routes — Zero Direct Execution + HITL queue-action."""

from __future__ import annotations

import ast
import threading
from pathlib import Path

import pytest

from chaosgen.api.app import create_app
from chaosgen.orchestrator import ChaosOrchestrator
from chaosgen.schemas.chat import ActionCardPayload

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture
def orch() -> ChaosOrchestrator:
    return ChaosOrchestrator()


@pytest.fixture
def client(orch: ChaosOrchestrator, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("CHAOSGEN_CHAT_STUB", "1")
    app = create_app(orchestrator=orch, mutating_lock=threading.Lock())
    with TestClient(app) as test_client:
        yield test_client


CHAT_BODY = {
    "messages": [{"role": "user", "content": "Propose a latency fault for frontend"}],
}


class TestChatZeroDirectExecution:
    def test_chat_does_not_mutate_orchestrator(self, client: TestClient, orch: ChaosOrchestrator):
        before_state = orch.state
        before_pending = list(orch.pending_experiments)
        resp = client.post("/v1/chat", json=CHAT_BODY)
        assert resp.status_code == 200
        data = resp.json()
        assert data["message"]["role"] == "assistant"
        assert data["stubbed"] is True
        assert len(data["action_cards"]) >= 1
        assert orch.state == before_state
        assert orch.pending_experiments == before_pending
        assert orch.state == "idle"
        assert orch.pending_experiments == []

    def test_chat_stream_does_not_mutate(self, client: TestClient, orch: ChaosOrchestrator):
        resp = client.post("/v1/chat/stream", json=CHAT_BODY)
        assert resp.status_code == 200
        body = resp.text
        assert "event: token" in body
        assert "event: action_card" in body or "event: done" in body
        assert orch.state == "idle"
        assert orch.pending_experiments == []

    def test_chat_route_ast_forbids_inject_calls(self):
        """Static proof: suggestion-only handlers never call orch mutate methods.

        Mechanism: blacklist of *all* public ChaosOrchestrator mutate-capable
        method names (from inspect.getmembers), applied only inside
        chat_completion / chat_stream / LLM helpers — NOT queue_action_card.
        Also asserts those handlers never reference OrchestratorDep / orch /
        MutatingLockDep (structural: no DI path to the orchestrator).
        """
        path = Path(__file__).resolve().parents[1] / "chaosgen" / "api" / "routes" / "chat.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        # Full mutate-capable public surface (inspect ChaosOrchestrator) + API alias
        forbidden = {
            "approve_and_run",
            "configure_inject_from_form",
            "execute_action",
            "halt_active_experiment",
            "inject_gc",
            "refine_scenario",
            "reject_all",
            "reject_pending_at",
            "reload_cg_settings",
            "run_ai_experiment",
            "run_ctk_experiment",
            "run_experiment",
            "run_experiment_suite",
            "set_audit_context",
            "set_execution_environment",
            "run_direct_experiment",
            "_execute_injection",
            "injection_complete",
        }
        orch_tokens = {"OrchestratorDep", "MutatingLockDep", "orch"}
        # Only inspect suggestion-only handlers + pure text helpers
        target_fns = {
            "chat_completion",
            "chat_stream",
            "_complete_chat_text",
            "_extract_action_cards",
            "_messages_to_prompts",
            "_chat_stub_enabled",
        }
        found_forbidden: set[str] = set()
        found_orch_tokens: set[str] = set()

        class Visitor(ast.NodeVisitor):
            def __init__(self) -> None:
                self._in_target = False

            def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
                prev = self._in_target
                self._in_target = node.name in target_fns
                self.generic_visit(node)
                self._in_target = prev

            def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
                prev = self._in_target
                self._in_target = node.name in target_fns
                self.generic_visit(node)
                self._in_target = prev

            def visit_Attribute(self, node: ast.Attribute) -> None:
                if self._in_target and node.attr in forbidden:
                    found_forbidden.add(node.attr)
                self.generic_visit(node)

            def visit_Name(self, node: ast.Name) -> None:
                if self._in_target and node.id in forbidden:
                    found_forbidden.add(node.id)
                if self._in_target and node.id in orch_tokens:
                    found_orch_tokens.add(node.id)
                self.generic_visit(node)

            def visit_arg(self, node: ast.arg) -> None:
                if self._in_target and node.arg in orch_tokens:
                    found_orch_tokens.add(node.arg)
                if self._in_target and node.annotation is not None:
                    for child in ast.walk(node.annotation):
                        if isinstance(child, ast.Name) and child.id in orch_tokens:
                            found_orch_tokens.add(child.id)
                self.generic_visit(node)

        Visitor().visit(tree)
        assert found_forbidden == set(), (
            f"suggestion-only chat handlers call forbidden mutate symbols: {found_forbidden}"
        )
        assert found_orch_tokens == set(), (
            f"suggestion-only handlers must not DI/reference orch: {found_orch_tokens}"
        )
    def test_queue_action_stages_hitl_does_not_inject(self, client: TestClient, orch: ChaosOrchestrator):
        card = ActionCardPayload(
            card_id="abcd1234",
            title="Latency Probe",
            fault_type="network_latency",
            target="frontend",
            duration="30s",
            parameters={"latency_ms": 150},
            rationale="Stage 2b ZDE test",
            confidence=0.9,
            raw_ucal_yaml="title: Latency Probe\n",
            namespace="default",
        )
        denied = client.post("/v1/chat/queue-action", json=card.model_dump())
        assert denied.status_code == 401

        resp = client.post(
            "/v1/chat/queue-action",
            json=card.model_dump(),
            headers={"X-Operator-Name": "chat-tester"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["queued"] is True
        assert data["injected"] is False
        assert orch.state == "pending_approval"
        assert len(orch.pending_experiments) == 1
        assert orch.pending_experiments[0].name.startswith("ai-chat-")
        # Still not injecting — operator must approve separately
        assert orch.state != "injecting"
