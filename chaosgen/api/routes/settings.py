"""Settings management routes (GET masked, PUT with active execution 409 guard)."""

from __future__ import annotations

import copy
import re
from typing import Any

from fastapi import APIRouter, HTTPException

from chaosgen.api.deps import GatewaySecretDep, MutatingLockDep, OperatorDep, OrchestratorDep
from chaosgen.config.connect_routing import (
    is_unsupported_execution_environment,
    sync_inject_from_connect,
    UNSUPPORTED_EXECUTION_ENVIRONMENT,
)
from chaosgen.config.settings import ChaosGenSettings, load_settings, save_settings

router = APIRouter(prefix="/v1", tags=["settings"])

# MODIFIED: do not match plain "key" — that corrupted inject.label_key via GET→Save.
_SENSITIVE_KEY_SUBSTRINGS = ("token", "secret", "password", "credential", "api_key", "apikey")
_PLAINTEXT_CONFIG_KEYS = frozenset(
    {
        "label_key",
        "managed_by_label",
        "ephemeral_label",
        "kubeconfig",
        "context",
        "default_namespace",
    }
)
_MASK_PLACEHOLDER_RE = re.compile(r"^(\*{4,}|\w{0,2}\*{4,}\w{0,2})$")
ACTIVE_EXPERIMENT_STATES = {"steady_state_check", "injecting", "verifying", "rollback"}


def _is_sensitive_config_key(key: str) -> bool:
    kl = key.lower()
    if kl in _PLAINTEXT_CONFIG_KEYS:
        return False
    if any(s in kl for s in _SENSITIVE_KEY_SUBSTRINGS):
        return True
    # e.g. OPENAI_API_KEY-style fields that end with _key but are not label selectors
    if kl.endswith("_key") and "label" not in kl:
        return True
    return False


def _looks_like_mask_placeholder(value: str) -> bool:
    return bool(_MASK_PLACEHOLDER_RE.fullmatch(value.strip()))


def _mask_sensitive_values(data: Any) -> Any:
    """Recursively mask sensitive keys in configuration dictionaries."""
    if isinstance(data, dict):
        masked = {}
        for k, v in data.items():
            if _is_sensitive_config_key(k) and isinstance(v, str) and len(v) > 0:
                masked[k] = "******" if len(v) <= 8 else f"{v[:2]}******{v[-2:]}"
            else:
                masked[k] = _mask_sensitive_values(v)
        return masked
    if isinstance(data, list):
        return [_mask_sensitive_values(item) for item in data]
    return data


def _restore_masked_placeholders(incoming: Any, current: Any) -> Any:
    """Keep real secrets/paths when the client echoes GET-masked ****** placeholders."""
    if isinstance(incoming, dict) and isinstance(current, dict):
        out: dict[str, Any] = {}
        for k, v in incoming.items():
            cur_v = current.get(k)
            if isinstance(v, str) and isinstance(cur_v, str) and _looks_like_mask_placeholder(v):
                out[k] = cur_v
            elif isinstance(v, dict) and isinstance(cur_v, dict):
                out[k] = _restore_masked_placeholders(v, cur_v)
            elif isinstance(v, list) and isinstance(cur_v, list):
                out[k] = [
                    _restore_masked_placeholders(iv, cv) if isinstance(iv, (dict, list)) else iv
                    for iv, cv in zip(v, cur_v)
                ] + v[len(cur_v) :]
            else:
                out[k] = v
        return out
    if isinstance(incoming, list) and isinstance(current, list):
        return [
            _restore_masked_placeholders(iv, cv) if isinstance(iv, (dict, list)) else iv
            for iv, cv in zip(incoming, current)
        ] + incoming[len(current) :]
    return incoming


@router.get(
    "/settings",
    summary="Get current configuration (masked)",
    description="Returns active settings with sensitive credentials and tokens masked.",
)
def get_settings() -> dict[str, Any]:
    settings = load_settings()
    data = settings.model_dump(mode="json")
    masked_data = _mask_sensitive_values(data)
    return {
        "settings": masked_data,
    }


@router.put(
    "/settings",
    summary="Update configuration (mutating)",
    description=(
        "Persists updated settings to disk and reloads orchestrator config. "
        "Returns 409 Conflict if an experiment is actively executing."
    ),
)
def update_settings(
    new_settings: dict[str, Any],
    orch: OrchestratorDep = None,
    lock: MutatingLockDep = None,
    operator: OperatorDep = None,
    _: GatewaySecretDep = None,
) -> dict[str, Any]:
    # 409 Guard: Cannot update settings while experiment is active
    if orch.state in ACTIVE_EXPERIMENT_STATES:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Cannot update settings while orchestrator is in active state '{orch.state}'. "
                "Wait for experiment to complete or HALT before saving configuration."
            ),
        )

    # Validate against ChaosGenSettings schema
    try:
        # Merge with existing settings so partial updates don't wipe unmentioned blocks
        current = load_settings().model_dump(mode="json")
        merged = copy.deepcopy(current)
        merged.update(new_settings)
        # --- START MODIFICATION ---
        # Prevent GET-masked placeholders (e.g. label_key → ******) from being persisted.
        merged = _restore_masked_placeholders(merged, current)
        # --- END MODIFICATION ---
        parsed = ChaosGenSettings.model_validate(merged)
        # MODIFIED: MS-B — same mirror the GUI save performs. One kubeconfig, not two.
        sync_inject_from_connect(parsed)
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Invalid settings payload: {exc}",
        )

    # --- START MODIFICATION ---
    # MS-G4: reject effective serverless before persist/reload (honesty gate).
    if is_unsupported_execution_environment(parsed):
        raise HTTPException(
            status_code=422,
            detail=UNSUPPORTED_EXECUTION_ENVIRONMENT,
        )
    # --- END MODIFICATION ---

    with lock:
        # --- START MODIFICATION ---
        # Config mutation path: use api_config, never api_hitl (reserved for AI HITL approve gate)
        orch.set_audit_context(actor=operator, path_used="api_config")
        # --- END MODIFICATION ---
        save_settings(parsed)
        if hasattr(orch, "reload_cg_settings"):
            orch.reload_cg_settings()

        return {
            "saved": True,
            "settings": _mask_sensitive_values(parsed.model_dump(mode="json")),
        }
