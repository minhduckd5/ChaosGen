"""Settings management routes (GET masked, PUT with active execution 409 guard)."""

from __future__ import annotations

import copy
import re
from typing import Any, Literal, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from chaosgen.advisor.chaos_eligibility import is_non_injectable_service, target_role
from chaosgen.api.deps import GatewaySecretDep, MutatingLockDep, OperatorDep, OrchestratorDep
from chaosgen.schemas.batch import K8S_NAME
from chaosgen.config.connect_routing import (
    is_unsupported_execution_environment,
    sync_inject_from_connect,
    UNSUPPORTED_EXECUTION_ENVIRONMENT,
)
from chaosgen.config.infra_id import resolve_infra_id_from_settings
from chaosgen.config.run_target import RunTargetError, settings_for_target
from chaosgen.config.settings import ChaosGenSettings, load_settings, save_settings
from chaosgen.config.telemetry_endpoints import resolve_prometheus_url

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


def _pods(name: str) -> str:
    """Pods of a Deployment (name-<hash>-<id>) or a StatefulSet (name-<n>) with that name."""
    return f"{name}-([a-z0-9]+-[a-z0-9]{{5}}|[0-9]+)"


def _ready_query(namespace: str, target: str) -> str:
    """Ready replicas from kube-state-metrics; where the observer has none, the target's pods that answer a scrape.

    An unready pod drops out of the scrape, so its series vanishes instead of reading 0. The last term
    reads 0 while the observer still scrapes anything, so a target that is down counts as 0 ready and
    the check can fail; a lost observer stays no data, which is never read as a breach.
    """
    labels = f'namespace="{namespace}"'
    return (f'max(kube_deployment_status_replicas_ready{{{labels},deployment="{target}"}} or '
            f'kube_statefulset_status_replicas_ready{{{labels},statefulset="{target}"}}) or '
            f'count(up{{{labels},pod=~"{_pods(target)}"}} == 1) or 0 * count(up)')


def _others_unready_query(namespace: str, target: str, ignored: tuple[str, ...] = ()) -> str:
    """Missing replicas in the namespace, leaving out the target, which is expected to dip, and the
    namespace's traffic sources (``ignored``), whose clients crash or stall when the target is down.

    Without kube-state-metrics it counts the other pods whose scrape fails. The last term
    reads 0 while the observer still scrapes anything, so a namespace whose pods all dropped
    out of the scrape is not a breach, but a lost observer stays no data, which the abort
    guard treats as one.
    """
    names = list(dict.fromkeys([target, *sorted(ignored)]))
    labels = "{" + ",".join([f'namespace="{namespace}"', *(f'deployment!="{name}"' for name in names)]) + "}"
    pods = "|".join(_pods(name) for name in names)
    by = "max by(namespace,deployment)"
    return (f"sum(clamp_min({by}(kube_deployment_spec_replicas{labels}) - on(namespace,deployment) "
            f"{by}(kube_deployment_status_replicas_ready{labels}),0)) or "
            f'count(up{{namespace="{namespace}",pod!~"{pods}"}} == 0) or '
            '0 * count(up)')


def _traffic_sources(roles: dict[str, str], profile: str, namespace: str) -> tuple[str, ...]:
    prefix = f"{profile}|{namespace}/".lower()
    return tuple(sorted(key.lower()[len(prefix):] for key, role in roles.items()
                        if role == "traffic_source" and key.lower().startswith(prefix)))


class TargetSetup(BaseModel):
    model_config = {"extra": "forbid"}
    profile: str
    namespace: str = Field(pattern=K8S_NAME)
    name: str = Field(pattern=K8S_NAME)
    role: Optional[Literal["application", "experiment_subject", "traffic_source", "observability", "infrastructure"]] = None
    min_ready: int = Field(1, ge=1, le=50)
    within_seconds: int = Field(60, ge=5, le=120)


@router.post("/settings/target-setup", summary="Classify one target and set its success check (mutating)")
def set_up_target(
    body: TargetSetup,
    orch: OrchestratorDep = None,
    lock: MutatingLockDep = None,
    operator: OperatorDep = None,
    _: GatewaySecretDep = None,
) -> dict[str, Any]:
    with lock:
        if orch.state in ACTIVE_EXPERIMENT_STATES:
            raise HTTPException(409, f"Cannot change a target while the orchestrator is '{orch.state}'.")
        settings = load_settings()
        try:
            view = (settings if body.profile == resolve_infra_id_from_settings(settings)
                    else settings_for_target(settings, body.profile))
        except RunTargetError as exc:
            raise HTTPException(422, str(exc)) from exc
        safety = settings.safety
        if (body.namespace in safety.blocked_namespaces or body.name in safety.blocked_services
                or is_non_injectable_service(body.name)):
            raise HTTPException(422, "This target is protected and cannot be set up.")

        existing = target_role(body.name, body.namespace, safety.target_roles, body.profile)
        role = existing or body.role
        if role is None:
            raise HTTPException(422, "Choose a role for this target.")
        if existing and body.role and body.role != existing:
            raise HTTPException(422, f"The role is already {existing}. Change it in Settings.")

        key = f"{body.namespace}/{body.name}"
        safety.target_roles[f"{body.profile}|{key}"] = role
        has_check = role in ("application", "experiment_subject")
        if has_check:
            prometheus = resolve_prometheus_url(view)
            settings.evaluation.target_criteria[key] = {
                "claim": f"{body.name} has at least {body.min_ready} ready replica(s) within {body.within_seconds}s",
                "expectations": [{
                    "id": f"{body.name}_ready",
                    "type": "prometheus_threshold",
                    "url": prometheus,
                    "query": _ready_query(body.namespace, body.name),
                    "op": ">=",
                    "threshold": body.min_ready,
                    "window_seconds": body.within_seconds,
                    "sample_interval_seconds": 5,
                    "lookback_delta": "5m",  # the floor in _ready_query needs it: a dropped target ends by staleness
                }],
                "abort_if": {
                    "url": prometheus,
                    "query": _others_unready_query(body.namespace, body.name,
                                                   _traffic_sources(safety.target_roles, body.profile, body.namespace)),
                    "op": ">",
                    "threshold": 0,
                    "for_seconds": 15,
                },
            }
        if role == "traffic_source":
            # The checked targets of this namespace stop counting this client as collateral.
            ignored = _traffic_sources(safety.target_roles, body.profile, body.namespace)
            for other, criteria in settings.evaluation.target_criteria.items():
                ns, _, name = other.partition("/")
                if (ns == body.namespace and isinstance(criteria.get("abort_if"), dict)
                        and target_role(name, ns, safety.target_roles, body.profile) in ("application", "experiment_subject")):
                    criteria["abort_if"]["query"] = _others_unready_query(ns, name, ignored)
        orch.set_audit_context(actor=operator, path_used="api_config")
        save_settings(settings)
        orch.reload_cg_settings()
    return {"saved": True, "role": role, "has_check": has_check, "has_abort": has_check}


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
