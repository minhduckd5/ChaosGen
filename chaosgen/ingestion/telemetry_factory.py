"""Factory helpers for live telemetry collectors."""

from __future__ import annotations

import hashlib
import logging
import subprocess

from chaosgen.config.secrets import load_secrets
from chaosgen.config.settings import ChaosGenSettings
from chaosgen.config.telemetry_endpoints import resolve_loki_url, resolve_prometheus_url
from chaosgen.ingestion.collector import TelemetryCollector, DEFAULT_LOG_QUERY
from chaosgen.ingestion.loki_client import LokiClient
from chaosgen.ingestion.prometheus_client import PrometheusClient
from chaosgen.telemetry.pack_loader import ResolvedPackQueries

logger = logging.getLogger(__name__)


def build_prometheus_client(
    url: str | None = None,
    settings: ChaosGenSettings | None = None,
) -> PrometheusClient:
    secrets = load_secrets()
    return PrometheusClient(
        url or resolve_prometheus_url(settings),
        bearer_token=secrets.get("PROMETHEUS_TOKEN"),
    )


def build_loki_client(
    url: str | None = None,
    settings: ChaosGenSettings | None = None,
) -> LokiClient:
    secrets = load_secrets()
    return LokiClient(
        url or resolve_loki_url(settings),
        bearer_token=secrets.get("LOKI_TOKEN"),
    )


def build_telemetry_collector(
    settings: ChaosGenSettings | None = None,
    log_query: str | None = None,
    prom_url: str | None = None,
    loki_url: str | None = None,
    pack_queries: ResolvedPackQueries | None = None,
) -> TelemetryCollector:
    # MODIFIED: P8 — log_query / custom_promql from settings.ingest
    # MODIFIED: form-first telemetry packs attached when settings present
    # MODIFIED: pack_queries override for Guided Custom (session-only; no disk write)
    resolved_log_query = log_query
    if resolved_log_query is None:
        if settings is not None:
            resolved_log_query = settings.ingest.log_query
        else:
            resolved_log_query = DEFAULT_LOG_QUERY
    prom = build_prometheus_client(prom_url, settings)
    loki = build_loki_client(loki_url, settings)
    collector = TelemetryCollector(
        prometheus=prom, loki=loki, log_query=resolved_log_query
    )
    if settings is not None:
        if settings.ingest.custom_promql:
            collector.default_custom_queries = dict(settings.ingest.custom_promql)
        collector.allow_legacy_golden = bool(settings.ingest.allow_legacy_golden)
        collector.quality_policy_id = settings.telemetry.quality_policy_id
        collector.min_coverage_ratio = settings.telemetry.min_coverage_ratio
        collector.max_failed_query_ratio = settings.telemetry.max_failed_query_ratio
        collector.reject_truncated = settings.telemetry.reject_truncated
        # MODIFIED: Resolve the operator policy once per collector session.
        from chaosgen.telemetry.quality import resolve_quality_policy
        collector.quality_policy = resolve_quality_policy(
            settings.telemetry.quality_runtime, settings.telemetry.quality_overrides
        )
        from chaosgen.config.infra_id import resolve_infra_id_from_settings

        collector.connect_profile_id = resolve_infra_id_from_settings(settings)
    # --- START MODIFICATION ---
    # Session override (Guided Custom) wins over settings packs
    if pack_queries is not None:
        collector.pack_queries = pack_queries
    elif settings is not None:
        try:
            from chaosgen.telemetry.pack_loader import resolve_packs

            collector.pack_queries = resolve_packs(
                settings.ingest.telemetry_profile,
                extra_packs=settings.ingest.extra_packs,
                namespace=settings.ingest.scope_namespace,
            )
        except ValueError as exc:
            logger.warning("Telemetry pack resolve failed (%s); legacy golden only", exc)
            collector.pack_queries = None
    # MODIFIED: Source identity is the Connect and endpoint binding. Query selection
    # has separate provenance and must not invalidate the same physical source.
    fingerprint_parts = [
        "telemetry-source-v2",
        collector.connect_profile_id or "unbound",
        prom.base_url,
        loki.base_url,
    ]
    collector.source_fingerprint = hashlib.sha256(
        "|".join(fingerprint_parts).encode("utf-8")
    ).hexdigest()
    # MODIFIED: Re-probe the pinned VM ingress boundary as well as Kubernetes identity.
    if settings is not None:
        binding = settings.telemetry.source_bindings.get(collector.connect_profile_id or "")
        if binding and binding.source_fingerprint == collector.source_fingerprint and binding.exclusive:
            from chaosgen.advisor.target_inventory import KubernetesInventory
            from chaosgen.evaluation.source_boundary import verify_boundary
            try:
                profile = settings.connect.kubernetes
                inventory = KubernetesInventory(kubeconfig=profile.kubeconfig, context=profile.context,
                                                connect_id=collector.connect_profile_id)
                def binding_probe() -> bool:
                    proof = verify_boundary(settings)
                    collector.boundary_proof = proof
                    return (inventory.fingerprint() == binding.cluster_fingerprint
                            and proof.get("status") == "verified"
                            and proof.get("boundary_fingerprint") == binding.boundary_fingerprint)

                collector.source_binding_verified = binding_probe()
                collector.binding_probe = binding_probe
                collector.allowed_cluster_labels = frozenset(binding.cluster_labels)
            except (ValueError, KeyError, OSError, RuntimeError, subprocess.SubprocessError):
                collector.source_binding_verified = False
    # --- END MODIFICATION ---
    return collector


def check_live_stack(
    settings: ChaosGenSettings | None = None,
    prom_url: str | None = None,
    loki_url: str | None = None,
) -> dict[str, str]:
    """Health-check Prometheus and Loki with auth-aware probes."""
    prom = build_prometheus_client(prom_url, settings)
    loki = build_loki_client(loki_url, settings)
    prom_ok, prom_msg = prom.probe()
    loki_ok, loki_msg = loki.probe()
    return {
        "prometheus": prom_msg if prom_ok else f"FAIL: {prom_msg}",
        "loki": loki_msg if loki_ok else f"FAIL: {loki_msg}",
    }
