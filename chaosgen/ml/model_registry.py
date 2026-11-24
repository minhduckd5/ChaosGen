"""Stable discovery of optional persisted anomaly models."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
import hashlib
import json
from pathlib import Path

from chaosgen.config.paths import CONFIG_DIR

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def model_search_roots(*, extra_paths: Iterable[str | Path] = ()) -> list[Path]:
    """Return deterministic model roots independent of the process working directory."""

    candidates = [PROJECT_ROOT / "models", CONFIG_DIR / "models", Path.cwd() / "models"]
    candidates.extend(Path(value).expanduser() for value in extra_paths if value)
    roots: list[Path] = []
    seen: set[str] = set()
    for candidate in candidates:
        resolved = candidate.resolve()
        key = str(resolved).casefold()
        if key not in seen:
            seen.add(key)
            roots.append(resolved)
    return roots


def discover_ml_models(*, extra_paths: Iterable[str | Path] = ()) -> list[dict[str, str]]:
    """List every joblib model under known roots, including named subdirectories."""

    items: list[dict[str, str]] = [{"label": "None (Dynamic Fit)", "path": ""}]
    seen: set[str] = set()
    for root in model_search_roots(extra_paths=extra_paths):
        files = [root] if root.is_file() else sorted(root.rglob("*.joblib")) if root.is_dir() else []
        for model in files:
            if model.suffix.lower() != ".joblib" or not model.is_file():
                continue
            resolved = model.resolve()
            key = str(resolved).casefold()
            if key in seen:
                continue
            seen.add(key)
            try:
                label = str(resolved.relative_to(root))
            except ValueError:
                label = resolved.name
            items.append({"label": label, "path": str(resolved)})
    return items


def describe_ml_model(model: dict[str, str], layout: str) -> dict[str, str]:
    """Classify an explicit local manifest without loading the estimator."""
    from chaosgen.ml.feature_engineering import ENTITY_FEATURE_SEMANTICS_VERSION

    artifact = Path(model["path"])
    sidecar = artifact.with_suffix(".manifest.json")
    reason = "No reviewed live model manifest"
    try:
        if sidecar.is_file() and not sidecar.is_symlink():
            with sidecar.open("rb") as stream:
                payload = stream.read(65537)
            metadata = json.loads(payload) if len(payload) <= 65536 else None
            if isinstance(metadata, dict) and metadata.get("schema") == "chaosgen-live-model/1":
                reason = "Unreviewed provenance or incompatible feature contract"
                if (
                    metadata.get("owner_reviewed") is True
                    and isinstance(metadata.get("training_source"), str)
                    and metadata["training_source"].strip()
                    and metadata.get("feature_layout") == layout
                    and metadata.get("feature_semantics_version") == ENTITY_FEATURE_SEMANTICS_VERSION
                ):
                    start = datetime.fromisoformat(metadata["fit_start"])
                    end = datetime.fromisoformat(metadata["fit_end"])
                    if start.tzinfo is not None and end.tzinfo is not None and start < end:
                        reason = "Artifact hash does not match its manifest"
                        with artifact.open("rb") as stream:
                            digest = hashlib.sha256()
                            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                                digest.update(chunk)
                        if digest.hexdigest() == metadata.get("artifact_sha256"):
                            return {**model, "group": "candidate", "reason": "Reviewed live feature metadata"}
            else:
                reason = "Unsupported live model manifest"
    except (OSError, ValueError, TypeError, KeyError):
        reason = "Unreadable or incomplete live model manifest"
    return {**model, "group": "research", "reason": reason}
