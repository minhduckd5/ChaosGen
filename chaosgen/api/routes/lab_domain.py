"""Opt-in offline diagnostics, isolated from live analysis and the Arm queue."""

from __future__ import annotations

from threading import Lock
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, model_validator

from chaosgen.api.deps import GatewaySecretDep, OperatorDep

router = APIRouter(prefix="/v1/telemetry/lab-domain", tags=["telemetry"])
_analysis_lock = Lock()


class OfflineDiagnosticRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    synthetic: bool = False
    advisor_preview: bool = False
    input_mode: Literal["features", "raw_bundle"] = "features"
    bundle_id: Literal["historical-v2-train-validation"] | None = None

    @model_validator(mode="after")
    def valid_scope(self):
        if self.input_mode == "raw_bundle":
            if self.bundle_id is None or self.synthetic or self.advisor_preview:
                raise ValueError(
                    "Raw parity requires the sealed bundle, no synthetic perturbation or Advisor"
                )
        elif self.bundle_id is not None:
            raise ValueError("Bundle ID is invalid for feature mode")
        return self


@router.post("/analyze")
def analyze(
    payload: OfflineDiagnosticRequest, operator: OperatorDep, _: GatewaySecretDep
):
    from chaosgen.ml.lab_domain_backend import analyze_validation

    if not _analysis_lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="Offline analysis already running")
    try:
        result = analyze_validation(
            synthetic=payload.synthetic,
            input_mode=payload.input_mode,
            bundle_id=payload.bundle_id,
        )
        result["operator"] = operator
        if payload.advisor_preview:
            result["advisor"] = advisor_preview(result)
        return result
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        _analysis_lock.release()


def advisor_preview(result):
    """Real gatekeeper/Describe, no compiler, live discovery or global history."""
    from chaosgen.advisor.pipeline import run_advisor_pipeline
    from chaosgen.config.llm_resolve import resolve_llm_model, resolve_llm_provider
    from chaosgen.config.settings import load_settings
    from chaosgen.schemas.scenarios import (
        AnomalyCluster,
        AnomalySeverity,
        AnomalySummary,
    )

    settings = load_settings()
    provider, source = resolve_llm_provider(None, settings=settings)
    model = resolve_llm_model(None, settings=settings)
    settings = settings.model_copy(deep=True)
    settings.llm_provider, settings.llm_model = provider, model
    settings.history.enabled = False
    clusters, summaries = [], []
    for cluster_id, anomaly in enumerate(result["anomalies"]):
        entity = anomaly["entity"]
        severity = AnomalySeverity(anomaly["severity"])
        features = anomaly["features"]
        stamps = anomaly["timestamps"]
        clusters.append(
            AnomalyCluster(
                cluster_id=cluster_id,
                severity=severity,
                affected_services=[entity],
                dominant_features=features,
                sample_count=len(stamps),
                sample_timestamps=stamps,
            )
        )
        summaries.append(
            AnomalySummary(
                service_name=entity,
                top_features=features,
                severity={"low": 0.25, "medium": 0.5, "high": 0.75, "critical": 1.0}[
                    severity.value
                ],
                time_window=f"{min(stamps)}..{max(stamps)} UTC epoch; offline validation; synthetic={result['synthetic']}; features are robust-scaled deviation proxies, NOT causal evidence or statistical z-scores",
                source_cluster_id=cluster_id,
            )
        )
    stamps = [row["timestamp"] for row in result["rows"]]
    lookback = max((max(stamps) - min(stamps)) / 3600, 1 / 60)
    report = run_advisor_pipeline(
        clusters,
        summaries,
        settings=settings,
        lookback_hours=lookback,
        skip_gatekeeper=False,
        generate_chaos=False,
        write_manifests=False,
    )
    return {
        "scope": "offline diagnostic preview; no REAL/CHRONIC or runnable claim",
        "provider": provider,
        "provider_source": source,
        "model": model,
        "report": report.model_dump(mode="json"),
        "compile_status": "NOT_RUN_OFFLINE_DIAGNOSTIC",
        "hitl_queue_modified": False,
        "limitation": "Existing backend severity heuristic is reused, not newly calibrated. Feature deviation proxies are not causal attribution. A synthetic hypothesis must not enter the real execution queue.",
    }
