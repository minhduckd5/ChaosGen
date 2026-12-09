"""
Resolve Prometheus / Loki base URLs for live ingestion.

Priority: the execution Connect profile's own URL → settings.yaml observability hints (the old global
URL, kept as a fallback) → registry-vm defaults (with warning).
"""

from __future__ import annotations

import logging

from chaosgen.config.settings import ChaosGenSettings, ChaosGenSettings as Settings
from chaosgen.schemas.discovery import ObservabilityProfile, ObservabilityTool

logger = logging.getLogger(__name__)

# MODIFIED: public OSS defaults — localhost only (no private lab RFC1918)
DEFAULT_REGISTRY_IP = "127.0.0.1"
DEFAULT_PROMETHEUS_URL = f"http://{DEFAULT_REGISTRY_IP}:9090"
DEFAULT_LOKI_URL = f"http://{DEFAULT_REGISTRY_IP}:3100"


# Same order as web/src/lib/primaryConnect.ts resolvePrimaryInfraId: the environment picks the driver first.
_DRIVER_ORDER = {
    "docker_compose": ("docker", "kubernetes", "broker", "toxiproxy", "host"),
    "bare_metal": ("host", "kubernetes", "docker", "broker", "toxiproxy"),
    "cloud_vm": ("host", "kubernetes", "docker", "broker", "toxiproxy"),
}
_DEFAULT_ORDER = ("kubernetes", "docker", "broker", "toxiproxy", "host")


def execution_profile(settings: ChaosGenSettings | None):
    """The Connect profile runs execute on: the active one of the first driver that has profiles."""
    if settings is None:
        return None
    environment = getattr(settings.hints.environment, "value", settings.hints.environment)
    for driver in _DRIVER_ORDER.get(str(environment or ""), _DEFAULT_ORDER):
        profiles = getattr(settings.connect, f"{driver}_profiles", None) or []
        if not profiles:
            continue
        active_id = getattr(settings.connect, f"active_{driver}_profile_id", None)
        return next((p for p in profiles if p.profile_id == active_id), profiles[0])
    return None


def execution_profile_url(settings: ChaosGenSettings | None, field: str) -> str | None:
    """`prometheus_url` or `loki_url` of the execution profile, when that profile sets one."""
    profile = execution_profile(settings)
    if profile is None:
        return None
    return (getattr(profile, field, None) or "").strip().rstrip("/") or None


def resolve_prometheus_url(settings: ChaosGenSettings | None = None) -> str:
    # --- START MODIFICATION ---
    # When callers omit settings (e.g. orchestrator default SS), load disk so
    # Approve does not silently fall back to 127.0.0.1 while Settings has lab URLs.
    if settings is None:
        try:
            from chaosgen.config.settings import load_settings

            settings = load_settings()
        except Exception:
            settings = None
    # --- END MODIFICATION ---
    own = execution_profile_url(settings, "prometheus_url")
    if own:
        return own
    for hint in (settings.hints.observability if settings else []):
        if hint.tool == ObservabilityTool.PROMETHEUS:
            return hint.url.rstrip("/")
    logger.warning(
        "No prometheus URL in settings.hints.observability — falling back to "
        "DEFAULT_PROMETHEUS_URL (%s). Run `chaosgen config init` or set hints.",
        DEFAULT_PROMETHEUS_URL,
    )
    return DEFAULT_PROMETHEUS_URL


def resolve_loki_url(settings: ChaosGenSettings | None = None) -> str:
    # --- START MODIFICATION ---
    if settings is None:
        try:
            from chaosgen.config.settings import load_settings

            settings = load_settings()
        except Exception:
            settings = None
    # --- END MODIFICATION ---
    own = execution_profile_url(settings, "loki_url")
    if own:
        return own
    for hint in (settings.hints.observability if settings else []):
        if hint.tool == ObservabilityTool.LOKI:
            return hint.url.rstrip("/")
    logger.warning(
        "No loki URL in settings.hints.observability — falling back to "
        "DEFAULT_LOKI_URL (%s). Run `chaosgen config init` or set hints.",
        DEFAULT_LOKI_URL,
    )
    return DEFAULT_LOKI_URL


def build_observability_profile(settings: Settings | None = None) -> ObservabilityProfile:
    """Observability profile for microservices-focused pipeline (live endpoints)."""
    prom = resolve_prometheus_url(settings)
    loki = resolve_loki_url(settings)
    detected = [ObservabilityTool.PROMETHEUS, ObservabilityTool.LOKI]
    missing = [t for t in ObservabilityTool if t not in detected]
    return ObservabilityProfile(
        has_metrics=True,
        metrics_endpoint=prom,
        has_logs=True,
        logs_endpoint=loki,
        has_traces=False,
        detected=detected,
        missing=missing,
    )
