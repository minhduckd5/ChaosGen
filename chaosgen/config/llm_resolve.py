"""Resolve which LLM provider runs — request override, then settings, else error."""

from __future__ import annotations

from typing import Any, Literal, Optional

ProviderSource = Literal["request", "settings"]


class LLMProviderUnresolved(ValueError):
    """Neither request nor settings supplied a non-empty LLM provider."""


def resolve_llm_provider(
    request_value: Optional[str] = None,
    settings_value: Optional[str] = None,
    *,
    settings: Any | None = None,
) -> tuple[str, ProviderSource]:
    """
    Cascade: non-empty request → settings.llm_provider → raise.

    No terminal hardcode to ``ollama``. Callers map
    :class:`LLMProviderUnresolved` to HTTP 4xx or CLI ClickException.
    """
    req = (request_value or "").strip()
    if req:
        return req.lower(), "request"

    if settings_value is None and settings is not None:
        settings_value = getattr(settings, "llm_provider", None)

    sett = (settings_value or "").strip()
    if sett:
        return sett.lower(), "settings"

    raise LLMProviderUnresolved(
        "No LLM provider configured: set request provider/llm_provider "
        "or settings.llm_provider"
    )


def resolve_llm_model(
    request_value: Optional[str] = None,
    *,
    settings: Any | None = None,
    settings_value: Optional[str] = None,
) -> Optional[str]:
    """Request model wins; else settings.llm_model (may be None)."""
    req = (request_value or "").strip()
    if req:
        return req
    if settings_value is None and settings is not None:
        settings_value = getattr(settings, "llm_model", None)
    sett = (settings_value or "").strip() if settings_value else ""
    return sett or None
