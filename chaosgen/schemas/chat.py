"""Chat / Action Card schemas for Stage 2b AI Copilot (suggestion-only)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant"] = Field(
        ..., description="Role of the message sender"
    )
    content: str = Field(..., description="Raw text or markdown content")
    timestamp: str | None = Field(default=None, description="ISO-8601 timestamp")


class ActionCardPayload(BaseModel):
    card_id: str = Field(..., description="Unique card identifier")
    title: str = Field(..., description="Scenario title")
    fault_type: str = Field(..., description="UCAL fault type, e.g. network_latency")
    target: str = Field(..., description="Target service or resource name")
    duration: str = Field(default="30s", description="Target execution duration")
    parameters: dict[str, Any] = Field(default_factory=dict)
    rationale: str = Field(..., description="Why this test is recommended")
    confidence: float = Field(default=0.85, ge=0.0, le=1.0)
    raw_ucal_yaml: str = Field(..., description="YAML projection of the action card")
    namespace: str | None = Field(default="default", description="Optional k8s namespace")


class ChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(..., min_length=1)
    target_context: str | None = Field(
        default=None,
        description="Active infrastructure target label, e.g. k8s://prod/payment",
    )
    stream: bool = Field(default=False, description="Client prefers streaming")
    provider: str | None = Field(
        default=None,
        description="LLM provider override: ollama, openai, anthropic, groq",
    )


class ChatResponse(BaseModel):
    message: ChatMessage
    action_cards: list[ActionCardPayload] = Field(default_factory=list)
    stubbed: bool = Field(
        default=False,
        description="True when CHAOSGEN_CHAT_STUB forced a deterministic reply",
    )
