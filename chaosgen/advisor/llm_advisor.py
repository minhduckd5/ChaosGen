"""
Multi-Provider LLM Advisor — generates FaultHypothesis objects from ScenarioContext.

Providers:
  OllamaProvider   — local inference, default, air-gapped safe (no API key required)
  OpenAIProvider   — GPT-4o via openai SDK
  AnthropicProvider — Claude via anthropic SDK
  GroqProvider     — Fast inference via groq SDK

All providers share the same FaultHypothesis Pydantic output schema enforced
via instructor. Keys are loaded exclusively from chaosgen.config.secrets —
never hardcoded or logged.

Architecture-specific system prompts are injected based on ArchitectureType
from the ScenarioContext so the LLM targets the most relevant fault classes.
"""

from __future__ import annotations

import json
import logging
import socket
from abc import ABC, abstractmethod
from typing import Any
from urllib.parse import urlparse

from chaosgen.advisor.context_builder import ScenarioContext
from chaosgen.config.secrets import get_key, load_secrets
from chaosgen.schemas.discovery import ArchitectureType
from chaosgen.schemas.faults import FaultType
from chaosgen.schemas.scenarios import AnomalySummary, FaultHypothesis, UnknownScenarioDescription

logger = logging.getLogger(__name__)


def _tcp_probe_base_url(base_url: str | None) -> tuple[bool, str]:
    """Low-level socket check before OpenAI SDK calls (clearer than 'Connection error')."""
    if not base_url:
        return True, "official OpenAI API (no local base URL)"
    parsed = urlparse(base_url.strip())
    host = parsed.hostname
    if not host:
        return False, f"invalid base URL: {base_url!r}"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        with socket.create_connection((host, port), timeout=8):
            pass
        return True, f"TCP reachable {host}:{port}"
    except OSError as exc:
        hint = ""
        if host not in ("127.0.0.1", "localhost", "::1"):
            hint = (
                f" — if 9router runs on this PC, try http://127.0.0.1:{port}/v1 "
                f"instead of {host}; ensure Tailscale/VPN is connected if using a tailnet IP"
            )
        return False, f"TCP failed {host}:{port}: {exc}{hint}"

MAX_RETRIES = 2

# ---------------------------------------------------------------------------
# Architecture-specific system prompt suffixes
# ---------------------------------------------------------------------------

_ARCH_PROMPT_SUFFIXES: dict[ArchitectureType, str] = {
    ArchitectureType.MICROSERVICES: (
        "This is a MICROSERVICES architecture. Prioritize: cascading failure scenarios, "
        "upstream dependency timeouts, circuit breaker validation, retry storm amplification, "
        "partial network partitions between services, and DNS resolution failures."
    ),
    ArchitectureType.MONOLITH: (
        "This is a MONOLITH architecture. Prioritize: resource exhaustion (CPU, memory, disk), "
        "database connection pool saturation, file descriptor limits, GC pause amplification, "
        "and synchronous thread pool starvation."
    ),
    ArchitectureType.MODULAR_MONOLITH: (
        "This is a MODULAR MONOLITH. Prioritize: inter-module coupling failures, "
        "shared resource contention, memory leaks in module boundaries, and "
        "database query timeout cascades."
    ),
    ArchitectureType.EVENT_DRIVEN: (
        "This is an EVENT-DRIVEN architecture. Prioritize: message broker unavailability, "
        "consumer group lag amplification, dead letter queue saturation, "
        "message flood beyond consumer processing capacity, and poison pill message injection."
    ),
    ArchitectureType.CLIENT_SERVER: (
        "This is a CLIENT-SERVER architecture. Prioritize: server overload under concurrent "
        "client connections, network latency between client and server tiers, "
        "session state corruption, and connection pool exhaustion."
    ),
    ArchitectureType.SERVERLESS: (
        "This is a SERVERLESS architecture. Prioritize: cold start timeout scenarios, "
        "concurrency limit exhaustion, downstream dependency failures during warm-up, "
        "event payload size limits, and function timeout under high load."
    ),
}

_BASE_SYSTEM_PROMPT = """\
You are a Chaos Engineering advisor for distributed systems.
Analyze the provided system context and anomaly summaries, then recommend
specific fault injection scenarios that will expose the underlying weaknesses.

{arch_suffix}

You must respond with valid JSON matching this exact schema:
{{
  "fault_type": one of [{fault_types}],
  "target_hint": "service or component name to target",
  "rationale": "1-2 sentence explanation of why this fault matches the context",
  "confidence": float between 0.0 and 1.0,
  "source_cluster_id": integer matching the input cluster ID (use 0 if no cluster),
  "expected_effect": "falsifiable effect expected in the target SLI",
  "sli_reference": "logical SLI name without query or threshold",
  "rollback_intent": "logical recovery intent without commands or manifests"
}}

Do not emit selectors, UIDs, namespaces, manifests, actions, RBAC claims,
durations, executable thresholds, or fault parameters. Those belong to the compiler.

Confidence calibration:
- 0.9-1.0: Clear causal link between anomaly pattern and fault type
- 0.7-0.89: Strong correlation, likely match
- 0.5-0.69: Moderate correlation, worth investigating
- Below 0.5: Weak signal — omit this hypothesis

Valid fault types: [{fault_types}]
"""

_USER_PROMPT_TEMPLATE = """\
{context_block}

Anomaly cluster to address:
{anomaly_block}

Respond with a single JSON object. Do not include any text outside the JSON.
"""


def _build_system_prompt(arch_type: ArchitectureType) -> str:
    fault_types_str = ", ".join(f'"{ft.value}"' for ft in FaultType)
    suffix = _ARCH_PROMPT_SUFFIXES.get(arch_type, "")
    return _BASE_SYSTEM_PROMPT.format(arch_suffix=suffix, fault_types=fault_types_str)


def _build_user_prompt(
    context: ScenarioContext,
    summary: AnomalySummary,
    description_block: str = "",
) -> str:
    anomaly_block = summary.to_prompt_block()
    if description_block:
        anomaly_block = f"{anomaly_block}\n\n{description_block}"
    return _USER_PROMPT_TEMPLATE.format(
        context_block=context.to_prompt_text(),
        anomaly_block=anomaly_block,
    )


def _description_prompt_block(description: UnknownScenarioDescription) -> str:
    steps = "\n".join(f"  - {step}" for step in description.repro_steps)
    return (
        "=== PRIOR STRUCTURED INCIDENT DESCRIPTION (P2) ===\n"
        f"Title: {description.title}\n"
        f"Root cause hypothesis: {description.root_cause_hypothesis}\n"
        f"Repro steps:\n{steps}\n"
        f"Blast radius: {description.blast_radius_estimate}\n"
        f"Suggested fault type: {description.suggested_fault_type.value}\n"
        f"Describe confidence: {description.confidence:.2f}"
    )


# ---------------------------------------------------------------------------
# Provider base class
# ---------------------------------------------------------------------------


class LLMProvider(ABC):
    """Abstract base for all LLM provider adapters."""

    @abstractmethod
    def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        response_model: type,
    ) -> Any:
        """
        Send a completion request and return a validated Pydantic model instance.
        Raises on failure — caller handles retries.
        """

    def health_check(self) -> bool:
        """Override in providers that support health checking."""
        ok, _ = self.probe()
        return ok

    def probe(self) -> tuple[bool, str]:
        """Connectivity probe with a human-readable status message."""
        return True, "OK"


# ---------------------------------------------------------------------------
# Ollama Provider (default — local, no API key required)
# ---------------------------------------------------------------------------


class OllamaProvider(LLMProvider):
    def __init__(
        self,
        model: str = "llama3.2:3b",
        base_url: str | None = None,
        temperature: float = 0.2,
    ) -> None:
        secrets = load_secrets()
        self.base_url = (base_url or secrets.get("OLLAMA_URL") or "http://localhost:11434").rstrip("/")
        self.model = model
        self.temperature = temperature
        self._instructor_client = None

    def _get_client(self):
        if self._instructor_client is None:
            import instructor
            from openai import OpenAI  # type: ignore

            # --- START MODIFICATION ---
            # instructor>=1.7 removed from_ollama. Prefer OpenAI-compatible
            # Ollama /v1 so custom base_url is honored without leaking kwargs
            # into chat.completions.create (from_provider(..., host=) does).
            mode = instructor.Mode.JSON
            openai_client = OpenAI(
                base_url=f"{self.base_url.rstrip('/')}/v1",
                api_key="ollama",
            )
            if hasattr(instructor, "from_openai"):
                self._instructor_client = instructor.from_openai(
                    openai_client, mode=mode
                )
            elif hasattr(instructor, "from_provider"):
                # Fallback: default localhost Ollama via provider string.
                self._instructor_client = instructor.from_provider(
                    f"ollama/{self.model}",
                    mode=mode,
                )
            elif hasattr(instructor, "from_ollama"):
                from ollama import Client as OllamaClient  # type: ignore

                self._instructor_client = instructor.from_ollama(
                    OllamaClient(host=self.base_url),
                    mode=mode,
                )
            else:
                raise ImportError(
                    "instructor lacks from_openai/from_provider/from_ollama"
                )
            # --- END MODIFICATION ---
        return self._instructor_client

    def complete(self, system_prompt: str, user_prompt: str, response_model: type) -> Any:
        client = self._get_client()
        # --- START MODIFICATION ---
        # Cap Ollama context — default model card ctx (131k) OOMs/hangs on lab GPUs.
        return client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            response_model=response_model,
            temperature=self.temperature,
            # Instructor validation feedback (enum/schema) — describer outer
            # retries alone re-ask without the ValidationError context.
            max_retries=2,
            extra_body={"options": {"num_ctx": 8192}},
        )
        # --- END MODIFICATION ---

    def complete_raw(self, system_prompt: str, user_prompt: str) -> dict:
        """Raw HTTP fallback when instructor is unavailable."""
        import requests
        resp = requests.post(
            f"{self.base_url}/api/chat",
            json={
                "model": self.model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "format": "json",
                "stream": False,
                "options": {
                    "temperature": self.temperature,
                    "num_ctx": 8192,
                },
            },
            timeout=120,
        )
        resp.raise_for_status()
        return json.loads(resp.json()["message"]["content"])

    def probe(self) -> tuple[bool, str]:
        try:
            import requests
            resp = requests.get(f"{self.base_url}/api/tags", timeout=10)
            if resp.status_code != 200:
                return False, f"HTTP {resp.status_code} from {self.base_url}/api/tags"
            models = [m["name"] for m in resp.json().get("models", [])]
            available = any(self.model in m for m in models)
            if not available:
                return False, f"model {self.model!r} not in Ollama (available: {models[:5]})"
            return True, f"Ollama OK @ {self.base_url} (model={self.model})"
        except Exception as exc:
            return False, str(exc)


# ---------------------------------------------------------------------------
# OpenAI Provider
# ---------------------------------------------------------------------------


class OpenAIProvider(LLMProvider):
    def __init__(
        self,
        model: str = "gpt-4o",
        temperature: float = 0.2,
        base_url: str | None = None,
    ) -> None:
        api_key = get_key("OPENAI_API_KEY", provider="openai")  # raises MissingAPIKeyError if absent
        secrets = load_secrets()
        effective_base = (base_url or secrets.get("OPENAI_BASE_URL") or "").strip() or None
        import instructor
        from openai import OpenAI  # type: ignore

        client_kwargs: dict[str, Any] = {"api_key": api_key, "timeout": 60.0}
        if effective_base:
            client_kwargs["base_url"] = effective_base.rstrip("/")
        self._openai = OpenAI(**client_kwargs)
        # --- START MODIFICATION ---
        # JSON mode avoids "Instructor does not support multiple tool calls" from
        # reasoning/OpenAI-compatible routers that emit parallel tool_calls.
        self._client = instructor.from_openai(self._openai, mode=instructor.Mode.JSON)
        # --- END MODIFICATION ---
        self.model = model
        self.temperature = temperature
        self.base_url = effective_base

    def probe(self) -> tuple[bool, str]:
        """
        OpenAI-compatible routers (e.g. 9router) often lack a working /models list.
        Fall back to a minimal chat completion using the configured model/combo name.
        """
        base_label = self.base_url or "https://api.openai.com/v1"
        errors: list[str] = []

        tcp_ok, tcp_msg = _tcp_probe_base_url(self.base_url)
        if not tcp_ok:
            logger.warning("OpenAI TCP probe failed: %s", tcp_msg)
            return False, tcp_msg

        try:
            self._openai.models.list()
            return True, f"models.list OK @ {base_label}"
        except Exception as exc:
            errors.append(f"models.list: {exc}")
            logger.warning("OpenAI models.list failed: %s", exc)

        try:
            resp = self._openai.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": "Reply with the single word OK."}],
                max_tokens=16,
                temperature=0,
            )
            reply = (resp.choices[0].message.content or "").strip()[:60]
            return True, f"chat OK (model={self.model!r} @ {base_label}, reply={reply!r})"
        except Exception as exc:
            errors.append(f"chat({self.model!r}): {exc}")
            logger.warning("OpenAI chat probe failed: %s", exc)

        detail = "; ".join(errors)
        lowered = detail.lower()
        if "connection" in lowered or "connect" in lowered:
            detail += (
                " — cannot reach host from this PC (check Tailscale/VPN, firewall, "
                "or that 9router is listening on the configured IP:port)"
            )
        elif "401" in lowered or "unauthorized" in lowered:
            detail += " — invalid API key for this router"
        elif "404" in lowered and "model" in lowered:
            detail += f" — model/combo {self.model!r} not found on router"
        return False, detail

    def complete(self, system_prompt: str, user_prompt: str, response_model: type) -> Any:
        # --- START MODIFICATION ---
        # Reasoning/OpenAI-compatible routers often emit <think> then truncate before JSON.
        return self._client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": system_prompt},
                {
                    "role": "user",
                    "content": (
                        f"{user_prompt}\n\n"
                        "Respond with a single JSON object only. "
                        "Do not include <think> tags, markdown fences, or prose."
                    ),
                },
            ],
            response_model=response_model,
            temperature=self.temperature,
            max_tokens=4096,
        )
        # --- END MODIFICATION ---


# ---------------------------------------------------------------------------
# Anthropic Provider
# ---------------------------------------------------------------------------


class AnthropicProvider(LLMProvider):
    def __init__(self, model: str = "claude-haiku-4-5", temperature: float = 0.2) -> None:
        api_key = get_key("ANTHROPIC_API_KEY", provider="anthropic")
        import instructor
        import anthropic  # type: ignore
        self._client = instructor.from_anthropic(anthropic.Anthropic(api_key=api_key))
        self.model = model
        self.temperature = temperature

    def complete(self, system_prompt: str, user_prompt: str, response_model: type) -> Any:
        return self._client.messages.create(
            model=self.model,
            max_tokens=1024,
            system=system_prompt,
            messages=[{"role": "user", "content": user_prompt}],
            response_model=response_model,
        )


# ---------------------------------------------------------------------------
# Groq Provider
# ---------------------------------------------------------------------------


class GroqProvider(LLMProvider):
    def __init__(self, model: str = "llama3-8b-8192", temperature: float = 0.2) -> None:
        api_key = get_key("GROQ_API_KEY", provider="groq")
        import instructor
        from groq import Groq  # type: ignore
        self._client = instructor.from_groq(Groq(api_key=api_key))
        self.model = model
        self.temperature = temperature

    def complete(self, system_prompt: str, user_prompt: str, response_model: type) -> Any:
        return self._client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            response_model=response_model,
            temperature=self.temperature,
        )


# ---------------------------------------------------------------------------
# Provider factory
# ---------------------------------------------------------------------------

_PROVIDER_NAMES = ("ollama", "openai", "anthropic", "groq")


# --- START MODIFICATION ---
# MS-LLM-SOT: MissingAPIKeyError propagates — no silent Ollama fallback.
# --- END MODIFICATION ---
def build_provider(
    provider: str = "ollama",
    model: str | None = None,
    **kwargs: Any,
) -> LLMProvider:
    """
    Instantiate the requested provider.

    Raises :class:`~chaosgen.config.secrets.MissingAPIKeyError` when a cloud
    provider key is absent. Callers must surface a clear error (HTTP 4xx /
    ClickException) — never substitute another provider under a false name.
    """
    provider = provider.lower()
    if provider == "ollama":
        return OllamaProvider(model=model or "llama3.2:3b", **kwargs)
    if provider == "openai":
        return OpenAIProvider(model=model or "gpt-4o", **kwargs)
    if provider == "anthropic":
        return AnthropicProvider(model=model or "claude-haiku-4-5", **kwargs)
    if provider == "groq":
        return GroqProvider(model=model or "llama3-8b-8192", **kwargs)
    raise ValueError(f"Unknown provider '{provider}'. Choose from: {_PROVIDER_NAMES}")


# ---------------------------------------------------------------------------
# LLMAdvisor — orchestrates provider + prompt building
# ---------------------------------------------------------------------------


class LLMAdvisor:
    """
    Context-aware LLM advisor that maps AnomalySummary objects to
    FaultHypothesis objects using the configured provider.
    """

    def __init__(
        self,
        provider: LLMProvider | None = None,
        provider_name: str = "ollama",
        model: str | None = None,
    ) -> None:
        self._provider = provider or build_provider(provider_name, model=model)
        self.grounding_audits: list[dict] = []

    def review_evidence(self, summary: AnomalySummary) -> dict:
        """One bounded call, checked before use; an honest abstention is success."""
        from chaosgen.advisor.grounding import EvidenceAdvice, SYSTEM_PROMPT, check_advice

        if not summary.evidence:
            raise ValueError("Measured evidence is required")
        advice = self._provider.complete(
            system_prompt=SYSTEM_PROMPT, user_prompt=summary.to_prompt_block(),
            response_model=EvidenceAdvice)
        advice = EvidenceAdvice.model_validate(advice)
        audit = check_advice(summary, advice)
        audit["provider_output"] = advice.model_dump(mode="json")
        self.grounding_audits.append(audit)
        return audit

    def interpret_anomalies(
        self,
        summaries: list[AnomalySummary],
        context: ScenarioContext | None = None,
        descriptions_by_cluster: dict[int, UnknownScenarioDescription] | None = None,
    ) -> list[FaultHypothesis]:
        """
        Process a batch of AnomalySummary objects and return FaultHypothesis objects.
        If ScenarioContext is provided, architecture-specific prompts are used.
        Optional P2 descriptions enrich the user prompt per cluster.
        """
        arch = context.architecture_type if context else ArchitectureType.UNKNOWN
        system_prompt = _build_system_prompt(arch)
        desc_map = descriptions_by_cluster or {}

        hypotheses: list[FaultHypothesis] = []
        for summary in summaries:
            if summary.evidence:
                audit = self.review_evidence(summary)
                if audit["passed"] and not audit["insufficient_data"] and audit["proposed_fault"]:
                    hypotheses.append(FaultHypothesis(
                        fault_type=audit["proposed_fault"], target_hint=summary.service_name,
                        rationale="Prospective experiment only. Measured observations: " +
                                  json.dumps(audit["observations"], allow_nan=False) +
                                  ". Cause and incident impact are not established.",
                        confidence=0.5, source_cluster_id=summary.source_cluster_id,
                        expected_effect="Unknown; measure during a separately authorized experiment."))
                continue
            desc_block = ""
            if summary.source_cluster_id in desc_map:
                desc_block = _description_prompt_block(desc_map[summary.source_cluster_id])
            if context:
                user_prompt = _build_user_prompt(context, summary, desc_block)
            else:
                base = summary.to_prompt_block()
                if desc_block:
                    base = f"{base}\n\n{desc_block}"
                user_prompt = USER_PROMPT_TEMPLATE_LEGACY.format(anomaly_block=base)
            h = self._interpret_single(system_prompt, user_prompt, summary.source_cluster_id)
            if h is not None:
                hypotheses.append(h)

        logger.info(
            "LLM produced %d hypotheses from %d summaries (%d skipped)",
            len(hypotheses), len(summaries), len(summaries) - len(hypotheses),
        )
        return hypotheses

    def _interpret_single(
        self,
        system_prompt: str,
        user_prompt: str,
        cluster_id: int,
    ) -> FaultHypothesis | None:
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                result = self._provider.complete(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    response_model=FaultHypothesis,
                )
                result.source_cluster_id = cluster_id
                return result
            except Exception as exc:
                logger.warning(
                    "LLM attempt %d/%d failed for cluster %d: %s",
                    attempt, MAX_RETRIES, cluster_id, exc,
                )
        logger.error("SKIPPED cluster %d after %d failed attempts", cluster_id, MAX_RETRIES)
        return None

    def health_check(self) -> bool:
        return self._provider.health_check()


# Keep backward-compat template for callers that don't pass ScenarioContext
USER_PROMPT_TEMPLATE_LEGACY = """\
Analyze the following anomaly cluster and recommend a chaos fault injection:

{anomaly_block}

Respond with a single JSON object. Do not include any text outside the JSON.
"""
