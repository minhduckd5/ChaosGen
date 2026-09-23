"""List optional IsolationForest joblib models for Telemetry analyze."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter

router = APIRouter(prefix="/v1", tags=["telemetry"])


@router.get(
    "/ml-models",
    summary="List optional ML model files for telemetry anomaly fit",
)
def list_ml_models() -> dict[str, Any]:
    models_dir = Path("models")
    items: list[dict[str, str]] = [{"label": "None (Dynamic Fit)", "path": ""}]
    if models_dir.is_dir():
        for f in sorted(models_dir.glob("*.joblib")):
            items.append({"label": f.name, "path": str(f.resolve())})
    return {"models": items}
