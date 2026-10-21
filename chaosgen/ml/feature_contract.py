"""Canonical numeric feature boundaries; no I/O, fitting or imputation."""

from __future__ import annotations

from dataclasses import dataclass
import json

import numpy as np
import pandas as pd


SIGNALS = ("cpu", "memory", "disk", "network", "latency", "errors", "request_rate",
           "saturation", "availability", "log_volume", "log_error_rate")
STATS = ("mean", "std", "roc", "p95")
VALUE_COLUMNS = tuple(f"{signal}__{stat}" for signal in SIGNALS for stat in STATS)
FEATURE_COLUMNS = VALUE_COLUMNS + tuple(f"{name}__missing" for name in VALUE_COLUMNS)


class FeatureQualityError(ValueError):
    """An input cannot be scored; it is UNKNOWN, never a healthy zero."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(f"UNKNOWN feature quality: {reason}")


@dataclass(frozen=True)
class FeatureContract:
    """Window semantics are part of compatibility, independently of columns."""

    cadence_seconds: int = 60
    window_samples: int = 6
    minimum_samples: int = 3
    reset_on_missing: bool = False

    def __post_init__(self):
        values = (self.cadence_seconds, self.window_samples, self.minimum_samples)
        if any(type(value) is not int for value in values):
            raise ValueError("Integer feature support required")
        if self.cadence_seconds <= 0 or not 2 <= self.minimum_samples <= self.window_samples:
            raise ValueError("Invalid feature window support")
        if type(self.reset_on_missing) is not bool:
            raise ValueError("Explicit gap policy required")

    def as_dict(self) -> dict:
        return {"version": "canonical-entity/1", "columns": list(FEATURE_COLUMNS),
                "cadence_seconds": self.cadence_seconds, "window_samples": self.window_samples,
                "minimum_samples": self.minimum_samples, "std_ddof": 0,
                "reset_on_missing": self.reset_on_missing,
                "roc": "one-bin difference", "missing": "NaN with explicit binary mask"}


LAB_FEATURE_CONTRACT = FeatureContract()


def scoped_entity_key(*, source: str, namespace: str | None, kind: str, name: str) -> str:
    if not source or not kind or not name:
        raise ValueError("Source, entity kind and name required")
    return json.dumps({"cluster": source, "namespace": namespace, "kind": kind,
                       "name": name}, sort_keys=True)


def rolling_feature_frame(raw: pd.DataFrame, contract: FeatureContract = LAB_FEATURE_CONTRACT) -> pd.DataFrame:
    """The frozen six-bin arithmetic; missing samples never become zero."""
    if not raw.index.is_unique or not raw.index.is_monotonic_increasing:
        raise FeatureQualityError("unique chronological raw bins required")
    if isinstance(raw.index, pd.DatetimeIndex) and raw.index.hasnans:
        raise FeatureQualityError("missing timestamp")
    ticks = raw.index.as_unit("ns").asi8 / 1e9 if isinstance(raw.index, pd.DatetimeIndex) else np.asarray(raw.index, dtype=float)
    if not np.isfinite(ticks).all():
        raise FeatureQualityError("nonfinite timestamps")
    if len(raw) > 1 and not np.allclose(np.diff(ticks), contract.cadence_seconds, rtol=0, atol=0.001):
        raise FeatureQualityError("rolling history cannot bridge a gap")
    if set(raw.columns) != set(SIGNALS):
        raise ValueError("Explicit canonical signals required; use NaN for unobserved signals")
    numeric = raw.astype(float).replace([np.inf, -np.inf], np.nan)
    columns = {}
    for signal in SIGNALS:
        values = numeric[signal]
        parts = (part for _, part in values.groupby(values.isna().cumsum())) if contract.reset_on_missing else [values]
        stats = {stat: pd.Series(np.nan, index=values.index, dtype=float) for stat in STATS}
        for part in parts:
            roll = part.rolling(contract.window_samples, min_periods=contract.minimum_samples)
            for stat, result in {"mean": roll.mean(), "std": roll.std(ddof=0),
                                 "roc": part.diff().where(roll.count() >= contract.minimum_samples),
                                 "p95": roll.quantile(0.95)}.items():
                stats[stat].loc[part.index] = result
        columns.update({f"{signal}__{stat}": stats[stat] for stat in STATS})
    frame = pd.DataFrame(columns).reindex(columns=VALUE_COLUMNS)
    masks = frame.isna().astype(float)
    masks.columns = [f"{column}__missing" for column in masks]
    return pd.concat([frame, masks], axis=1).reindex(columns=FEATURE_COLUMNS)


def adapt_entity_index(frame: pd.DataFrame, *, target: str) -> pd.DataFrame:
    """Rename the entity/service level without changing scoped keys or values."""
    if target not in {"entity", "service"}:
        raise ValueError("Target index must be entity or service")
    if tuple(frame.columns) != FEATURE_COLUMNS:
        raise ValueError("Exact 88-column canonical feature contract required")
    names = list(frame.index.names)
    source = "entity" if "entity" in names else "service"
    if not isinstance(frame.index, pd.MultiIndex) or names != ["timestamp", source]:
        raise ValueError("Expected (timestamp, entity/service) index")
    if not frame.index.is_unique or frame.index.get_level_values(source).isna().any():
        raise FeatureQualityError("duplicate or missing entity identity")
    if frame.index.get_level_values("timestamp").hasnans:
        raise FeatureQualityError("missing timestamp")
    for key in frame.index.get_level_values(source).unique():
        try:
            scope = json.loads(key)
        except (TypeError, ValueError) as exc:
            raise FeatureQualityError("source-scoped entity identity required") from exc
        if not isinstance(scope, dict) or set(scope) != {"cluster", "namespace", "kind", "name"}:
            raise FeatureQualityError("source-scoped entity identity required")
        if not all(isinstance(scope[k], str) and scope[k] for k in ("cluster", "kind", "name")):
            raise FeatureQualityError("incomplete entity identity")
    result = frame.copy()
    result.index = result.index.set_names(["timestamp", target])
    return result


def project_required_features(frame: pd.DataFrame, required: tuple[str, ...]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return scoreable values and a quality outcome for every input row."""
    if tuple(frame.columns) != FEATURE_COLUMNS or not required or len(set(required)) != len(required):
        raise ValueError("Canonical frame and unique required value columns needed")
    if set(required) - set(VALUE_COLUMNS):
        raise ValueError("Only value columns may be model predictors; masks are quality metadata")
    values = frame[list(required)].astype(float)
    masks = frame[[f"{column}__missing" for column in required]].to_numpy(dtype=float)
    if not np.isin(masks, [0.0, 1.0]).all():
        raise FeatureQualityError("invalid missingness mask")
    valid = np.isfinite(values.to_numpy()).all(axis=1) & (masks == 0).all(axis=1)
    quality = pd.DataFrame({"status": np.where(valid, "SCOREABLE", "UNKNOWN"),
                            "reason": np.where(valid, "required support present", "missing or malformed required input")},
                           index=frame.index)
    projected = values.loc[valid].copy()
    if "feature_contract" in frame.attrs:
        contract = dict(frame.attrs["feature_contract"])
        contract["projection"] = list(required)
        contract["units"] = {name: unit for name, unit in contract.get("units", {}).items()
                             if name in {column.split("__")[0] for column in required}}
        projected.attrs["feature_contract"] = contract
    return projected, quality
