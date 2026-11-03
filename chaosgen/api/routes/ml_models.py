"""List optional IsolationForest joblib models for Telemetry analyze."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from chaosgen.config.settings import load_settings
from chaosgen.ml.model_registry import discover_ml_models

router = APIRouter(prefix="/v1", tags=["telemetry"])


@router.get(
    "/ml-models",
    summary="List optional ML model files for telemetry anomaly fit",
)
def list_ml_models() -> dict[str, Any]:
    # MODIFIED: model discovery is anchored to project/config paths so API
    # startup cwd cannot silently hide the registry.
    default_path = load_settings().anomaly.default_model_path
    return {
        "analysis_modes": ["selected", "adaptive"],
        "models": discover_ml_models(
            extra_paths=[default_path] if default_path else []
        )
    }
