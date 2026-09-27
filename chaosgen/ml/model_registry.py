"""Stable discovery of optional persisted anomaly models."""

from __future__ import annotations

from collections.abc import Iterable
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
