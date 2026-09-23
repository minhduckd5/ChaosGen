"""
MS-D2/D3a: Resolve connected-environment infra_id from settings.

MS-D3a ids: ``connect-<driver>:<profile_id>`` for named profiles.
Bare ``connect-<driver>`` is legacy MS-D2 only — matched via alias to
``is_legacy_singleton`` profile at filter time (no JSONL rewrite).

Display tagging only — does not imply multi-run FSM (G2=A unchanged).
"""

from __future__ import annotations

from typing import Any


DRIVERS = ("kubernetes", "docker", "broker", "toxiproxy")


def _non_empty(value: Any) -> bool:
    return bool(value and str(value).strip())


def bare_infra_id(driver: str) -> str:
    return f"connect-{driver}"


def profile_infra_id(driver: str, profile_id: str) -> str:
    return f"connect-{driver}:{profile_id}"


def parse_infra_id(infra_id: str | None) -> tuple[str | None, str | None]:
    """Return (driver, profile_id|None). Bare ids have profile_id None."""
    if not _non_empty(infra_id):
        return None, None
    raw = str(infra_id).strip()
    if not raw.startswith("connect-"):
        return None, None
    rest = raw[len("connect-") :]
    if ":" in rest:
        driver, pid = rest.split(":", 1)
        return driver or None, pid or None
    return rest or None, None


def matches_infra_filter(
    item_infra_id: str | None,
    *,
    selected_id: str,
    is_legacy_singleton: bool = False,
    bare_id: str | None = None,
) -> bool:
    """
    Dashboard/filter match (MS-D3a boundary #4).

    All → True. Exact slug match → True. Legacy profile also matches bare MS-D2 id.
    """
    if selected_id == "all":
        return True
    item = (item_infra_id or "").strip()
    if item == selected_id:
        return True
    if is_legacy_singleton and bare_id and item == bare_id:
        return True
    return False


def _active_profile(connect: Any, driver: str) -> Any | None:
    profiles = getattr(connect, f"{driver}_profiles", None) or []
    active_id = getattr(connect, f"active_{driver}_profile_id", None)
    if not profiles:
        return None
    if active_id:
        for p in profiles:
            if getattr(p, "profile_id", None) == active_id:
                return p
    for p in profiles:
        if getattr(p, "is_legacy_singleton", False):
            return p
    return profiles[0]


def _profile_configured(driver: str, profile: Any) -> bool:
    if driver == "kubernetes":
        return _non_empty(getattr(profile, "kubeconfig", None)) or _non_empty(
            getattr(profile, "context", None)
        )
    if driver == "docker":
        return _non_empty(getattr(profile, "host", None)) or _non_empty(
            getattr(profile, "compose_file", None)
        )
    if driver == "broker":
        return _non_empty(getattr(profile, "bootstrap", None)) or _non_empty(
            getattr(profile, "admin_api_url", None)
        )
    if driver == "toxiproxy":
        return _non_empty(getattr(profile, "api_url", None))
    if driver == "host":
        return _non_empty(getattr(profile, "hostname", None)) or _non_empty(
            getattr(profile, "host", None)
        )
    return False


def resolve_infra_id_from_settings(settings: Any | None) -> str | None:
    """
    Tag for the **active** Connect profile (emit path).

    Prefers ``connect-<driver>:<profile_id>`` when named profiles exist.
    Falls back to bare MS-D2 ids only when profiles list is empty but singleton
    fields are set (should be rare after ConnectSettings migrate validator).
    """
    if settings is None:
        return None

    connect = getattr(settings, "connect", None)
    inject = getattr(settings, "inject", None)
    hints = getattr(settings, "hints", None)
    if connect is None:
        return None

    env = getattr(hints, "environment", None) if hints else None
    env_val = env.value if hasattr(env, "value") else (str(env) if env else None)

    preferred: list[str] = []
    if env_val == "kubernetes":
        preferred = ["kubernetes", "docker", "broker", "toxiproxy", "host"]
    elif env_val == "docker_compose":
        preferred = ["docker", "kubernetes", "broker", "toxiproxy", "host"]
    elif env_val in ("bare_metal", "cloud_vm"):
        preferred = ["host", "kubernetes", "docker", "broker", "toxiproxy"]
    else:
        preferred = ["kubernetes", "docker", "broker", "toxiproxy", "host"]

    for driver in preferred:
        profiles = getattr(connect, f"{driver}_profiles", None) or []
        if profiles:
            active = _active_profile(connect, driver)
            if active is not None and _profile_configured(driver, active):
                return profile_infra_id(driver, active.profile_id)
            continue
        # Singleton fallback (pre-migrate / empty profiles)
        if driver == "kubernetes":
            k = getattr(connect, "kubernetes", None)
            has = (
                _non_empty(getattr(k, "kubeconfig", None))
                or _non_empty(getattr(k, "context", None))
                or _non_empty(getattr(inject, "kubeconfig", None) if inject else None)
                or _non_empty(getattr(inject, "context", None) if inject else None)
            )
            if has:
                return bare_infra_id("kubernetes")
        elif driver == "docker":
            d = getattr(connect, "docker", None)
            if _non_empty(getattr(d, "host", None)) or _non_empty(
                getattr(d, "compose_file", None)
            ):
                return bare_infra_id("docker")
        elif driver == "broker":
            b = getattr(connect, "broker", None)
            if _non_empty(getattr(b, "bootstrap", None)) or _non_empty(
                getattr(b, "admin_api_url", None)
            ):
                return bare_infra_id("broker")
        elif driver == "toxiproxy":
            t = getattr(connect, "toxiproxy", None)
            if _non_empty(getattr(t, "api_url", None)):
                return bare_infra_id("toxiproxy")
        elif driver == "host":
            h = getattr(connect, "host", None)
            if _non_empty(getattr(h, "hostname", None)):
                return bare_infra_id("host")
    return None


def infer_infra_id_from_cluster_context(ctx: Any | None) -> str | None:
    """Backfill infra_id for legacy audit events that predate the field."""
    if ctx is None:
        return None
    explicit = getattr(ctx, "infra_id", None)
    if _non_empty(explicit):
        return str(explicit).strip()
    if isinstance(ctx, dict):
        explicit = ctx.get("infra_id")
        if _non_empty(explicit):
            return str(explicit).strip()
        kube_context = ctx.get("kube_context")
        docker_host = ctx.get("docker_host")
        env_hint = ctx.get("environment_hint")
    else:
        kube_context = getattr(ctx, "kube_context", None)
        docker_host = getattr(ctx, "docker_host", None)
        env_hint = getattr(ctx, "environment_hint", None)

    # Pre-D3a / untagged → bare ids (alias to legacy singleton at filter time)
    if _non_empty(kube_context):
        return bare_infra_id("kubernetes")
    if _non_empty(docker_host):
        return bare_infra_id("docker")
    hint = str(env_hint or "").lower()
    if "kube" in hint or hint == "kubernetes":
        return bare_infra_id("kubernetes")
    if "docker" in hint:
        return bare_infra_id("docker")
    return None
