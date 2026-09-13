# Stage 2 Detailed Technical Specification: HITL Console, Conversational AI Chat Copilot & Security Hardening

> **Plan todo split (2026-09-13):** Execution tracking uses **two** todos — `stage_2a_hitl_security` (HITL/auth/halt only) and `stage_2b_ai_chat_copilot` (chat routes + drawer). This file remains the shared technical spec; authorize 2a and 2b independently.

## Stage 2a — HITL & Security (no chat)

Scope: TanStack Query on Telemetry/Experiments HITL surfaces, Gateway Secret, ConfirmDialog, `path_used="api_halt"`, Target-Scoped HALT.

## Stage 2b — Chat Copilot (separate slice)

Scope: `POST /v1/chat`, `POST /v1/chat/stream`, `AIChatDrawer`, `ActionCard`, Zero Direct Execution.

---

## 1. Context & Blast Radius Analysis
- **Domain Scope:** AIOps, Generative AI, SRE Safety Gates, Human-in-the-Loop (HITL).
- **Core Thesis Identity:** Directly delivers the core capability of *"An AI Assistant for Chaos Engineering"*: conversational copilot that turns natural language into validated UCAL chaos manifests and explains complex distributed anomalies.
- **Target Files to Modify/Create:**
  - `chaosgen/schemas/chat.py` (Pydantic schemas for Chat request/response and Action Cards)
  - `chaosgen/api/routes/chat.py` (FastAPI router for `/v1/chat` and `/v1/chat/stream`)
  - `chaosgen/api/app.py` (Register `chat.router`)
  - `chaosgen/api/routes/control.py` (Update `/v1/halt` to record `path_used="api_halt"` and support target scoping)
  - `web/src/components/AIChatDrawer.tsx` (Slide-over conversational assistant drawer)
  - `web/src/components/ActionCard.tsx` (Interactive card rendering generated UCAL with HITL staging actions)
  - `web/src/components/ConfirmDialog.tsx` (Accessible 2-step confirmation modal with Primary and Danger modes)
  - `web/src/pages/TelemetryAdvisorPage.tsx` (Refactor to use TanStack Query hooks and Action Card ingestion)
  - `web/src/pages/ExperimentsPage.tsx` (Target-Scoped and Global HALT buttons)
  - `web/src/lib/api.ts` (API bindings for chat and gateway secret headers)
- **Blast Radius & SRE Safety Invariant:**
  - **Zero Direct Execution from Chat:** The AI Chat Assistant operates under a strict `Read-Only / Suggestion-Only` policy. It CANNOT directly invoke mutation APIs (`/v1/experiments/run` or `/v1/pending/.../approve`). Every generated scenario is wrapped in an `ActionCard` that requires the human operator to manually click `[Queue to HITL]` and pass through the two-step `ConfirmDialog` verification gate.

---

## 2. Technical Blueprint & Concrete Implementations

### A. Chat Engine Schemas & Backend Router (`chaosgen/schemas/chat.py` & `chaosgen/api/routes/chat.py`)

```python
# File: chaosgen/schemas/chat.py
from __future__ import annotations
from typing import Any, Literal
from pydantic import BaseModel, Field

class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant"] = Field(..., description="Role of the message sender")
    content: str = Field(..., description="Raw text or markdown content")
    timestamp: str | None = Field(default=None, description="ISO-8601 timestamp")

class ActionCardPayload(BaseModel):
    card_id: str = Field(..., description="Unique card identifier")
    title: str = Field(..., description="Scenario title")
    fault_type: str = Field(..., description="UCAL fault type, e.g. latency, pod_kill")
    target: str = Field(..., description="Target service or resource name")
    duration: str = Field(default="30s", description="Target execution duration")
    parameters: dict[str, Any] = Field(default_factory=dict, description="Fault-specific parameters")
    rationale: str = Field(..., description="Explanation of why this test is recommended")
    confidence: float = Field(default=0.85, ge=0.0, le=1.0)
    raw_ucal_yaml: str = Field(..., description="Standard UCAL YAML payload")

class ChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(..., min_length=1)
    target_context: str | None = Field(default=None, description="Active infrastructure target, e.g. k8s://prod/payment")
    stream: bool = Field(default=True, description="Enable SSE token streaming")
    provider: str | None = Field(default=None, description="LLM provider override: ollama, openai, anthropic, groq")

class ChatResponse(BaseModel):
    message: ChatMessage
    action_cards: list[ActionCardPayload] = Field(default_factory=list)
```

```python
# File: chaosgen/api/routes/chat.py
import asyncio
import json
import logging
import uuid
from typing import AsyncGenerator
from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.responses import StreamingResponse

from chaosgen.advisor.llm_advisor import LLMAdvisor, build_provider
from chaosgen.config.settings import ChaosGenSettings
from chaosgen.schemas.chat import ActionCardPayload, ChatMessage, ChatRequest, ChatResponse

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/chat", tags=["chat"])

CHAT_SYSTEM_PROMPT = """\
You are an expert Chaos Engineering & SRE AI Assistant powering the AIO-Chaos-Tool platform.
Your responsibility is to help operators:
1. Explain distributed system telemetry anomalies, latency spikes, and error budgets.
2. Recommend realistic fault injection experiments to test systemic resilience.
3. Formulate syntactically valid UCAL (Universal Chaos Abstraction Layer) scenarios.

SAFETY INVARIANT:
You do NOT execute commands. You only generate recommendations and explanations.
When recommending a fault injection scenario, you MUST enclose the scenario metadata inside a fenced code block with type `ucal-action-card`:
```ucal-action-card
{
  "title": "Service Latency Degradation",
  "fault_type": "network_delay",
  "target": "checkout-service",
  "duration": "45s",
  "parameters": {"latency_ms": 300, "jitter_ms": 50},
  "rationale": "Verify if payment service downstream circuit breaker trips as expected.",
  "confidence": 0.90
}
```
"""

@router.post("", response_model=ChatResponse)
async def chat_completion(req: ChatRequest, request: Request) -> ChatResponse:
    """Non-streaming conversational completion."""
    settings = getattr(request.app.state, "settings", ChaosGenSettings())
    provider_name = req.provider or settings.llm_advisor.provider
    try:
        provider = build_provider(provider_name, settings)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"LLM Provider initialization failed: {exc}")

    # Build conversation context
    messages_payload = [{"role": "system", "content": CHAT_SYSTEM_PROMPT}]
    for m in req.messages:
        messages_payload.append({"role": m.role, "content": m.content})

    try:
        reply_text = await provider.complete_chat(messages_payload)
    except Exception as exc:
        logger.error(f"Chat completion failed: {exc}")
        raise HTTPException(status_code=502, detail=f"LLM Provider error: {exc}")

    # Parse any embedded action cards
    action_cards = _extract_action_cards(reply_text)
    return ChatResponse(
        message=ChatMessage(role="assistant", content=reply_text),
        action_cards=action_cards,
    )

@router.post("/stream")
async def chat_stream(req: ChatRequest, request: Request) -> StreamingResponse:
    """Real-time SSE token streaming endpoint."""
    settings = getattr(request.app.state, "settings", ChaosGenSettings())
    provider_name = req.provider or settings.llm_advisor.provider
    try:
        provider = build_provider(provider_name, settings)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"LLM Provider initialization failed: {exc}")

    messages_payload = [{"role": "system", "content": CHAT_SYSTEM_PROMPT}]
    for m in req.messages:
        messages_payload.append({"role": m.role, "content": m.content})

    async def token_generator() -> AsyncGenerator[str, None]:
        full_content = []
        try:
            async for token in provider.stream_chat(messages_payload):
                full_content.append(token)
                chunk = json.dumps({"token": token})
                yield f"event: token\ndata: {chunk}\n\n"

            # Upon stream completion, extract any Action Cards
            complete_text = "".join(full_content)
            cards = _extract_action_cards(complete_text)
            for card in cards:
                card_chunk = json.dumps(card.model_dump())
                yield f"event: action_card\ndata: {card_chunk}\n\n"

            yield "event: done\ndata: {}\n\n"
        except Exception as exc:
            logger.error(f"Chat stream encountered error: {exc}")
            err_chunk = json.dumps({"error": str(exc)})
            yield f"event: error\ndata: {err_chunk}\n\n"

    return StreamingResponse(token_generator(), media_type="text/event-stream")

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
        snippet = text[pos + len(marker):end_pos].strip()
        start = end_pos + 3
        try:
            data = json.loads(snippet)
            import yaml
            yaml_content = yaml.dump(data, sort_keys=False)
            cards.append(ActionCardPayload(
                card_id=str(uuid.uuid4())[:8],
                title=data.get("title", "Chaos Experiment"),
                fault_type=data.get("fault_type", "unknown"),
                target=data.get("target", "unknown"),
                duration=data.get("duration", "30s"),
                parameters=data.get("parameters", {}),
                rationale=data.get("rationale", ""),
                confidence=float(data.get("confidence", 0.85)),
                raw_ucal_yaml=yaml_content,
            ))
        except Exception as parse_err:
            logger.warning(f"Failed to parse action card block: {parse_err}")
    return cards
```

---

### B. Frontend Action Card & Copilot Drawer (`AIChatDrawer.tsx` & `ActionCard.tsx`)

```typescript
// File: web/src/components/ActionCard.tsx
import React from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { queueScenario } from '../lib/api';

export interface ActionCardData {
  card_id: string;
  title: string;
  fault_type: string;
  target: string;
  duration: string;
  parameters: Record<string, any>;
  rationale: string;
  confidence: number;
  raw_ucal_yaml: string;
}

export const ActionCard: React.FC<{ card: ActionCardData; onOpenDirect: (card: ActionCardData) => void }> = ({
  card,
  onOpenDirect,
}) => {
  const queryClient = useQueryClient();

  const queueMutation = useMutation({
    mutationFn: () => queueScenario(card.title, { target: card.target, ...card.parameters }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['pendingScenarios'] });
    },
  });

  return (
    <div className="my-3 p-4 bg-slate-900/90 border border-emerald-600/50 rounded-lg shadow-lg">
      <div className="flex items-center justify-between border-b border-slate-700/60 pb-2 mb-2">
        <span className="text-xs font-bold uppercase tracking-wider text-emerald-400 flex items-center gap-1.5">
          <span className="w-2 h-2 rounded-full bg-emerald-500" />
          Actionable Chaos Spec
        </span>
        <span className="text-xs font-mono text-slate-400">Confidence: {(card.confidence * 100).toFixed(0)}%</span>
      </div>

      <h4 className="text-sm font-semibold text-slate-100">{card.title}</h4>
      <p className="text-xs text-slate-300 mt-1 italic">{card.rationale}</p>

      <div className="mt-2 grid grid-cols-2 gap-2 text-xs font-mono bg-slate-950/70 p-2 rounded border border-slate-800">
        <div><span className="text-slate-500">Fault:</span> <span className="text-amber-300">{card.fault_type}</span></div>
        <div><span className="text-slate-500">Target:</span> <span className="text-sky-300">{card.target}</span></div>
        <div><span className="text-slate-500">Duration:</span> <span className="text-slate-200">{card.duration}</span></div>
      </div>

      <pre className="mt-2 p-2 bg-slate-950 text-slate-300 rounded text-xs font-mono overflow-x-auto border border-slate-800">
        {card.raw_ucal_yaml}
      </pre>

      <div className="mt-3 flex items-center gap-2">
        <button
          onClick={() => queueMutation.mutate()}
          disabled={queueMutation.isPending}
          className="px-3 py-1.5 bg-emerald-700 hover:bg-emerald-600 disabled:bg-emerald-900 text-white rounded text-xs font-medium transition-colors"
        >
          {queueMutation.isPending ? 'Queuing...' : 'Queue to HITL Review'}
        </button>
        <button
          onClick={() => onOpenDirect(card)}
          className="px-3 py-1.5 bg-slate-700 hover:bg-slate-600 text-slate-200 rounded text-xs font-medium transition-colors"
        >
          Open in Direct Hatch
        </button>
      </div>

      {queueMutation.isSuccess && (
        <p className="mt-1.5 text-xs text-emerald-400">Successfully dispatched to HITL approval queue.</p>
      )}
      {queueMutation.isError && (
        <p className="mt-1.5 text-xs text-red-400">Failed to queue: {(queueMutation.error as Error).message}</p>
      )}
    </div>
  );
};
```

---

### C. Security Hardening & Target-Scoped Emergency HALT
1. **Gateway Secret Header Injection (`web/src/lib/api.ts`):**
   ```typescript
   export function getHeaders(mutating: boolean = false): Record<string, string> {
     const headers: Record<string, string> = {
       'Content-Type': 'application/json',
       'X-Operator-Name': sessionStorage.getItem('chaosgen_operator_name') || 'web-sre-operator',
     };
     const secret = sessionStorage.getItem('chaosgen_gateway_secret');
     if (secret) {
       headers['X-Gateway-Secret'] = secret;
     }
     return headers;
   }
   ```
2. **Backend `/v1/halt` Target Scoping & Audit Label (`chaosgen/api/routes/control.py`):**
   ```python
   # File: chaosgen/api/routes/control.py
   @router.post("/halt", summary="Emergency halt active chaos experiment")
   async def emergency_halt(request: Request, target_scope: str | None = None) -> dict[str, Any]:
       orchestrator = getattr(request.app.state, "orchestrator", None)
       if not orchestrator:
           raise HTTPException(status_code=503, detail="Orchestrator unavailable")

       operator = request.headers.get("X-Operator-Name", "api_operator")
       # Explicit audit attribution ensuring 'path_used' is 'api_halt'
       outcome = await orchestrator.execute_halt(
           actor=operator,
           path_used="api_halt",
           target_scope=target_scope,
       )
       return {"status": "HALTED", "outcome": outcome, "target_scope": target_scope or "global"}
   ```

3. **Two-Tier Accessible ConfirmDialog (`web/src/components/ConfirmDialog.tsx`):**
   - Mode `primary`: Requires typing confirmation code or clicking "Arm Injection — This is Not a Drill".
   - Mode `danger`: Displays red pulse indicator, target scope selector (`All Infrastructures` vs. `Active Target Only`), and immediate execution button.

---

## 3. Resilience Verification & Blast Radius Rollback Plan
- **Verification Directive:**
  - Test `POST /v1/chat/stream` token streaming via `curl -N -X POST http://127.0.0.1:8765/v1/chat/stream -H "Content-Type: application/json" -d '{"messages":[{"role":"user","content":"Tạo kịch bản network delay"}]}'`.
  - Confirm Action Card is parsed and rendered in UI with working `[Queue to HITL]` button.
  - Verify that chatting alone NEVER injects faults directly into Kubernetes or Docker.
- **Rollback Target (< 60s):**
  - Delete `chaosgen/api/routes/chat.py` and `chaosgen/schemas/chat.py`.
  - Git revert `chaosgen/api/app.py` and `chaosgen/api/routes/control.py`.
