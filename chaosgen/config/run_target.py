"""The system a run injects into, when it is not the active Connect profile.

A run pins ``connect-kubernetes:<profile_id>`` at enqueue. While it runs, the orchestrator works on a view of the
settings in which that profile is the active one: the same code paths (gate, readiness probes, translator, inject
module, steady state) then address the run's own cluster. Nothing is saved; the active profile on disk and in the
UI stays as the operator left it.
"""

from __future__ import annotations

from typing import Any, Optional

from chaosgen.config.infra_id import parse_infra_id, resolve_infra_id_from_settings


class RunTargetError(ValueError):
    """The pinned system cannot be run against (unknown, not Kubernetes, or not the pin after the switch)."""


def target_profile(settings: Any, infra_id: Optional[str]) -> Any:
    """Kubernetes profile a pin names, or RunTargetError."""
    driver, profile_id = parse_infra_id(infra_id)
    if driver != "kubernetes" or not profile_id:
        raise RunTargetError(f"only a Kubernetes profile can be a run target, not {infra_id!r}")
    for profile in getattr(getattr(settings, "connect", None), "kubernetes_profiles", None) or []:
        if profile.profile_id == profile_id:
            return profile
    raise RunTargetError(f"no Kubernetes Connect profile {profile_id!r}")


def settings_for_target(settings: Any, infra_id: str) -> Any:
    """Copy of ``settings`` with the pinned Kubernetes profile active. Raises RunTargetError."""
    from chaosgen.config.connect_routing import sync_inject_from_connect

    profile = target_profile(settings, infra_id)
    data = settings.model_dump()
    data["connect"]["active_kubernetes_profile_id"] = profile.profile_id
    view = type(settings).model_validate(data)
    sync_inject_from_connect(view)
    resolved = resolve_infra_id_from_settings(view)
    if resolved != infra_id:
        # e.g. the environment hint prefers another driver: refuse rather than run somewhere else.
        raise RunTargetError(f"the settings resolve this run to {resolved!r}, not its pin {infra_id!r}")
    return view
