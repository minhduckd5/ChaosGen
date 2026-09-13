# Stage 2b Verification Evidence (Raw — 2026-09-13)

Stage 2b = AI Chat Copilot. **Zero Direct Execution** is the primary safety invariant.

Branch: `feat/api-layer-explore` working tree after Stage 2b.

Skill applied: `python-pro` (FastAPI/Pydantic routes + pytest).

**Addendum (same day — Claude ZDE double-check):** §§A–C below answer the three review items with full mutate inventory grep, raw `chat.py` / AST source, and structural (non-LLM) honesty.

---

## Scope delivered

| Item | Location |
|------|----------|
| Schemas | `chaosgen/schemas/chat.py` |
| Routes | `chaosgen/api/routes/chat.py` — `POST /v1/chat`, `POST /v1/chat/stream`, `POST /v1/chat/queue-action` |
| Router mount | `chaosgen/api/app.py:100` `include_router(chat.router)` |
| SPA | `AIChatDrawer.tsx`, `ActionCard.tsx` (Queue→HITL + ConfirmDialog only) |
| TopBar | COPILOT toggle |
| Stub for CI | `CHAOSGEN_CHAT_STUB=1` |

---

## Zero Direct Execution (required gate)

### Claim (one line)

`POST /v1/chat` and `POST /v1/chat/stream` have **no orchestrator dependency injection** and cannot inject; only human-gated `POST /v1/chat/queue-action` may call `run_ai_experiment` (HITL stage) and returns `injected: false`. Injection still requires a separate operator call to `POST /v1/pending/{index}/approve`.

### Runtime proof

Command:

```text
python -m pytest tests/test_api_chat.py -q --tb=short --no-cov
```

Raw (after AST harden):

```text
....                                                                     [100%]
4 passed, 1 warning in 4.62s
```

Tests:
1. `test_chat_does_not_mutate_orchestrator` — after `/v1/chat`, `state==idle`, `pending==[]`
2. `test_chat_stream_does_not_mutate` — same for `/stream`
3. `test_chat_route_ast_forbids_inject_calls` — full mutate blacklist + no `orch` DI in suggestion handlers
4. `test_queue_action_stages_hitl_does_not_inject` — queues to `pending_approval`, `injected=false`, never `injecting`

### Frontend ActionCard

No Approve / Execute / Direct Hatch buttons. Only **Queue to HITL Review** → ConfirmDialog → `api.queueChatAction` → `/v1/chat/queue-action`.

---

## A. Full orchestrator mutate inventory + expanded grep (Claude #1)

### A.1 Public `ChaosOrchestrator` methods (raw `inspect`)

Command:

```text
python -c "import inspect; from chaosgen.orchestrator import ChaosOrchestrator; ..."
```

Raw public method names:

```text
approve_and_run
configure_inject_from_form
execute_action
get_all_actions
get_all_status
get_module
get_module_actions
get_module_status
get_pending_experiments
halt_active_experiment
inject_gc
list_modules
refine_scenario
reject_all
reject_pending_at
reload_cg_settings
run_ai_experiment
run_ctk_experiment
run_experiment
run_experiment_suite
set_audit_context
set_execution_environment
```

**Mutate-capable subset used for grep/AST** (excludes pure getters/`list_modules`/`get_*`):

```text
approve_and_run, configure_inject_from_form, execute_action, halt_active_experiment,
inject_gc, refine_scenario, reject_all, reject_pending_at, reload_cg_settings,
run_ai_experiment, run_ctk_experiment, run_experiment, run_experiment_suite,
set_audit_context, set_execution_environment
```

Plus API/route aliases & private inject helpers:

```text
run_direct_experiment, _execute_injection, injection_complete
```

### A.2 Expanded grep on `chat.py`

Command:

```text
rg -n "approve_and_run|configure_inject_from_form|execute_action|halt_active_experiment|inject_gc|refine_scenario|reject_all|reject_pending_at|reload_cg_settings|run_ai_experiment|run_ctk_experiment|run_experiment|run_experiment_suite|set_audit_context|set_execution_environment|run_direct_experiment|_execute_injection|injection_complete|approve_pending" chaosgen/api/routes/chat.py
```

Raw:

```text
6:  call orchestrator approve_and_run, run_experiment, halt_active_experiment,
11:  run_ai_experiment (pending queue) — never approve_and_run.
311:        "Requires X-Operator-Name. Stages experiment via run_ai_experiment only. "
312:        "Does NOT call approve_and_run — Zero Direct Execution from chat preserved."
335:        orch.set_audit_context(actor=operator, path_used="api_hitl")
336:        orch.run_ai_experiment(
```

Interpretation:
- Lines 6, 11, 311–312 = **comments/docstrings only**
- **Executable** matches: only `queue_action_card` → `set_audit_context` + `run_ai_experiment`
- **Zero** hits for `run_direct_experiment`, `run_experiment`, `approve_and_run`, `halt_active_experiment`, `execute_action`, `inject_gc`, etc.

Companion: where `orch` / deps appear:

```text
rg -n "orch\.|OrchestratorDep|MutatingLockDep" chaosgen/api/routes/chat.py
```

Raw:

```text
28:from chaosgen.api.deps import GatewaySecretDep, MutatingLockDep, OperatorDep, OrchestratorDep
317:    orch: OrchestratorDep,
318:    lock: MutatingLockDep,
325:        if orch.pending_experiments and not force:
326:            dropped = [getattr(e, "name", str(e)) for e in orch.pending_experiments]
334:        replaced = len(orch.pending_experiments) if orch.pending_experiments else 0
335:        orch.set_audit_context(actor=operator, path_used="api_hitl")
336:        orch.run_ai_experiment(
346:            "state": orch.state,
```

→ `OrchestratorDep` / `orch` appear **only** in `queue_action_card` (and the module import). Suggestion handlers have no `orch` parameter.

### A.3 AST test mechanism (verbatim)

Source: `tests/test_api_chat.py` — `test_chat_route_ast_forbids_inject_calls` (hardened):

```python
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
        target_fns = {
            "chat_completion",
            "chat_stream",
            "_complete_chat_text",
            "_extract_action_cards",
            "_messages_to_prompts",
            "_chat_stub_enabled",
        }
```

Mechanism (not “guess 3 names”):
1. **Blacklist** = full mutate-capable orchestrator public surface + route alias + private inject helpers.
2. Scope = **suggestion-only** function bodies only (`queue_action_card` excluded on purpose).
3. Extra structural check: those functions must not mention `orch` / `OrchestratorDep` / `MutatingLockDep` at all (no DI path).

---

## B. Raw source — `queue_action_card` + full `chat.py` (Claude #2)

### B.1 `queue_action_card` (verbatim)

```python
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
```

Only orch calls: `set_audit_context` + `run_ai_experiment`. No `approve_and_run` / `run_experiment` / inject branch.

### B.2 Full module `chaosgen/api/routes/chat.py` (350 lines — verbatim)

```python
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
You are an expert Chaos Engineering & SRE AI Assistant powering ChaosGen.
Help operators explain anomalies and recommend fault-injection experiments.

SAFETY INVARIANT — ZERO DIRECT EXECUTION:
You do NOT execute commands. You only generate recommendations and explanations.
You never claim that a fault has been injected.

When recommending a fault injection scenario, enclose metadata in a fenced
code block with type ucal-action-card:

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

Valid fault_type values: network_latency, packet_loss, process_kill,
resource_exhaustion, node_failure, service_failure.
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
    if _chat_stub_enabled():
        return _STUB_REPLY

    name = (provider_name or "ollama").lower()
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
    except Exception as exc:
        logger.warning("Chat LLM failed (%s); returning stub reply: %s", name, exc)
        return _STUB_REPLY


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
    system_prompt, user_prompt = _messages_to_prompts(req)
    provider_name = req.provider or "ollama"
    stubbed = _chat_stub_enabled()
    reply_text = await asyncio.to_thread(
        _complete_chat_text, provider_name, system_prompt, user_prompt
    )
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
    system_prompt, user_prompt = _messages_to_prompts(req)
    provider_name = req.provider or "ollama"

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
        except Exception as exc:
            logger.error("Chat stream error: %s", exc)
            err_chunk = json.dumps({"error": str(exc)})
            yield f"event: error\ndata: {err_chunk}\n\n"

    return StreamingResponse(token_generator(), media_type="text/event-stream")


# queue_action_card — see §B.1 above (same file, lines 307–349)
```

(`queue_action_card` body is identical to §B.1; omitted here only to avoid triple-paste — file on disk is contiguous through line 350.)

---

## C. Stub vs real LLM — structural honesty (Claude #3)

**One-line claim:** Even with a live LLM (no stub) that outputs text saying “inject now” / “run immediately”, `POST /v1/chat` and `POST /v1/chat/stream` still only return strings + parsed ActionCard JSON — they have **no code path** to the orchestrator; injection is **impossible** from those routes and **always** requires a separate human action: UI ConfirmDialog → `POST /v1/chat/queue-action` (stage only) → later human `POST /v1/pending/{index}/approve` (inject).

Why stub does not weaken the invariant:
- Stub only changes `_complete_chat_text` return value (string content).
- `chat_completion` / `chat_stream` signatures are `(req: ChatRequest)` — no `OrchestratorDep`.
- LLM output is never `eval`’d / never mapped to orchestrator method calls; at most `_extract_action_cards` parses fenced JSON into Pydantic cards for the UI.

---

## Route inventory delta (Stage 2b)

| Metric | Value |
|--------|-------|
| Prior canonical (Stage 1, alias removed) | 22 |
| New chat bindings | **3** (`""`, `/stream`, `/queue-action`) |
| Canonical total | **25** |
| `include_router` count | **12** (was 11; +chat) |

```text
chaosgen/api/app.py:100:    app.include_router(chat.router)
```

---

## Full suite + web build (unchanged from prior capture)

```text
TOTAL                                           13407   3638    73%
Required test coverage of 70% reached. Total coverage: 72.86%
736 passed, 2 skipped, 39 warnings in 254.29s (0:04:14)
EXIT: 0

npm run build → EXIT 0
```

AST harden re-check: `pytest tests/test_api_chat.py --no-cov` → **4 passed** (4.62s).

---

## STOP GATE

- Stage 2b ZDE evidence tightened for Claude double-check; **still no Stage 3** until Operator re-authorizes.
