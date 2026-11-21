"""Allowlisted LLM secrets surface — GET presence / PUT persist (MS-LLM-Secrets)."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from chaosgen.api.deps import GatewaySecretDep, MutatingLockDep, OperatorDep, OrchestratorDep
from chaosgen.config.secrets import INSPECTION_API_KEY, read_secrets_file, save_secret

router = APIRouter(prefix="/v1", tags=["secrets"])

# --- START MODIFICATION ---
# MS-LLM-Secrets: web allowlist only (Prometheus/Loki tokens stay out of this route)
SECRETS_API_ALLOWLIST: tuple[str, ...] = (
    INSPECTION_API_KEY,
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "ANTHROPIC_API_KEY",
    "GROQ_API_KEY",
    "OLLAMA_URL",
)
_URL_KEYS = frozenset({"OLLAMA_URL", "OPENAI_BASE_URL"})
# --- END MODIFICATION ---


class SecretEntry(BaseModel):
    key: str
    is_set: bool
    value: Optional[str] = None


class SecretsGetResponse(BaseModel):
    secrets: list[SecretEntry]


class SecretsPutResponse(BaseModel):
    saved: bool
    updated_keys: list[str]
    secrets: list[SecretEntry]


def _file_values() -> dict[str, str]:
    """Parse .env only — no code defaults (OLLAMA_URL localhost must not imply is_set)."""
    return read_secrets_file()


def _entry_for(key: str, file_vals: dict[str, str]) -> SecretEntry:
    raw = (file_vals.get(key) or "").strip()
    is_set = bool(raw)
    if key in _URL_KEYS and is_set:
        return SecretEntry(key=key, is_set=True, value=raw)
    return SecretEntry(key=key, is_set=is_set)


def _list_entries() -> list[SecretEntry]:
    file_vals = _file_values()
    return [_entry_for(key, file_vals) for key in SECRETS_API_ALLOWLIST]


@router.get(
    "/secrets",
    response_model=SecretsGetResponse,
    summary="List allowlisted LLM secrets (is_set; URL values only)",
)
def get_secrets(
    operator: OperatorDep = None,
    _: GatewaySecretDep = None,
) -> SecretsGetResponse:
    _ = operator
    return SecretsGetResponse(secrets=_list_entries())


@router.put(
    "/secrets",
    response_model=SecretsPutResponse,
    summary="Update allowlisted LLM secrets (mutating)",
    description=(
        "Body is a flat map of allowlisted key → string. "
        "Empty or whitespace values are skipped (leave previous). "
        "Non-empty values overwrite via save_secret. Unknown keys → 422."
    ),
)
def put_secrets(
    body: dict[str, Any],
    orch: OrchestratorDep = None,
    lock: MutatingLockDep = None,
    operator: OperatorDep = None,
    _: GatewaySecretDep = None,
) -> SecretsPutResponse:
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="Invalid secrets payload")

    # Nested {"secrets": {...}} or flat map
    if "secrets" in body and isinstance(body["secrets"], dict) and len(body) == 1:
        payload = {
            str(k): "" if v is None else str(v) for k, v in body["secrets"].items()
        }
    else:
        payload = {str(k): "" if v is None else str(v) for k, v in body.items()}

    unknown = sorted(k for k in payload if k not in SECRETS_API_ALLOWLIST)
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Unknown secret key(s): {', '.join(unknown)}. "
                f"Allowlist: {', '.join(SECRETS_API_ALLOWLIST)}"
            ),
        )

    updated: list[str] = []
    with lock:
        orch.set_audit_context(actor=operator, path_used="api_config")
        for key, value in payload.items():
            if not (value or "").strip():
                continue
            save_secret(key, value.strip())
            updated.append(key)

    return SecretsPutResponse(
        saved=True,
        updated_keys=updated,
        secrets=_list_entries(),
    )
