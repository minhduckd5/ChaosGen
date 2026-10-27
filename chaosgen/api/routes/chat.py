"""
Conversational AI Chat Copilot routes (Stage 2b).

ZERO DIRECT EXECUTION INVARIANT:
  POST /v1/chat and POST /v1/chat/stream are suggestion-only. They MUST NOT
  call orchestrator approve_and_run, run_experiment, halt_active_experiment,
  or any other inject path. They do not hold the mutating lock.

  Staging to HITL is a separate human-gated route: POST /v1/chat/queue-action
  (requires X-Operator-Name + optional gateway secret). That path only calls
  run_ai_experiment (pending queue) — never approve_and_run.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import uuid
from typing import Any, AsyncGenerator

import yaml
from fastapi import APIRouter, HTTPException, Query
from starlette.responses import StreamingResponse

from chaosgen.api.deps import GatewaySecretDep, MutatingLockDep, OperatorDep, OrchestratorDep
from chaosgen.schemas.chat import (
    ActionCardPayload,
    ChatMessage,
    ChatRequest,
    ChatResponse,
)
from chaosgen.schemas.faults import (
    ChaosExperiment,
    FaultType,
    NetworkFaultSpec,
    ProcessFaultSpec,
    ResourceFaultSpec,
    TargetSpec,
    TargetType,
)
from chaosgen.schemas.scenarios import AdvisorReport

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/chat", tags=["chat"])

CHAT_SYSTEM_PROMPT = """\
You are ChaosGen's chaos-engineering agent. You chat to pin down a fault,
then emit ONE hatch-schema script only after the operator explicitly confirms.

SAFETY — ZERO DIRECT EXECUTION:
You never inject. You never claim a fault is running. Staging is a separate
human HITL step after the script exists.

AGENT LOOP:
1. If target service, namespace, fault_type, or duration is missing, ask only
   for the missing fields. Do NOT emit a ucal-action-card yet.
2. When the operator confirms (confirm, chốt, ok, queue, generate script),
   emit exactly one fenced block and a one-line note that HITL approval is
   still required.

```ucal-action-card
{
  "title": "Service Latency Degradation",
  "fault_type": "network_latency",
  "target": "checkout-service",
  "duration": "45s",
  "parameters": {"latency_ms": 300},
  "rationale": "Verify downstream circuit breaker trips as expected.",
  "confidence": 0.90,
  "namespace": "default"
}
```

Valid fault_type: network_latency, packet_loss, process_kill,
resource_exhaustion, node_failure, service_failure.
parameters map onto the Direct Hatch fault object (latency_ms, loss_percentage, cpu_percent).
"""

_STUB_REPLY = """Here is a recommendation for a safe HITL-staged latency probe.

```ucal-action-card
{
  "title": "Stub Latency Probe",
  "fault_type": "network_latency",
  "target": "frontend",
  "duration": "30s",
  "parameters": {"latency_ms": 200},
  "rationale": "Deterministic stub card for offline/CI chat testing.",
  "confidence": 0.88,
  "namespace": "default"
}
```

Queue this card to HITL for human approval — chat never injects.
"""


def _chat_stub_enabled() -> bool:
    return (os.environ.get("CHAOSGEN_CHAT_STUB") or "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def _extract_action_cards(text: str) -> list[ActionCardPayload]:
    cards: list[ActionCardPayload] = []
    marker = "```ucal-action-card"
    start = 0
    while True:
        pos = text.find(marker, start)
        if pos == -1:
            break
        end_pos = text.find("```", pos + len(marker))
        if end_pos == -1:
            break
        snippet = text[pos + len(marker) : end_pos].strip()
        start = end_pos + 3
        try:
            data = json.loads(snippet)
            yaml_content = yaml.safe_dump(data, sort_keys=False)
            cards.append(
                ActionCardPayload(
                    card_id=str(uuid.uuid4())[:8],
                    title=str(data.get("title", "Chaos Experiment")),
                    fault_type=str(data.get("fault_type", "network_latency")),
                    target=str(data.get("target", "unknown")),
                    duration=str(data.get("duration", "30s")),
                    parameters=dict(data.get("parameters") or {}),
                    rationale=str(data.get("rationale", "")),
                    confidence=float(data.get("confidence", 0.85)),
                    raw_ucal_yaml=yaml_content,
                    namespace=data.get("namespace") or "default",
                )
            )
        except Exception as parse_err:
            logger.warning("Failed to parse action card block: %s", parse_err)
    return cards


def _messages_to_prompts(req: ChatRequest) -> tuple[str, str]:
    system_parts = [CHAT_SYSTEM_PROMPT]
    if req.target_context:
        system_parts.append(f"\nActive infrastructure context: {req.target_context}")
    user_chunks: list[str] = []
    for m in req.messages:
        if m.role == "system":
            system_parts.append(m.content)
        elif m.role == "user":
            user_chunks.append(m.content)
        else:
            user_chunks.append(f"[assistant prior]: {m.content}")
    user_prompt = "\n\n".join(user_chunks).strip() or "(empty)"
    return "\n".join(system_parts), user_prompt


def _complete_chat_text(provider_name: str, system_prompt: str, user_prompt: str) -> str:
    """Free-text chat completion. Prefer Ollama /api/chat; fall back to stub on failure."""
    from chaosgen.config.secrets import MissingAPIKeyError

    if _chat_stub_enabled():
        return _STUB_REPLY

    # --- START MODIFICATION ---
    # MS-LLM-SOT: provider already resolved by route; do not hardcode ollama
    name = (provider_name or "").strip().lower()
    if not name:
        raise ValueError("chat provider_name is empty after resolve")
    # --- END MODIFICATION ---
    try:
        if name == "ollama":
            from chaosgen.advisor.llm_advisor import OllamaProvider

            provider = OllamaProvider()
            import requests

            resp = requests.post(
                f"{provider.base_url}/api/chat",
                json={
                    "model": provider.model,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "stream": False,
                    "options": {"temperature": 0.3, "num_ctx": 8192},
                },
                timeout=120,
            )
            resp.raise_for_status()
            return str(resp.json().get("message", {}).get("content") or "")
        # Cloud providers: use OpenAI-compatible chat without structured schema
        from chaosgen.advisor.llm_advisor import build_provider

        provider = build_provider(name)
        if hasattr(provider, "complete_raw"):
            raw = provider.complete_raw(system_prompt, user_prompt)
            if isinstance(raw, dict):
                return json.dumps(raw)
            return str(raw)
        raise RuntimeError(f"provider {name} has no free-text chat path")
    except MissingAPIKeyError:
        raise
    except Exception as exc:
        logger.warning("Chat LLM failed (%s): %s", name, exc)
        raise RuntimeError(f"Chat model failed ({name}): {exc}") from exc


def _resolve_chat_provider(req: ChatRequest) -> tuple[str, str]:
    """Cascade request → settings → raise HTTP 422."""
    from chaosgen.config.llm_resolve import LLMProviderUnresolved, resolve_llm_provider
    from chaosgen.config.settings import load_settings

    settings = load_settings()
    try:
        return resolve_llm_provider(req.provider, settings=settings)
    except LLMProviderUnresolved as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _card_to_experiment(card: ActionCardPayload) -> ChaosExperiment:
    ft_raw = (card.fault_type or "network_latency").strip().lower().replace("-", "_")
    aliases = {
        "network_delay": "network_latency",
        "latency": "network_latency",
        "pod_kill": "process_kill",
        "cpu_stress": "resource_exhaustion",
    }
    ft_raw = aliases.get(ft_raw, ft_raw)
    try:
        fault_type = FaultType(ft_raw)
    except ValueError:
        fault_type = FaultType.NETWORK_LATENCY

    duration = card.duration or "30s"
    params = card.parameters or {}
    if fault_type in (FaultType.NETWORK_LATENCY, FaultType.PACKET_LOSS):
        latency_ms = params.get("latency_ms")
        latency = f"{latency_ms}ms" if latency_ms is not None else params.get("latency")
        fault: Any = NetworkFaultSpec(
            fault_type=fault_type,
            duration=duration,
            latency=latency,
            loss_percentage=params.get("loss_percentage"),
        )
    elif fault_type == FaultType.RESOURCE_EXHAUSTION:
        if "cpu_cores" in params:
            raise HTTPException(status_code=422, detail="Absolute CPU dose is unsupported by the chat executor")
        fault = ResourceFaultSpec(
            fault_type=fault_type,
            duration=duration,
            cpu_percent=params.get("cpu_percent"),
            memory_percent=params.get("memory_percent"),
        )
    else:
        fault = ProcessFaultSpec(fault_type=fault_type, duration=duration)

    safe_name = re.sub(r"[^a-zA-Z0-9._-]+", "-", card.title).strip("-") or "chat-card"
    return ChaosExperiment(
        name=f"ai-chat-{safe_name}"[:80],
        description=card.rationale,
        target=TargetSpec(
            type=TargetType.SERVICE,
            name=card.target,
            namespace=card.namespace or "default",
        ),
        faults=[fault],
        rollback=True,
    )


@router.post("", response_model=ChatResponse, summary="Chat completion (suggestion-only)")
async def chat_completion(req: ChatRequest) -> ChatResponse:
    """
    Non-streaming conversational completion.

    ZERO DIRECT EXECUTION: this handler never touches the orchestrator.
    """
    from chaosgen.config.secrets import MissingAPIKeyError

    system_prompt, user_prompt = _messages_to_prompts(req)
    # --- START MODIFICATION ---
    # MS-LLM-SOT: cascade; MissingAPIKey → 4xx (never stub-as-success)
    provider_name, _source = _resolve_chat_provider(req)
    stubbed = _chat_stub_enabled()
    try:
        reply_text = await asyncio.to_thread(
            _complete_chat_text, provider_name, system_prompt, user_prompt
        )
    except MissingAPIKeyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    # --- END MODIFICATION ---
    if reply_text == _STUB_REPLY:
        stubbed = True
    action_cards = _extract_action_cards(reply_text)
    return ChatResponse(
        message=ChatMessage(role="assistant", content=reply_text),
        action_cards=action_cards,
        stubbed=stubbed,
    )


@router.post("/stream", summary="Chat SSE stream (suggestion-only)")
async def chat_stream(req: ChatRequest) -> StreamingResponse:
    """
    SSE token stream. Completes full text then emits coarse token chunks
    (honest pseudo-stream when provider has no native token API).

    ZERO DIRECT EXECUTION: never touches the orchestrator.
    """
    from chaosgen.config.secrets import MissingAPIKeyError, provider_credential_status

    system_prompt, user_prompt = _messages_to_prompts(req)
    # --- START MODIFICATION ---
    # MS-LLM-SOT: resolve before SSE so missing key is HTTP 4xx (not mid-stream error)
    provider_name, _source = _resolve_chat_provider(req)
    if not _chat_stub_enabled():
        ready, cred_msg = provider_credential_status(provider_name)
        if not ready:
            raise HTTPException(status_code=422, detail=cred_msg)
    # --- END MODIFICATION ---

    async def token_generator() -> AsyncGenerator[str, None]:
        try:
            reply_text = await asyncio.to_thread(
                _complete_chat_text, provider_name, system_prompt, user_prompt
            )
            # Coarse chunking for UI streaming UX
            words = re.findall(r"\S+\s*", reply_text) or [reply_text]
            for word in words:
                chunk = json.dumps({"token": word})
                yield f"event: token\ndata: {chunk}\n\n"
                await asyncio.sleep(0)

            for card in _extract_action_cards(reply_text):
                card_chunk = json.dumps(card.model_dump())
                yield f"event: action_card\ndata: {card_chunk}\n\n"

            yield "event: done\ndata: {}\n\n"
        except MissingAPIKeyError as exc:
            err_chunk = json.dumps({"error": str(exc)})
            yield f"event: error\ndata: {err_chunk}\n\n"
        except Exception as exc:
            logger.error("Chat stream error: %s", exc)
            err_chunk = json.dumps({"error": str(exc)})
            yield f"event: error\ndata: {err_chunk}\n\n"

    return StreamingResponse(token_generator(), media_type="text/event-stream")


@router.post(
    "/queue-action",
    summary="Human-gated: stage Action Card into HITL pending queue",
    description=(
        "Requires X-Operator-Name. Stages experiment via run_ai_experiment only. "
        "Does NOT call approve_and_run — Zero Direct Execution from chat preserved."
    ),
)
def queue_action_card(
    card: ActionCardPayload,
    orch: OrchestratorDep,
    lock: MutatingLockDep,
    operator: OperatorDep,
    _: GatewaySecretDep,
    force: bool = Query(False, description="Replace existing unapproved pending queue"),
) -> dict[str, Any]:
    experiment = _card_to_experiment(card)
    with lock:
        if orch.pending_experiments and not force:
            dropped = [getattr(e, "name", str(e)) for e in orch.pending_experiments]
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Queue contains {len(dropped)} unapproved scenario(s): "
                    f"{', '.join(dropped)}. Pass ?force=true to replace."
                ),
            )
        replaced = len(orch.pending_experiments) if orch.pending_experiments else 0
        orch.set_audit_context(actor=operator, path_used="api_hitl")
        orch.run_ai_experiment(
            AdvisorReport(
                anomalies_found=1,
                generated_experiments=[experiment],
            )
        )
        return {
            "queued": True,
            "injected": False,
            "name": experiment.name,
            "state": orch.state,
            "replaced_unapproved_count": replaced,
            "path_used": "api_hitl",
        }
