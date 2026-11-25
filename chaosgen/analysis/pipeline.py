"""
GUI-facing telemetry analysis pipeline (live stack or offline export).
"""

from __future__ import annotations

# --- START MODIFICATION ---
# P7: honor absolute windows via collect_range; pass AnomalySettings into detector
# --- END MODIFICATION ---

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal

from chaosgen.advisor.context_builder import ContextBuilder
from chaosgen.advisor.pipeline import run_advisor_pipeline
from chaosgen.config.settings import load_settings
from chaosgen.discovery import resolve_discovery_report
from chaosgen.ingestion.export_loader import ExportLoader
from chaosgen.ingestion.telemetry_factory import (
    build_telemetry_collector,
    check_live_stack,
)
import os
import pandas as pd
from datetime import datetime
from chaosgen.ingestion.window import resolve_collection_window
from chaosgen.ml.feature_engineering import FeatureEngineer
from chaosgen.ml.anomaly_detector import AnomalyDetector
from chaosgen.ml.canonical_features import apply_canonical_features
from chaosgen.ml.cluster_labels import ClusterLabelStore
from chaosgen.schemas.scenarios import AdvisorReport, AnomalyCluster, AnomalySummary
from chaosgen.schemas.telemetry import TelemetryQualityEnvelope
from chaosgen.telemetry.guided_discovery import (
    discovered_from_dicts,
    discovered_to_pack_queries,
    resolve_scope_namespace,
)


@dataclass
class AnalysisRequest:
    source: Literal["live", "export"]
    prom_url: str
    loki_url: str
    lookback_hours: float = 24
    start_datetime: datetime | None = None
    end_datetime: datetime | None = None
    export_path: str | None = None
    clustering_mode: str = "auto"
    n_clusters: int = 5
    generate_scenarios: bool = True
    llm_provider: str = "ollama"
    llm_model: str | None = None
    config_path: str | None = None
    skip_gatekeeper: bool = False
    model_path: str | None = None
    fit_on_this_run: bool = False
    candidate_manifest_sha256: str | None = None
    analysis_mode: Literal["selected", "adaptive", "frozen"] = "selected"
    # --- START MODIFICATION ---
    # P0: Telemetry tab session override (not written to disk)
    telemetry_profile: str | None = None
    extra_packs: list[str] | None = None
    scope_namespace: str | None = None
    # Guided Custom: session ticks only (no ~/.config write)
    ingest_mode: Literal["default", "custom"] = "default"
    custom_queries: list[dict[str, Any]] | None = None
    # --- END MODIFICATION ---


@dataclass
class AnalysisResult:
    source_label: str
    metric_series: int
    total_samples: int
    log_streams: int
    feature_rows: int
    lookback_hours: float = 24.0
    clustering_label: str = ""
    window_start: datetime | None = None
    window_end: datetime | None = None
    clusters: list[AnomalyCluster] = field(default_factory=list)
    summaries: list[AnomalySummary] = field(default_factory=list)
    report: AdvisorReport = field(default_factory=lambda: AdvisorReport(anomalies_found=0))
    plot_path: str | None = None
    timeline_df: pd.DataFrame | None = None
    telemetry_quality: TelemetryQualityEnvelope = field(
        default_factory=TelemetryQualityEnvelope
    )
    model_requested: str | None = None
    model_effective: str = "not_run"
    model_fallback_reason: str | None = None
    ingest_mode: str = "default"
    candidate_details: dict[str, Any] = field(default_factory=dict)
    frozen_advisor_evidence: dict[str, Any] = field(default_factory=dict)


def check_telemetry_endpoints(prom_url: str, loki_url: str) -> dict[str, str]:
    return check_live_stack(prom_url=prom_url, loki_url=loki_url)


def probe_guided_catalog_endpoints(
    prom_url: str,
    loki_url: str,
    namespace: str = "default",
) -> dict[str, Any]:
    """
    Background prefetch for Guided Custom Discovery (Ping OK → warm cache).

    Returns a plain dict so Qt signals stay pickle-friendly across threads:
    ``{"ok": True, "catalog": GuidedCatalog, "namespace": str}`` or
    ``{"ok": False, "error": str, "namespace": str}``.
    """
    from chaosgen.ingestion.telemetry_factory import (
        build_loki_client,
        build_prometheus_client,
    )
    from chaosgen.telemetry.guided_discovery import probe_guided_catalog

    ns = (namespace or "default").strip() or "default"
    try:
        prom = build_prometheus_client(prom_url)
        loki = build_loki_client(loki_url)
        catalog = probe_guided_catalog(prom, loki, namespace=ns)
        return {"ok": True, "catalog": catalog, "namespace": ns}
    except Exception as exc:
        return {"ok": False, "error": str(exc), "namespace": ns}


def test_llm_provider(provider: str, model: str | None = None) -> tuple[bool, str]:
    """Verify LLM credentials and connectivity for the selected provider."""
    from chaosgen.config.secrets import MissingAPIKeyError, provider_credential_status

    ready, cred_msg = provider_credential_status(provider)
    if not ready:
        return False, cred_msg

    try:
        from chaosgen.advisor.llm_advisor import build_provider

        llm = build_provider(provider, model=model)
        ok, probe_msg = llm.probe()
        if ok:
            return True, probe_msg
        return False, probe_msg
    except MissingAPIKeyError as exc:
        return False, str(exc)
    except Exception as exc:
        return False, str(exc)


def run_gui_analysis_pipeline(
    request: AnalysisRequest,
    progress_cb=None,
) -> AnalysisResult:
    """Synchronous pipeline logic called by worker thread."""
    # MODIFIED: the frozen pilot admits only saved data at this checkpoint.
    if request.analysis_mode == "frozen":
        if (request.source != "export" or not request.export_path or request.generate_scenarios
                or request.model_path or request.candidate_manifest_sha256):
            raise ValueError("Frozen pilot requires a saved capture and generate_scenarios=false; model overrides are unavailable")
        from chaosgen.ml.frozen_capture import analyze_saved_capture

        return analyze_saved_capture(Path(request.export_path))
    if request.analysis_mode not in {"selected", "adaptive"}:
        raise ValueError("Unsupported analysis mode")
    if request.analysis_mode == "adaptive":
        from chaosgen.ml.adaptive_selection import select_adaptive_bundle
        from chaosgen.ml.lab_candidate_analysis import analyze_capture

        if request.model_path or request.candidate_manifest_sha256:
            raise ValueError("Adaptive mode cannot override an explicitly selected model")
        if request.source != "export" or not request.export_path or request.generate_scenarios:
            raise ValueError("Adaptive mode requires a numeric capture export and generate_scenarios=false")
        selection = select_adaptive_bundle()
        result = analyze_capture(replace(request, model_path=selection["model_path"],
                                         candidate_manifest_sha256=selection["manifest_sha256"]),
                                 progress_cb=progress_cb)
        if result.report and result.report.generated_experiments:
            raise ValueError("Adaptive capture analysis cannot produce executable scenarios")
        result.candidate_details["selection"] = selection
        return result
    settings = load_settings(request.config_path)
    if request.fit_on_this_run and (request.source != "live" or request.model_path
            or request.candidate_manifest_sha256 or request.analysis_mode != "selected"):
        raise ValueError("Fit on this run is available only for exploratory live analysis without a model override")
    model_requested = None if request.fit_on_this_run else request.model_path or settings.anomaly.default_model_path
    if model_requested and not os.path.isfile(model_requested):
        raise FileNotFoundError(f"Requested model path does not exist: {model_requested}")
    if request.candidate_manifest_sha256:
        from chaosgen.ml.lab_candidate_analysis import analyze_capture

        return analyze_capture(request, progress_cb=progress_cb)
    if request.clustering_mode:
        settings.anomaly.clustering_mode = request.clustering_mode
    if request.n_clusters:
        settings.anomaly.n_clusters = request.n_clusters

    # --- START MODIFICATION ---
    # P0: apply Telemetry-tab session ingest override (memory only)
    if request.telemetry_profile:
        settings.ingest.telemetry_profile = request.telemetry_profile
    if request.extra_packs is not None:
        settings.ingest.extra_packs = list(request.extra_packs)
    if request.scope_namespace:
        settings.ingest.scope_namespace = request.scope_namespace
    else:
        settings.ingest.scope_namespace = resolve_scope_namespace(settings)

    pack_override = None
    if request.ingest_mode == "custom":
        if not request.custom_queries:
            raise ValueError("Select at least one metric to proceed")
        pack_override = discovered_to_pack_queries(
            discovered_from_dicts(request.custom_queries)
        )
    # --- END MODIFICATION ---

    def _progress(message: str) -> None:
        # MODIFIED: phase breadcrumbs for web OUTPUT / GUI progress strip
        if progress_cb:
            progress_cb(message)

    if request.source == "export" and request.export_path:
        _progress(f"Loading telemetry export: {request.export_path}...")
        loader = ExportLoader.resolve_bundle(request.export_path)
        dataset = loader.load()
        source_label = f"export:{loader.export_root.name}"
        window = resolve_collection_window(dataset=dataset, settings=settings)
    else:
        window = resolve_collection_window(
            hours=request.lookback_hours,
            start=request.start_datetime,
            end=request.end_datetime,
            settings=settings,
        )
        if pack_override is not None:
            pack_note = (
                f"mode=custom queries={len(pack_override.queries)} "
                f"ns={settings.ingest.scope_namespace}"
            )
        else:
            pack_note = (
                f"packs={settings.ingest.telemetry_profile}"
                f"+{settings.ingest.extra_packs} ns={settings.ingest.scope_namespace}"
            )
        _progress(
            f"Collecting live telemetry ({window.start.isoformat()} → "
            f"{window.end.isoformat()}, {window.lookback_hours:.1f}h; {pack_note})..."
        )
        collector = build_telemetry_collector(
            settings=settings,
            loki_url=request.loki_url,
            prom_url=request.prom_url,
            pack_queries=pack_override,
        )
        # MODIFIED: use collect_range so absolute GUI datetimes are honored
        dataset = collector.collect_range(
            start=window.start,
            end=window.end,
            step=settings.telemetry.step,
        )
        source_label = f"live ({window.lookback_hours:.1f}h)"

    _progress(
        f"Telemetry collected: metrics={len(dataset.metrics)} samples={dataset.total_samples} "
        f"logs={len(dataset.logs)}"
    )
    quality = dataset.quality
    quality_enforced = bool(dataset.provenance)
    if quality_enforced and not quality.passed:
        _progress(f"Telemetry quality blocked analysis: {quality.reason}")
        features = pd.DataFrame()
    else:
        _progress("Engineering features…")
        fe = FeatureEngineer(settings=settings.features)
        features = fe.transform(dataset)
        features = apply_canonical_features(features, settings.features)

    clustering_label = (
        f"fixed-k={settings.anomaly.n_clusters}"
        if settings.anomaly.clustering_mode == "fixed"
        else "auto-k"
    )
    clusters: list[AnomalyCluster] = []
    summaries: list[AnomalySummary] = []
    plot_path = None
    feature_rows = 0
    timeline_df = None
    model_effective = "not_run"
    model_fallback_reason = None

    if not features.empty:
        _progress(f"Features ready: rows={len(features)} — anomaly detection…")
        # MODIFIED: pass AnomalySettings so GUI auto/fixed mode actually applies
        detector = AnomalyDetector(settings=settings.anomaly)
        model_path = model_requested
        label_store = None
        if model_path:
            # A requested model must load successfully. Never substitute a fit
            # on the evaluation window after a layout or semantics failure.
            _progress(f"Loading ML model: {model_path}")
            detector.load_model(model_path, expected_layout=settings.features.layout)
            model_effective = str(model_path)
            label_store = ClusterLabelStore.sidecar_for_model(model_path)
            if label_store.path.exists():
                label_store.load()
        else:
            _progress("Fitting anomaly model (dynamic)…")
            detector.fit(features)
            model_effective = "dynamic_fit"

        clusters, summaries = detector.detect_and_summarize(features)
        if label_store is not None:
            summaries = label_store.annotate_summaries(summaries)
        feature_rows = len(features)
        if detector.last_chosen_k is not None:
            mode = settings.anomaly.clustering_mode
            clustering_label = f"{mode}-k={detector.last_chosen_k}"

        _progress(
            f"Detection done: clusters={len(clusters)} summaries={len(summaries)} "
            f"({clustering_label})"
        )

        plot_path = os.path.join("scratch", "gui_anomaly_timeline.png")
        try:
            detector.plot_timeline(features, plot_path)
        except Exception as exc:
            import logging
            logging.getLogger(__name__).error("Failed to generate GUI timeline plot: %s", exc)
            plot_path = None

        try:
            timeline_df = detector.get_timeline_data(features)
        except Exception as exc:
            import logging
            logging.getLogger(__name__).error("Failed to compute GUI timeline data: %s", exc)
            timeline_df = None
    else:
        _progress("No feature rows — skipping anomaly detection")

    report = AdvisorReport(
        anomalies_found=len(clusters),
        clusters=clusters,
        summaries=summaries,
    )

    if request.generate_scenarios and summaries:
        provider = request.llm_provider or "settings-default"
        _progress(
            f"LLM scenario generation (provider={provider}, "
            f"skip_gatekeeper={request.skip_gatekeeper})…"
        )
        pipeline_settings = load_settings(request.config_path)
        if request.llm_provider:
            pipeline_settings = pipeline_settings.model_copy(
                update={
                    "llm_provider": request.llm_provider,
                    "llm_model": request.llm_model or pipeline_settings.llm_model,
                }
            )
        discovery = resolve_discovery_report(settings=pipeline_settings)
        ctx = ContextBuilder(discovery).build()
        report = run_advisor_pipeline(
            clusters,
            summaries,
            settings=pipeline_settings,
            lookback_hours=float(window.lookback_hours),
            context=ctx,
            skip_gatekeeper=request.skip_gatekeeper,
            generate_chaos=True,
        )
        n_exp = len(report.generated_experiments) if report else 0
        _progress(f"Scenario generation complete: experiments={n_exp}")
    elif request.generate_scenarios:
        _progress("Skipping LLM scenarios — no anomaly summaries")
    else:
        _progress("Scenario generation disabled")

    _progress("Building analysis result…")

    return AnalysisResult(
        source_label=source_label,
        metric_series=len(dataset.metrics),
        total_samples=dataset.total_samples,
        log_streams=len(dataset.logs),
        feature_rows=feature_rows,
        lookback_hours=float(window.lookback_hours),
        clustering_label=clustering_label,
        window_start=window.start,
        window_end=window.end,
        clusters=clusters,
        summaries=summaries,
        report=report,
        plot_path=plot_path,
        timeline_df=timeline_df,
        telemetry_quality=quality,
        model_requested=model_requested,
        model_effective=model_effective,
        model_fallback_reason=model_fallback_reason,
        ingest_mode=request.ingest_mode,
    )


run_analysis = run_gui_analysis_pipeline
