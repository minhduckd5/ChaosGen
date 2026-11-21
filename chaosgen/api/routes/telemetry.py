"""Telemetry readiness, live connectivity check, and anomaly analysis routes."""

from __future__ import annotations

import logging
import inspect
import asyncio
import json
import os
import tempfile
import threading
import hashlib
import time
from collections import OrderedDict
from dataclasses import replace
from uuid import UUID, uuid4
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from chaosgen.api.deps import GatewaySecretDep, MutatingLockDep, OperatorDep, OrchestratorDep
from chaosgen.api.telemetry_progress import clear_progress, get_progress, set_progress
from chaosgen.config.llm_resolve import (
    LLMProviderUnresolved,
    resolve_llm_model,
    resolve_llm_provider,
)
from chaosgen.config.secrets import INSPECTION_API_KEY, MissingAPIKeyError, get_key
from chaosgen.config.settings import load_settings
from chaosgen.config.telemetry_endpoints import (
    resolve_loki_url,
    resolve_prometheus_url,
)
from chaosgen.ingestion.telemetry_factory import check_live_stack
from chaosgen.schemas.discovery import ObservabilityTool
from chaosgen.telemetry.guided_discovery import GuidedCatalog, resolve_scope_namespace


# The analysis pipeline and review builder pull in scikit-learn, SciPy, pandas and networkx.
# They load on first use instead of at API start. The names stay module attributes, so
# tests can still patch them (for example ``routes.telemetry.run_gui_analysis_pipeline``).
_HEAVY = {
    "AnalysisRequest": "chaosgen.gui.analysis_pipeline",
    "probe_guided_catalog_endpoints": "chaosgen.gui.analysis_pipeline",
    "run_gui_analysis_pipeline": "chaosgen.gui.analysis_pipeline",
    "build_review_payload": "chaosgen.api.telemetry_review",
}


def __getattr__(name):
    module = _HEAVY.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib

    value = getattr(importlib.import_module(module), name)
    globals()[name] = value
    return value


def _heavy(name):
    """Return the patched module attribute if one is set, otherwise load it."""
    return globals()[name] if name in globals() else __getattr__(name)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1", tags=["telemetry"])

MAX_CAPTURE_UPLOAD_BYTES = 16 * 2**20
_CAPTURE_UPLOAD_LOCK = threading.Lock()
_FROZEN_ADVISOR_LOCK = threading.Lock()
_FROZEN_REVIEW_TTL = 30 * 60


def _remember_frozen_review(request, operator, result):
    reviews = getattr(request.app.state, "frozen_reviews", None)
    if reviews is None:
        reviews = request.app.state.frozen_reviews = OrderedDict()
    review_id = uuid4()
    reviews[review_id] = (operator, time.monotonic() + _FROZEN_REVIEW_TTL, result)
    while len(reviews) > 4:
        reviews.popitem(last=False)
    return str(review_id)


def _require_empty_idle_queue(orch):
    if orch.pending_experiments or orch.state != "idle":
        raise HTTPException(409, "Finish the current run or resolve pending approvals before generating scenarios.")


@router.post("/telemetry/frozen-review/{review_id}/generate")
def generate_frozen_review_scenarios(
    review_id: UUID, request: Request, orch: OrchestratorDep,
    lock: MutatingLockDep, operator: OperatorDep, _: GatewaySecretDep,
):
    from chaosgen.advisor.frozen_review import FrozenReviewRefusal, generate_review_drafts

    if not _FROZEN_ADVISOR_LOCK.acquire(blocking=False):
        raise HTTPException(409, "Scenario generation is already running.")
    try:
        with lock:
            _require_empty_idle_queue(orch)
            reviews = getattr(request.app.state, "frozen_reviews", {})
            entry = reviews.get(review_id)
            if entry is None or entry[0] != operator or entry[1] <= time.monotonic():
                raise HTTPException(404, "This Review is unavailable. Run Analyze again.")
        try:
            report = generate_review_drafts(entry[2])
        except (LLMProviderUnresolved, MissingAPIKeyError, FrozenReviewRefusal) as exc:
            raise HTTPException(422, str(exc)) from exc
        except Exception as exc:
            logger.warning("Frozen Review Advisor failed (%s)", type(exc).__name__)
            raise HTTPException(502, "Scenario generation failed. Check the configured Advisor provider.") from exc
        review = _heavy("build_review_payload")(replace(entry[2], report=report, candidate_details={}))
        with lock:
            _require_empty_idle_queue(orch)
            if reviews.get(review_id) is not entry or entry[1] <= time.monotonic():
                raise HTTPException(404, "This Review expired during generation. Run Analyze again.")
            if report.generated_experiments:
                orch.set_audit_context(actor=operator, path_used="api_hitl")
                orch.run_ai_experiment(report, review_drafts=True)
            reviews.pop(review_id)
        return {
            "queued": len(report.generated_experiments),
            "review": review,
        }
    finally:
        _FROZEN_ADVISOR_LOCK.release()


@router.get("/telemetry/frozen-status")
def frozen_status() -> dict[str, bool]:
    from chaosgen.ingestion.frozen_prometheus import live_enabled
    return {"enabled": True, "live_enabled": live_enabled()}


class FrozenWindowRequest(BaseModel):
    start: int = Field(ge=360, strict=True)
    end: int = Field(ge=420, strict=True)
    clustering_mode: Literal["fixed", "auto"] = "fixed"
    n_clusters: int = Field(default=2, ge=2, le=20, strict=True)


# Rollback entry point for the original three-detector Analyze workflow.
@router.post("/telemetry/analyze-frozen-window")
def analyze_frozen_window(payload: FrozenWindowRequest, request: Request, orch: OrchestratorDep,
                          lock: MutatingLockDep, operator: OperatorDep, _: GatewaySecretDep):
    from chaosgen.ingestion.frozen_live import analyze_live_window
    with lock:
        if orch.pending_experiments:
            raise HTTPException(409, "Pending approval queue blocks capture analysis.")
        try:
            source = getattr(request.app.state, "frozen_query_source", None)
            if source is None:
                from chaosgen.ingestion.frozen_prometheus import configured_source
                source = configured_source(start=payload.start, end=payload.end)
            result = analyze_live_window(start=payload.start, end=payload.end,
                read_identity=source.read_identity, query=source.query,
                clustering_mode=payload.clustering_mode, n_clusters=payload.n_clusters)
        except (ValueError, TimeoutError, KeyError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from exc
        review = _heavy("build_review_payload")(result)
        return {"analyzed": True, "analysis_mode": "frozen", "review": review,
                "review_id": _remember_frozen_review(request, operator, result),
                "candidate_details": result.candidate_details, "metric_series": 28,
                "log_streams": 0, "anomalies_found": review["summary"]["anomalies_found"],
                "generated_experiments_count": 0, "replaced_unapproved_count": 0}


class TelemetryCheckRequest(BaseModel):
    prom_url: Optional[str] = None
    loki_url: Optional[str] = None


class TelemetryAnalyzeRequest(BaseModel):
    source: Literal["live", "export"] = "live"
    lookback_hours: float = Field(24, ge=1 / 60, le=168, allow_inf_nan=False)
    export_path: Optional[str] = None
    clustering_mode: str = "auto"
    n_clusters: int = Field(5, ge=1, le=20)
    llm_provider: Optional[str] = None
    llm_model: Optional[str] = None
    skip_gatekeeper: bool = False
    # --- START MODIFICATION ---
    # Legacy AdvisorView analysis options
    generate_scenarios: bool = True
    model_path: Optional[str] = None
    live_model_mode: Optional[Literal["configured", "fit"]] = None
    candidate_manifest_sha256: Optional[str] = Field(None, pattern=r"^[0-9a-f]{64}$")
    analysis_mode: Literal["selected", "adaptive", "frozen"] = "selected"
    # Guided Custom (legacy GUI parity): session-only; not persisted to settings.yaml
    ingest_mode: Literal["default", "custom"] = "default"
    custom_queries: Optional[list[dict[str, Any]]] = None
    scope_namespace: Optional[str] = None
    # --- END MODIFICATION ---


class GuidedDiscoverRequest(BaseModel):
    prom_url: Optional[str] = None
    loki_url: Optional[str] = None
    namespace: Optional[str] = None


def _current_capture_model() -> tuple[str, str]:
    selected_model = load_settings().anomaly.default_model_path
    if not selected_model:
        raise HTTPException(422, "No current anomaly model is configured. No analysis was run.")
    try:
        model = Path(selected_model)
        if model.suffix.lower() != ".json":
            raise ValueError("A saved capture model manifest is required")
        with model.open("rb") as stream:
            manifest_bytes = stream.read(2**20 + 1)
        if len(manifest_bytes) > 2**20:
            raise ValueError("Model manifest exceeds its byte limit")
        manifest = json.loads(manifest_bytes)
        if not isinstance(manifest, dict) or manifest.get("schema") != "lab-domain-fitted-validation-artifact/1":
            raise ValueError("Incompatible model manifest")
        return selected_model, hashlib.sha256(manifest_bytes).hexdigest()
    except (OSError, ValueError) as exc:
        raise HTTPException(422, "The current model is not a compatible saved capture model. No analysis was run.") from exc


# --- START MODIFICATION ---
class EvidenceCaptureUpload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    observations: list[dict[str, Any]] = Field(min_length=1, max_length=7)
    baseline: list[dict[str, Any]] = Field(default_factory=list, max_length=7)
    # Optional entry-point error, latency and traffic evidence (schema lab-http-evidence/1).
    http: dict[str, Any] | None = None
    http_baseline: list[dict[str, Any]] = Field(default_factory=list, max_length=7)


def _prepare_evidence_upload(payload, directory: Path):
    from chaosgen.evaluation.telemetry_inspection import prepare_saved_captures

    captures = EvidenceCaptureUpload.model_validate(payload)
    groups = []
    for kind, batch in (("observation", captures.observations), ("baseline", captures.baseline)):
        paths = []
        for index, capture in enumerate(batch):
            path = directory / f"{kind}-{index}.json"
            with path.open("x", encoding="utf-8") as dest:
                json.dump(capture, dest, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            paths.append(path)
        groups.append(paths)
    return prepare_saved_captures(*groups, http=captures.http, http_baseline=captures.http_baseline)


async def _analyze_evidence_upload(payload, directory: Path, inspect_model: bool, flagged_only: bool = False) -> dict:
    try:
        windows, report = await run_in_threadpool(_prepare_evidence_upload, payload, directory)
        # Ensure malformed arithmetic cannot reach response serialization or the provider.
        await run_in_threadpool(json.dumps, report, allow_nan=False)
    except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError) as exc:
        raise HTTPException(422, "Invalid evidence capture or baseline. Check the capture schema, source and time bounds.") from exc

    result: dict[str, Any] = {"analysis_mode": "evidence", "report": report,
                              "inspection_status": "not_requested", "inspection": None}
    if not inspect_model:
        return result

    base_url = os.environ.get("CHAOSGEN_INSPECTION_BASE_URL", "").strip()
    model = os.environ.get("CHAOSGEN_INSPECTION_MODEL", "").strip()
    # Paid inspection requires the existing gateway secret check to have been active.
    if not all((base_url, model, os.environ.get("CHAOSGEN_GATEWAY_SECRET", "").strip())):
        result["inspection_status"] = "unconfigured"
        return result

    try:
        import httpx

        from chaosgen.evaluation.openai_inspection import OpenAIInspectionTransport
        from chaosgen.evaluation.telemetry_inspection import inspect_prepared_captures

        key = await run_in_threadpool(get_key, INSPECTION_API_KEY, "telemetry inspection")
        async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=20) as client:
            transport = await run_in_threadpool(
                OpenAIInspectionTransport, client, base_url, key, model,
                reserve_full_input=os.environ.get("CHAOSGEN_INSPECTION_RESERVE_FULL_INPUT") == "1",
                combo_models=os.environ.get("CHAOSGEN_INSPECTION_COMBO_MODELS", ""),
            )
            inspection = await inspect_prepared_captures(windows, report, transport, flagged_only=flagged_only)
            result.update(inspection=inspection, inspection_status=inspection["status"],
                          provider={"model": model, "calls": transport.receipts})
    except MissingAPIKeyError:
        result["inspection_status"] = "unconfigured"
    except Exception as exc:
        logger.warning("Evidence inspection unavailable (%s)", type(exc).__name__)
        result["inspection_status"] = "unavailable"
    return result
# --- END MODIFICATION ---


# --- START MODIFICATION ---
# Live analysis for the current evidence pipeline. Read-only collection from the approved lab Prometheus
# (the same source pin the frozen path verifies), then the same evidence, triage and optional bounded
# model inspection as the saved-capture upload. The frozen detector route above stays as the rollback.
LIVE_SETTLE_SECONDS = 120   # leave the newest scrape interval out so every series has its last sample
# The baseline is the stretch of history just before the observation window. Longer is not better.
# On three healthy lab days a +10% memory step was detected 79% of the time with a 1.5 h baseline, 71% with
# 6 h, 26% with 24 h and 2% with 48 h, and the unexplained flags over seven real days were 19 with 2 h and 36
# with 6 h. Slow ramps are the exception: a short baseline absorbs them, and none up to 24 h detects them.
LIVE_BASELINE_HOURS = 2
# A specific past window is allowed back to about the lab Prometheus retention. Collection binds to the pods
# running now, so a window from before a pod was replaced has no data for that service and triage says unknown.
LIVE_MAX_AGE_SECONDS = 13 * 86400


def _collect_live_payload(observation_minutes: int, baseline_hours: int,
                          observation_start: int | None = None) -> tuple[dict, dict]:
    from chaosgen.ingestion import live_evidence as live
    from chaosgen.ingestion.frozen_prometheus import SOURCE_APPROVAL_SHA256, load_source
    from chaosgen.ml import frozen_pilot as pilot

    source = load_source(pilot.PROJECT_ROOT, SOURCE_APPROVAL_SHA256)
    origin = source["origin"]
    if observation_start is None:
        end = (int(time.time()) - LIVE_SETTLE_SECONDS) // 60 * 60
        start = end - observation_minutes * 60
    else:
        start = observation_start
        end = start + observation_minutes * 60
    base_start = start - baseline_hours * 3600
    prom = live.Prometheus(origin)
    payload = {"observations": [live.collect_resources(prom, start, end)],
               "baseline": [live.collect_resources(prom, base_start, start)],
               "http": live.collect_http(origin, start, end),
               "http_baseline": [live.collect_http(origin, base_start, start)]}
    window = {"observation_start": start, "observation_end": end, "baseline_start": base_start,
              "baseline_end": start, "source": "approved lab Prometheus", "mode": "read-only queries",
              "window_kind": "lookback" if observation_start is None else "specific"}
    return payload, window


@router.post("/telemetry/analyze-live-evidence", summary="Collect live lab telemetry (read-only) and analyze it")
async def analyze_live_evidence(
    observation_minutes: int = Query(15, ge=5, le=1440),
    baseline_hours: int = Query(LIVE_BASELINE_HOURS, ge=1, le=24),
    observation_start: Optional[int] = Query(None, ge=0, description="UTC epoch seconds, minute aligned. Omit for the latest window."),
    inspect_model: bool = Query(False),
    orch: OrchestratorDep = None,
    lock: MutatingLockDep = None,
    operator: OperatorDep = None,
    _: GatewaySecretDep = None,
) -> dict[str, Any]:
    if observation_start is not None:
        now = int(time.time())
        if observation_start % 60:
            raise HTTPException(422, "The window start must be on a whole minute.")
        if observation_start + observation_minutes * 60 > now - LIVE_SETTLE_SECONDS:
            raise HTTPException(422, "The window must end at least two minutes ago. Choose an earlier start or a shorter window.")
        if observation_start < now - LIVE_MAX_AGE_SECONDS:
            raise HTTPException(422, "That window is older than the lab telemetry retention (about 13 days).")
    if not _CAPTURE_UPLOAD_LOCK.acquire(blocking=False):
        raise HTTPException(429, "Another analysis is running; try again after it finishes")
    try:
        try:
            payload, window = await run_in_threadpool(_collect_live_payload, observation_minutes, baseline_hours, observation_start)
        except (OSError, TimeoutError) as exc:
            raise HTTPException(503, "Lab Prometheus is unreachable. No analysis was run.") from exc
        except (ValueError, KeyError, TypeError) as exc:
            # Includes a pod identity change during collection and a missing or unapproved source pin.
            raise HTTPException(409, f"Live collection refused: {exc}") from exc
        with tempfile.TemporaryDirectory(prefix="chaosgen-live-") as directory:
            result = await _analyze_evidence_upload(payload, Path(directory), inspect_model, True)
        result["live_window"] = window
        return result
    finally:
        _CAPTURE_UPLOAD_LOCK.release()
# --- END MODIFICATION ---


@router.post("/telemetry/analyze-capture", summary="Analyze an uploaded synthetic numeric capture")
async def analyze_capture_upload(
    request: Request,
    analysis_mode: Literal["adaptive", "selected", "frozen", "evidence"] = Query("adaptive"),
    inspect_model: bool = Query(False),
    inspect_scope: Literal["all", "flagged"] = Query("all"),
    orch: OrchestratorDep = None,
    lock: MutatingLockDep = None,
    operator: OperatorDep = None,
    _: GatewaySecretDep = None,
) -> dict[str, Any]:
    if request.headers.get("x-capture-provenance") != "synthetic-lab-aggregates":
        raise HTTPException(422, "Confirm synthetic lab aggregate provenance before uploading")
    if request.headers.get("content-type", "").split(";")[0].lower() != "application/json":
        raise HTTPException(415, "A JSON numeric capture is required")
    if inspect_model and analysis_mode != "evidence":
        raise HTTPException(422, "Model inspection requires evidence analysis mode")
    if not _CAPTURE_UPLOAD_LOCK.acquire(blocking=False):
        raise HTTPException(429, "Another capture is being analyzed; try again after it finishes")
    try:
        with tempfile.TemporaryDirectory(prefix="chaosgen-capture-") as directory:
            path = Path(directory) / "capture.json"
            size = 0
            try:
                async with asyncio.timeout(30):
                    with path.open("xb") as stream:
                        async for chunk in request.stream():
                            size += len(chunk)
                            if size > MAX_CAPTURE_UPLOAD_BYTES:
                                raise HTTPException(413, "Capture exceeds the 16 MiB upload limit")
                            await run_in_threadpool(stream.write, chunk)
            except TimeoutError as exc:
                raise HTTPException(408, "Capture upload timed out") from exc
            try:
                capture = await run_in_threadpool(lambda: json.loads(path.read_bytes()))
            except (ValueError, UnicodeError, RecursionError) as exc:
                raise HTTPException(422, "Capture must contain valid JSON") from exc
            # MODIFIED: Route the evidence envelope through the same upload guard and cleanup.
            if analysis_mode == "evidence":
                return await _analyze_evidence_upload(capture, path.parent, inspect_model, inspect_scope == "flagged")
            # The frozen upload path uses the same original scorer as Frozen Analyze.
            expected_schema = "lab-pod-resource-capture/1" if analysis_mode == "frozen" else "lab-candidate-numeric-capture/1"
            if not isinstance(capture, dict) or capture.get("schema") != expected_schema:
                raise HTTPException(422, "A source-elapsed numeric capture is required")
            selected_model = None
            selected_hash = None
            if analysis_mode == "selected":
                selected_model, selected_hash = await run_in_threadpool(_current_capture_model)
            payload = TelemetryAnalyzeRequest(source="export", export_path=str(path),
                                              generate_scenarios=False, analysis_mode=analysis_mode,
                                              model_path=selected_model, candidate_manifest_sha256=selected_hash)
            return await run_in_threadpool(telemetry_analyze, payload, force=False, orch=orch,
                                          lock=lock, operator=operator, _=_, request=request)
    finally:
        _CAPTURE_UPLOAD_LOCK.release()


@router.get(
    "/telemetry/ready",
    summary="Check configured telemetry endpoints",
    description="Inspects saved settings to report if Prometheus and Loki URLs are configured.",
)
def telemetry_ready() -> dict[str, Any]:
    settings = load_settings()
    hints = list(getattr(getattr(settings, "hints", None), "observability", None) or [])
    prom = False
    loki = False
    for hint in hints:
        tool = getattr(hint, "tool", None)
        url = (getattr(hint, "url", None) or "").strip()
        if not url:
            continue
        if tool == ObservabilityTool.PROMETHEUS or str(tool).lower() == "prometheus":
            prom = True
        if tool == ObservabilityTool.LOKI or str(tool).lower() == "loki":
            loki = True
    return {
        "prometheus_configured": prom,
        "loki_configured": loki,
        "ready": prom or loki,
    }


@router.post(
    "/telemetry/check",
    summary="Probe live Prometheus and Loki connectivity",
    description="Performs active probe queries against configured or specified telemetry endpoints.",
)
def telemetry_check(payload: Optional[TelemetryCheckRequest] = None) -> dict[str, Any]:
    prom_url = payload.prom_url if payload and payload.prom_url else resolve_prometheus_url()
    loki_url = payload.loki_url if payload and payload.loki_url else resolve_loki_url()

    results = check_live_stack(prom_url=prom_url, loki_url=loki_url)
    prom_msg = results.get("prometheus", "")
    loki_msg = results.get("loki", "")

    return {
        "prometheus": {
            "url": prom_url,
            "connected": not prom_msg.startswith("FAIL:"),
            "message": prom_msg,
        },
        "loki": {
            "url": loki_url,
            "connected": not loki_msg.startswith("FAIL:"),
            "message": loki_msg,
        },
    }


def _catalog_to_dict(catalog: GuidedCatalog) -> dict[str, Any]:
    from dataclasses import asdict

    return {
        "queries": [asdict(q) for q in catalog.queries],
        "service_label": catalog.service_label,
        "prom_services": list(catalog.prom_services or []),
        "loki_apps": list(catalog.loki_apps or []),
        "warnings": list(catalog.warnings or []),
        "stack_summary": catalog.stack_summary or "",
        "suggested_count": len(catalog.suggested),
        "query_count": len(catalog.queries),
    }


@router.post(
    "/telemetry/guided-discover",
    summary="Probe Prom/Loki and classify golden-signal candidates (Guided Custom)",
    description=(
        "Legacy GUI Guided Discovery for web Telemetry tab. Returns Traffic/Errors/"
        "Latency/Saturation/Logs candidates with Suggested flags. Session-only."
    ),
)
def telemetry_guided_discover(
    payload: Optional[GuidedDiscoverRequest] = None,
    operator: OperatorDep = None,
    _: GatewaySecretDep = None,
) -> dict[str, Any]:
    settings = load_settings()
    prom_url = (
        payload.prom_url
        if payload and payload.prom_url
        else resolve_prometheus_url()
    ) or ""
    loki_url = (
        payload.loki_url
        if payload and payload.loki_url
        else resolve_loki_url()
    ) or ""
    ns = (
        (payload.namespace if payload and payload.namespace else None)
        or resolve_scope_namespace(settings)
    )
    if not prom_url.strip():
        raise HTTPException(status_code=422, detail="Prometheus URL is not configured")

    result = _heavy("probe_guided_catalog_endpoints")(prom_url, loki_url, namespace=ns)
    if not result.get("ok"):
        raise HTTPException(
            status_code=502,
            detail=str(result.get("error") or "guided discovery failed"),
        )
    catalog = result.get("catalog")
    if not isinstance(catalog, GuidedCatalog):
        raise HTTPException(status_code=502, detail="Empty discovery catalog")
    body = _catalog_to_dict(catalog)
    body["namespace"] = result.get("namespace") or ns
    body["ok"] = True
    return body


@router.get(
    "/telemetry/analyze/progress",
    summary="Read current analyze pipeline progress (debug / OUTPUT)",
    description="Lock-free snapshot of the in-flight analyze phase message for web OUTPUT polling.",
)
def telemetry_analyze_progress() -> dict[str, Any]:
    return get_progress()


@router.post(
    "/telemetry/analyze",
    summary="Trigger telemetry anomaly analysis and AI scenario generation (mutating)",
    description=(
        "Collects telemetry, runs anomaly detection/clustering, and passes findings "
        "to the AI advisor. Stages generated experiments in pending HITL queue. "
        "Returns 409 Conflict if unapproved scenarios exist unless force=true is passed."
    ),
)
def telemetry_analyze(
    payload: TelemetryAnalyzeRequest,
    force: bool = Query(False, description="Force replacement of unapproved pending scenarios"),
    orch: OrchestratorDep = None,
    lock: MutatingLockDep = None,
    operator: OperatorDep = None,
    _: GatewaySecretDep = None,
    request: Request = None,
) -> dict[str, Any]:
    with lock:
        # Symmetrical 409 Guard: Do not silently overwrite unapproved pending queue
        if orch.pending_experiments and not force:
            dropped = [getattr(e, "name", str(e)) for e in orch.pending_experiments]
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Queue contains {len(dropped)} unapproved scenario(s): {', '.join(dropped)}. "
                    "Pass ?force=true to replace."
                ),
            )

        dropped_count = len(orch.pending_experiments) if orch.pending_experiments else 0
        orch.set_audit_context(actor=operator, path_used="api_hitl")

        # MODIFIED: saved frozen captures need no endpoint or provider configuration.
        settings = None if payload.analysis_mode == "frozen" else load_settings()
        if payload.live_model_mode is not None:
            if (payload.source != "live" or payload.analysis_mode != "selected"
                    or payload.model_path or payload.candidate_manifest_sha256):
                raise HTTPException(422, "Explicit live modes cannot be combined with capture or model overrides.")
            if payload.live_model_mode == "configured" and not settings.anomaly.default_model_path:
                raise HTTPException(422, "No configured default model. Choose Fit on this run explicitly or enable the frozen pilot.")
        # --- START MODIFICATION ---
        # MS-LLM-SOT: cascade request → settings → 4xx (no hardcode ollama)
        if payload.analysis_mode in {"adaptive", "frozen"} or payload.candidate_manifest_sha256:
            llm_provider, llm_provider_source, llm_model = "", "not_used", None
        else:
            try:
                llm_provider, llm_provider_source = resolve_llm_provider(
                    payload.llm_provider, settings=settings
                )
            except LLMProviderUnresolved as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            llm_model = resolve_llm_model(payload.llm_model, settings=settings)
        # --- END MODIFICATION ---

        prom_url = "" if payload.analysis_mode == "frozen" else resolve_prometheus_url() or ""
        loki_url = "" if payload.analysis_mode == "frozen" else resolve_loki_url() or ""

        req = _heavy("AnalysisRequest")(
            source=payload.source,
            prom_url=prom_url,
            loki_url=loki_url,
            lookback_hours=payload.lookback_hours,
            export_path=payload.export_path,
            clustering_mode=payload.clustering_mode,
            n_clusters=payload.n_clusters,
            llm_provider=llm_provider,
            llm_model=llm_model,
            skip_gatekeeper=payload.skip_gatekeeper,
            generate_scenarios=payload.generate_scenarios,
            model_path=(payload.model_path or "").strip() or None,
            fit_on_this_run=payload.live_model_mode == "fit",
            candidate_manifest_sha256=payload.candidate_manifest_sha256,
            analysis_mode=payload.analysis_mode,
            # MODIFIED: Guided Custom parity with legacy AdvisorView
            ingest_mode=payload.ingest_mode,
            custom_queries=payload.custom_queries,
            scope_namespace=payload.scope_namespace,
        )

        # --- START MODIFICATION ---
        # Progress breadcrumbs for web OUTPUT (poll /telemetry/analyze/progress)
        clear_progress()
        set_progress("Analyze started — preparing pipeline…", phase="start")

        def _on_progress(message: str) -> None:
            set_progress(message, phase="running")
            logger.info("telemetry.analyze: %s", message)

        try:
            # MODIFIED: Preserve compatibility with injected pipeline doubles
            # and older adapters while using progress events when supported.
            run_pipeline = _heavy("run_gui_analysis_pipeline")
            pipeline_params = inspect.signature(run_pipeline).parameters
            if "progress_cb" in pipeline_params or any(
                p.kind is inspect.Parameter.VAR_KEYWORD
                for p in pipeline_params.values()
            ):
                result = run_pipeline(req, progress_cb=_on_progress)
            else:
                result = run_pipeline(req)
        except (ValueError, FileNotFoundError) as exc:
            set_progress(f"Analyze failed (422): {exc}", phase="error")
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except MissingAPIKeyError as exc:
            set_progress(f"Analyze failed (API key): {exc}", phase="error")
            raise HTTPException(
                status_code=422,
                detail=str(exc),
            ) from exc
        except Exception as exc:
            set_progress(f"Analyze failed: {exc}", phase="error")
            raise HTTPException(
                status_code=500,
                detail=f"Telemetry analysis pipeline failed: {exc}",
            ) from exc

        # Honesty: audit executed provider only after successful pipeline build.
        if llm_provider_source != "not_used":
            orch._audit_emit(
                "llm_resolve",
                notes=(
                    f"llm_provider={llm_provider};"
                    f"llm_provider_source={llm_provider_source}"
                ),
                outcome="success",
            )
        elif payload.analysis_mode == "frozen":
            orch._audit_emit("model_selection", notes="mode=frozen;reason=OWNER_PILOT_REFERENCE", outcome="success")
        elif payload.analysis_mode == "adaptive":
            selection = result.candidate_details["selection"]
            orch._audit_emit(
                "model_selection",
                notes=(f"bundle={selection['bundle_id']};reason={selection['reason']};"
                       f"registry_sha256={selection['registry_sha256']}"),
                outcome="success",
            )
        else:
            orch._audit_emit("model_selection", notes=f"mode=selected;manifest_sha256={payload.candidate_manifest_sha256}", outcome="success")

        if result.report and result.report.generated_experiments:
            set_progress("Staging experiments into HITL queue…", phase="queue")
            orch.run_ai_experiment(result.report)

        # MODIFIED: persist report + return Step 3 review (Evidence/Triage/timeline)
        try:
            from chaosgen.advisor.report_store import save_report

            # MODIFIED: scoring alone has no completed Review report to persist.
            if result.report and payload.analysis_mode != "frozen":
                set_progress("Persisting advisor report…", phase="persist")
                save_report(result.report)
        except Exception:
            pass

        set_progress("Building Step 3 review payload…", phase="review")
        review = _heavy("build_review_payload")(result)
        set_progress("Analyze complete", phase="done")

        review_binding = {}
        if payload.analysis_mode == "frozen" and request is not None:
            review_binding["review_id"] = _remember_frozen_review(request, operator, result)
        return {
            **review_binding,
            "analyzed": True,
            "analysis_mode": payload.analysis_mode,
            "candidate_details": getattr(result, "candidate_details", {}),
            "metric_series": result.metric_series,
            "log_streams": result.log_streams,
            "anomalies_found": review["summary"]["anomalies_found"] if payload.analysis_mode == "frozen" else len(result.clusters),
            "generated_experiments_count": len(result.report.generated_experiments) if result.report else 0,
            "telemetry_quality": (
                result.telemetry_quality.model_dump(mode="json")
                if getattr(result, "telemetry_quality", None) is not None
                else {}
            ),
            "replaced_unapproved_count": dropped_count,
            "llm_provider": llm_provider,
            "llm_provider_source": llm_provider_source,
            "review": review,
        }
        # --- END MODIFICATION ---
