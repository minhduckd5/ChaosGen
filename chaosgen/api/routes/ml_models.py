"""List optional IsolationForest joblib models for Telemetry analyze."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from chaosgen.config.settings import load_settings
from chaosgen.ml.model_registry import describe_ml_model, discover_ml_models

router = APIRouter(prefix="/v1", tags=["telemetry"])


@router.get(
    "/ml-models",
    summary="List optional ML model files for telemetry anomaly fit",
)
def list_ml_models() -> dict[str, Any]:
    # MODIFIED: model discovery is anchored to project/config paths so API
    # startup cwd cannot silently hide the registry.
    settings = load_settings()
    default_path = settings.anomaly.default_model_path
    models = discover_ml_models(extra_paths=[default_path] if default_path else [])
    return {
        "analysis_modes": ["selected", "adaptive"],
        "default_model_configured": bool(default_path),
        "models": [
            describe_ml_model(model, settings.features.layout) if model["path"] else model
            for model in models
        ],
    }
