"""AI advisor probe routes (MS-LLM Settings UI)."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel

from chaosgen.api.deps import GatewaySecretDep, OperatorDep
from chaosgen.config.secrets import provider_credential_status, read_secrets_file
from chaosgen.config.settings import load_settings

router = APIRouter(prefix="/v1/ai", tags=["ai"])


class AiCheckResponse(BaseModel):
    ok: bool
    provider: str
    model: Optional[str] = None
    base_url: Optional[str] = None
    message: str


@router.post(
    "/check",
    response_model=AiCheckResponse,
    summary="Probe active settings.llm_provider connectivity",
)
def ai_check(
    operator: OperatorDep = None,
    _: GatewaySecretDep = None,
) -> AiCheckResponse:
    _ = operator
    settings = load_settings()
    provider = (settings.llm_provider or "").strip().lower() or "ollama"
    model = settings.llm_model
    file_vals = read_secrets_file()
    base_url = None
    if provider == "openai":
        raw = (file_vals.get("OPENAI_BASE_URL") or "").strip()
        base_url = raw or None

    ready, cred_msg = provider_credential_status(provider)
    if not ready:
        return AiCheckResponse(
            ok=False,
            provider=provider,
            model=model,
            base_url=base_url,
            message=cred_msg,
        )

    # Imported here: the GUI pipeline pulls in scikit-learn, SciPy and pandas, which cost
    # most of the API start time and are only needed when someone runs this check.
    from chaosgen.gui.analysis_pipeline import test_llm_provider

    ok, probe_msg = test_llm_provider(provider, model)
    return AiCheckResponse(
        ok=ok,
        provider=provider,
        model=model,
        base_url=base_url,
        message=probe_msg,
    )
