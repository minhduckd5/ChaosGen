"""Explicit offline comparison operations; never called by Analyze inference.

Inputs are reviewed numeric adapter results and predeclared labeled portions.
No data discovery, model loading, network, pickle or production integration.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import importlib.metadata
import json
import math
import platform

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

from chaosgen.evaluation.corpus_contract import Window
from chaosgen.evaluation.public_metric_adapters import AdapterResult
from chaosgen.evaluation.public_split_contract import (
    AcquisitionAssignment, validate_application_splits,
)
from chaosgen.ml.feature_contract import VALUE_COLUMNS
from chaosgen.evaluation.local_numeric import NATIVE_VALUE_COLUMNS, LocalNumericResult

DESIGN_ID = "adaptive-comparison/2-20261021"
PURGE = 420


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


@dataclass(frozen=True)
class Profile:
    name: str
    columns: tuple[str, ...]
    physical_floors: tuple[float, ...] = ()
    lane: str = "verified_physical"
    local_scope: str | None = None

    def __post_init__(self):
        native = self.lane == "local_only_unknown"
        if (self.lane not in {"verified_physical", "local_only_unknown"}
                or not self.name or not self.columns or len(set(self.columns)) != len(self.columns)
                or set(self.columns) - set(NATIVE_VALUE_COLUMNS if native else VALUE_COLUMNS)
                or (native and (not isinstance(self.local_scope, str) or not self.local_scope
                                or len(self.local_scope) > 128 or self.physical_floors))
                or (not native and (self.local_scope is not None
                    or len(self.physical_floors) != len(self.columns)
                    or not all(math.isfinite(v) and v > 0 for v in self.physical_floors)))):
            raise ValueError("Explicit numeric profile and positive physical floors required")


@dataclass(frozen=True)
class Portion:
    purpose: str
    window: Window
    evidence: str
    episode: str | None = None
    onset_seconds: float | None = None
    followup_end_seconds: float | None = None
    prior_fault_dependency_overlap: bool = False

    @property
    def onset(self):
        return self.window.start if self.onset_seconds is None else self.onset_seconds

    @property
    def followup_end(self):
        return self.window.end if self.followup_end_seconds is None else self.followup_end_seconds


@dataclass
class Acquisition:
    result: AdapterResult | LocalNumericResult
    content_sha256: str
    role: str
    portions: tuple[Portion, ...]
    review_evidence: str
    independence_group: str
    healthy_support: tuple[Window, ...] = ()

    @property
    def scope(self):
        return self.result.report["scope"]

    @property
    def key(self):
        return json.dumps([self.scope[k] for k in ("source", "application", "run")], separators=(",", ":"))


@dataclass(frozen=True)
class Recipe:
    mode: str = "earlier_history"
    seed: int = 42
    max_rows: int = 100000
    minimum_fit_rows: int = 12
    minimum_calibration_rows: int = 12

    def __post_init__(self):
        if (self.mode not in {"earlier_history", "retrospective"} or self.seed != 42
                or type(self.max_rows) is not int or not 1 <= self.max_rows <= 100000
                or any(type(v) is not int or v < 12 for v in
                       (self.minimum_fit_rows, self.minimum_calibration_rows))):
            raise ValueError("Invalid predeclared benchmark recipe")


def _validate(acquisitions: tuple[Acquisition, ...], profile: Profile, recipe: Recipe):
    if not acquisitions or len(acquisitions) > 256:
        raise ValueError("One to 256 explicitly declared acquisitions required")
    if (sum(len(a.result.features) for a in acquisitions) > 250000
            or sum(len(a.result.features) for a in acquisitions) * len(profile.columns) > 4000000):
        raise ValueError("Global benchmark row/cell budget exceeded")
    assignments, keys, hashes, groups = [], set(), set(), {}
    contract = None
    for acq in acquisitions:
        s = acq.scope
        native = profile.lane == "local_only_unknown"
        if native:
            if (not isinstance(acq.result, LocalNumericResult) or acq.role != "final_target"
                    or s["source"] != "eadro" or s["application"] != "train_ticket"
                    or acq.result.report.get("local_scope") != profile.local_scope
                    or any(p.purpose.startswith("source_") for p in acq.portions)):
                raise ValueError("Local-only unknown units forbid shared training and cross-domain use")
        elif isinstance(acq.result, LocalNumericResult):
            raise ValueError("Unknown native units cannot enter a verified physical profile")
        if (not acq.review_evidence or not acq.independence_group or acq.key in keys
                or acq.content_sha256 in hashes or len(acq.result.features) > 100000
                or not acq.portions or len(acq.portions) > 256 or len(acq.healthy_support) > 256):
            raise ValueError("Unique bounded reviewed acquisitions required; duplicate copies excluded")
        keys.add(acq.key)
        hashes.add(acq.content_sha256)
        group = groups.setdefault(acq.independence_group, acq.key)
        if group != acq.key:
            raise ValueError("Acquisition aliases must be collapsed before comparison")
        assignments.append(AcquisitionAssignment(s["application"], s["source"], s["run"],
                                                  acq.content_sha256, acq.role))
        expected_role = ("source_train" if s["application"] == "online_boutique" else
                         "development" if s["application"] == "sock_shop" else "final_target")
        if acq.role != expected_role:
            raise ValueError("Application role differs from frozen comparison design")
        frame = acq.result.features
        if (frame.index.names != ["timestamp", "entity"] or not frame.index.is_unique
                or not frame.index.is_monotonic_increasing):
            raise ValueError("Unique chronological source-scoped canonical frame required")
        ticks = frame.index.get_level_values("timestamp")
        if not isinstance(ticks, pd.DatetimeIndex) or ticks.tz is None or ticks.hasnans:
            raise ValueError("UTC-aware bin timestamps required")
        seconds = ticks.as_unit("ns").asi8 / 1e9
        if (not np.isfinite(seconds).all() or (seconds % 60 != 0).any()
                or (seconds < s["start"]).any() or (seconds >= s["end"]).any()):
            raise ValueError("Frame outside declared 60-second acquisition grid")
        # Identity must match the adapter's exact acquisition scope.
        expected_cluster = json.dumps([s[k] for k in ("source", "application", "run")], separators=(",", ":"))
        for identity in frame.index.get_level_values("entity").unique():
            parsed = json.loads(identity)
            if (set(parsed) != {"cluster", "namespace", "kind", "name"}
                    or parsed["cluster"] != expected_cluster or not parsed["name"]):
                raise ValueError("Entity identity does not belong to acquisition")
        projected, _ = acq.result.project(profile.columns)
        current = projected.attrs.get("feature_contract")
        if (not current or current.get("window_samples") != 6
                or current.get("minimum_samples") != 3 or current.get("cadence_seconds") != 60
                or not current.get("reset_on_missing")
                or set(current.get("signal_semantics", {})) != {
                    c.rsplit("__", 1)[0] if native else c.split("__")[0] for c in profile.columns}
                or (native and (current.get("lane") != profile.lane
                                or current.get("local_scope") != profile.local_scope))):
            raise ValueError("Reviewed six-bin semantic contract required")
        if contract is not None and current != contract:
            raise ValueError("Incompatible feature semantics across acquisitions")
        contract = current
        allowed = {"source_fit", "source_calibration"} if acq.role == "source_train" else (
            {"healthy", "fault", "target_fit", "target_calibration"}
            if acq.role == "final_target" else {"healthy", "fault"})
        portions = sorted(acq.portions, key=lambda p: p.window.start)
        for healthy in acq.healthy_support:
            if (healthy.start < s["start"] or healthy.end > s["end"]
                    or any(healthy.overlaps(Window(p.onset, p.followup_end))
                           for p in portions if p.purpose == "fault")):
                raise ValueError("Healthy support must be in scope and exclude documented faults")
        for i, part in enumerate(portions):
            if (part.purpose not in allowed or not part.evidence
                    or part.window.start < s["start"] or part.window.end > s["end"]
                    or part.window.start % 60 or part.window.end % 60
                    or (part.purpose == "fault") != bool(part.episode)):
                raise ValueError("Explicit aligned in-scope labels and role-compatible portions required")
            if part.purpose == "fault":
                observed_start = acq.result.report.get("observation_start_seconds", s["start"])
                observed_end = acq.result.report.get("observation_end_seconds", s["end"])
                if (not math.isfinite(part.onset) or not math.isfinite(part.followup_end)
                        or not observed_start <= part.onset < part.followup_end <= observed_end
                        or math.ceil(part.onset / 60) * 60 != part.window.start
                        or part.window.end > part.followup_end
                        or part.window.end != math.floor(part.followup_end / 60) * 60):
                    raise ValueError("Exact onset/follow-up must bind aligned fully post-onset bins")
            elif part.onset_seconds is not None or part.followup_end_seconds is not None:
                raise ValueError("Onset/censor metadata applies only to fault evaluation")
            if i and portions[i - 1].window.overlaps(part.window):
                raise ValueError("Labeled portions overlap")
            if part.purpose != "fault":
                needed_start = (part.window.start - PURGE if part.purpose != "healthy"
                                else part.window.start)
                if not any(w.start <= needed_start and w.end >= part.window.end for w in acq.healthy_support):
                    raise ValueError("Verified healthy support must include rolling dependencies")
            if part.purpose not in {"healthy", "fault"}:
                if part.window.start < s["start"] + PURGE:
                    raise ValueError("Fitting/calibration requires acquisition warm-up")
                for other in portions:
                    if other is part:
                        continue
                    other_start = other.onset if other.purpose == "fault" else other.window.start
                    other_end = other.followup_end if other.purpose == "fault" else other.window.end
                    distance = max(other_start - part.window.end, part.window.start - other_end)
                    if distance < PURGE:
                        raise ValueError("Same-acquisition portions require 420-second purge")
        if s["application"] == "open5gs" and any(p.purpose.startswith("target_") for p in portions):
            raise ValueError("Open5GS is predeclared transfer only")
    split = validate_application_splits(tuple(assignments))
    for application in ("train_ticket", "social_network"):
        selected = {purpose: [(a, p) for a in acquisitions if a.scope["application"] == application
                              for p in a.portions if p.purpose == purpose]
                    for purpose in ("target_fit", "target_calibration")}
        if any(len(items) > 1 for items in selected.values()):
            raise ValueError("Predeclare one target fit and one calibration acquisition/portion")
        for purpose, items in selected.items():
            duration = 900 if application == "social_network" else (1800 if purpose == "target_fit" else 3600)
            if items and items[0][1].window.end - items[0][1].window.start != duration:
                raise ValueError("Target portion differs from predeclared duration")
        if application == "social_network" and all(selected.values()):
            if selected["target_fit"][0][0].key == selected["target_calibration"][0][0].key:
                raise ValueError("SocialNetwork fitting and calibration require separate acquisitions")
        if application == "train_ticket" and all(selected.values()):
            fit_acq, fit_part = selected["target_fit"][0]
            cal_acq, cal_part = selected["target_calibration"][0]
            if fit_acq.key == cal_acq.key and cal_part.window.start - fit_part.window.end < PURGE:
                raise ValueError("TrainTicket calibration must follow fitting with a purge")
    # Chronology is checked against each target evaluation run, across sources.
    for acq in acquisitions:
        if acq.role != "final_target":
            continue
        adaptation = [(a, p) for a in acquisitions if a.scope["application"] == acq.scope["application"]
                      for p in a.portions if p.purpose.startswith("target_")]
        for evaluation in (p for p in acq.portions if p.purpose in {"healthy", "fault"}):
            for history_acq, part in adaptation:
                if part.window.end > (evaluation.onset if evaluation.purpose == "fault" else evaluation.window.start):
                    if history_acq.key == acq.key:
                        raise ValueError("Later healthy support must be a separate independent acquisition")
                    if recipe.mode == "earlier_history":
                        raise ValueError("Later healthy support requires explicit retrospective mode")
    return split, contract


def _part_rows(acq: Acquisition, part: Portion, profile: Profile):
    projected, quality = acq.result.project(profile.columns)
    # No portion may inherit a window containing a preceding fault/other split.
    start = part.window.start if part.purpose not in {"healthy", "fault"} else part.window.start + PURGE
    if part.purpose == "fault":
        # Fault observations need preceding telemetry; only alerts are restarted
        # at onset. Their inputs may include pre-fault healthy bins.
        start = part.window.start
    # Missing whole rows are explicit UNKNOWN, including one missing entity bin.
    grid = pd.to_datetime(np.arange(start, part.window.end, 60), unit="s", utc=True)
    entities = sorted(quality.index.get_level_values("entity").unique())
    index = pd.MultiIndex.from_product([grid, entities], names=["timestamp", "entity"])
    return projected.reindex(index), quality.reindex(index).fillna({"status": "UNKNOWN", "reason": "missing bin"})


def balanced_sample(frame: pd.DataFrame, maximum: int):
    """Deterministic equal round-robin allocation by source/run/entity group."""
    if type(maximum) is not int or not 1 <= maximum <= 100000:
        raise ValueError("Positive bounded sample size required")
    if frame.empty:
        return frame, 0
    chunks = [group.sort_index() for _, group in frame.groupby(level=["acquisition", "entity"], sort=True)]
    selected = []
    # Equal quotas with leftovers distributed in sorted group order. Within a
    # group take evenly spaced temporal positions, never anomaly-score sampling.
    remaining = min(maximum, len(frame))
    counts = [0] * len(chunks)
    while remaining:
        for i, chunk in enumerate(chunks):
            if counts[i] < len(chunk):
                counts[i] += 1
                remaining -= 1
                if not remaining:
                    break
    for chunk, count in zip(chunks, counts, strict=True):
        if count:
            selected.append(chunk.iloc[np.linspace(0, len(chunk) - 1, count, dtype=int)])
    sample = pd.concat(selected).sort_index()
    return sample, len(frame) - len(sample)


def _matrix(acquisitions, profile, purpose, application, recipe):
    frames, total = [], 0
    for acq in acquisitions:
        if application is not None and acq.scope["application"] != application:
            continue
        for part in acq.portions:
            if part.purpose != purpose:
                continue
            frame, _ = _part_rows(acq, part, profile)
            total += len(frame)
            frame = frame.dropna()
            if len(frame):
                frame = pd.concat({acq.key: frame}, names=["acquisition"])
                frames.append(frame)
    if not frames:
        return np.empty((0, len(profile.columns))), {"declared_rows": total, "valid_rows": 0,
                                                   "selected_rows": 0, "sampled_out": 0}
    all_rows = pd.concat(frames).sort_index()
    sample, excluded = balanced_sample(all_rows, recipe.max_rows)
    return sample.to_numpy(dtype=float), {"declared_rows": total, "valid_rows": len(all_rows),
                                         "selected_rows": len(sample), "sampled_out": excluded}


def calibrate(scores: np.ndarray, target: float = 0.02) -> dict:
    scores = np.asarray(scores, dtype=float)
    if scores.ndim != 1 or not len(scores) or not np.isfinite(scores).all() or target != 0.02:
        raise ValueError("Finite healthy scores and fixed 2% target required")
    # At most floor(n*alpha) exceedances, including tiny n and ties.
    threshold = float(np.sort(scores)[len(scores) - math.floor(len(scores) * target) - 1])
    return {"value": threshold, "comparison": "score > threshold", "target": target,
            "rows": len(scores), "exceedances": int((scores > threshold).sum()),
            "observed_exceedance": float((scores > threshold).mean()),
            "resolution": 1 / len(scores), "limited_support": len(scores) < 50}


@dataclass
class FittedDetector:
    kind: str
    center: np.ndarray
    denominator: np.ndarray
    estimator: IsolationForest | None
    identifier: str
    lane: str = "verified_physical"
    local_scope: str | None = None

    def scores(self, values, *, local_scope=None):
        if self.lane == "local_only_unknown" and local_scope != self.local_scope:
            raise ValueError("Local-native scoring requires its exact declared scope")
        values = np.asarray(values, dtype=float)
        if values.ndim != 2 or values.shape[1] != len(self.center) or not np.isfinite(values).all():
            raise ValueError("Finite compatible matrix required; no inference imputation")
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            normalized = (values - self.center) / self.denominator
        if not np.isfinite(normalized).all():
            raise ValueError("Nonfinite normalized values")
        scores = (-self.estimator.score_samples(normalized) if self.estimator is not None
                  else np.abs(normalized).max(axis=1))
        if not np.isfinite(scores).all():
            raise ValueError("Nonfinite detector score")
        return scores


def fit_detector(kind: str, matrix: np.ndarray, profile: Profile, recipe: Recipe) -> FittedDetector:
    """The only estimator fitting operation in this module; explicit benchmark use."""
    if (kind not in {"isolation_forest", "median_iqr"} or matrix.ndim != 2
            or matrix.shape[1] != len(profile.columns) or not np.isfinite(matrix).all()
            or len(matrix) < recipe.minimum_fit_rows):
        raise ValueError("Unsupported detector or insufficient healthy fit rows")
    center = np.median(matrix, axis=0)
    q25, q75 = np.quantile(matrix, [0.25, 0.75], axis=0)
    floors = (np.maximum(np.abs(matrix).max(axis=0) * 1e-9, 1e-12)
              if profile.lane == "local_only_unknown" else profile.physical_floors)
    denominator = np.maximum(q75 - q25, floors)
    estimator = None
    if kind == "isolation_forest":
        estimator = IsolationForest(n_estimators=256, max_samples=256,
                                    contamination="auto", n_jobs=1, random_state=recipe.seed)
        estimator.fit((matrix - center) / denominator)
    identifier = digest({"design": DESIGN_ID, "kind": kind, "profile": asdict(profile),
                         "recipe": asdict(recipe), "fit_matrix_sha256":
                         hashlib.sha256(np.asarray(matrix, dtype="<f8").tobytes()).hexdigest()})
    return FittedDetector(kind, center, denominator, estimator, identifier, profile.lane, profile.local_scope)


def _wilson(successes: int, total: int):
    if not total:
        return None
    z, p = 1.959963984540054, successes / total
    denominator = 1 + z * z / total
    center = (p + z * z / (2 * total)) / denominator
    half = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denominator
    return [max(0, center - half), min(1, center + half)]


def measure_bins(rows: list[dict], *, episode: str | None = None, onset: float | None = None,
                 end: float | None = None) -> dict:
    """Count confirmations at bin availability, resetting on gaps and abstentions."""
    if episode is not None and onset is not None:
        rows = [r for r in rows if r["bin_start"] >= math.ceil(onset / 60) * 60
                and (end is None or r["bin_start"] + 60 <= end)]
    groups = {}
    for row in rows:
        groups.setdefault(row["entity"], []).append(row)
    events = []
    for entity, series in sorted(groups.items()):
        previous, streak = None, 0
        for row in sorted(series, key=lambda r: r["bin_start"]):
            tick = row["bin_start"]
            if previous is None or tick - previous != 60:
                streak = 0
            streak = streak + 1 if row["exceeds"] is True else 0
            if streak == 2:
                events.append({"entity": entity, "confirmed_at": tick + 60})
            previous = tick
    valid = sum(row["exceeds"] is not None for row in rows)
    exceed = sum(row["exceeds"] is True for row in rows)
    result = {"rows": len(rows), "scoreable": valid, "unknown": len(rows) - valid,
              "coverage": valid / len(rows) if rows else None,
              "row_exceedances": exceed, "row_exceedance_rate": exceed / valid if valid else None,
              "events": events, "scoreable_entity_hours": valid / 60,
              "total_entity_hours": len(rows) / 60}
    if episode is None:
        result["false_events_per_scoreable_entity_hour"] = len(events) / (valid / 60) if valid else None
    else:
        result["episode"] = episode
        result["windows"] = {}
        for seconds in (300, 900):
            complete = onset is not None and end is not None and end >= onset + seconds
            hits = [event["confirmed_at"] - onset for event in events
                    if onset is not None and onset <= event["confirmed_at"] <= onset + seconds]
            result["windows"][str(seconds)] = {
                "status": "AVAILABLE" if complete else "UNAVAILABLE_INCOMPLETE_FOLLOWUP",
                "detected": bool(hits) if complete else None,
                "confirmation_delay_seconds": min(hits) if hits and complete else None}
    return result


def _evaluate(acq, profile, detector, threshold):
    runs = []
    for part in acq.portions:
        if part.purpose not in {"healthy", "fault"}:
            continue
        frame, quality = _part_rows(acq, part, profile)
        values = frame.to_numpy(dtype=float)
        valid = np.isfinite(values).all(axis=1) & quality.status.eq("SCOREABLE").to_numpy()
        scores = np.full(len(frame), np.nan)
        if valid.any():
            scores[valid] = detector.scores(values[valid], local_scope=profile.local_scope)
        rows = [{"entity": entity, "bin_start": timestamp.timestamp(),
                 "score": float(score) if math.isfinite(score) else None,
                 "exceeds": bool(score > threshold["value"]) if math.isfinite(score) else None}
                for (timestamp, entity), score in zip(frame.index, scores, strict=True)]
        metrics = measure_bins(rows, episode=part.episode, onset=part.onset, end=part.followup_end)
        # Complete temporal coverage is distinct from scoreability. Missing
        # feature rows cannot silently turn an incomplete episode into a miss.
        if part.episode:
            ticks = set(row["bin_start"] for row in rows)
            for seconds in (300, 900):
                expected = set(np.arange(part.window.start,
                                         math.floor((part.onset + seconds) / 60) * 60, 60))
                if not expected.issubset(ticks):
                    metrics["windows"][str(seconds)] = {
                        "status": "UNAVAILABLE_INCOMPLETE_FOLLOWUP", "detected": None,
                        "confirmation_delay_seconds": None}
        runs.append({"purpose": part.purpose, "label_evidence": part.evidence,
                     "exact_onset_seconds": part.onset if part.episode else None,
                     "followup_censor_seconds": part.followup_end if part.episode else None,
                     "prior_fault_dependency_overlap": part.prior_fault_dependency_overlap,
                     "window": asdict(part.window), "metrics": metrics, "rows": rows})
    return runs


def _run_uncertainty(runs):
    """Resample entire acquisitions, keeping their correlated episodes together."""
    summaries = []
    for run in runs:
        healthy = [p["metrics"] for p in run["portions"] if p["purpose"] == "healthy"]
        summary = {"events": sum(len(m["events"]) for m in healthy),
                   "hours": sum(m["scoreable_entity_hours"] for m in healthy)}
        for seconds in (300, 900):
            windows = [p["metrics"]["windows"][str(seconds)] for p in run["portions"]
                       if p["purpose"] == "fault"]
            available = [w for w in windows if w["status"] == "AVAILABLE"]
            summary[str(seconds)] = [sum(w["detected"] for w in available), len(available)]
        summaries.append(summary)
    result = {"method": "acquisition-cluster bootstrap, 1000 replicates, seed 42",
              "independent_acquisitions": len(summaries), "intervals": {}}
    for name in ("false_events_per_scoreable_entity_hour", "recall_300", "recall_900"):
        pairs = [(s["events"], s["hours"]) if name.startswith("false") else
                 tuple(s[name.split("_")[1]]) for s in summaries]
        usable = np.asarray([(numerator, denominator) for numerator, denominator in pairs
                             if denominator > 0], dtype=float)
        if len(usable) < 2:
            result["intervals"][name] = {"status": "UNAVAILABLE_FEWER_THAN_TWO_ACQUISITIONS"}
            continue
        rng = np.random.default_rng(42)
        samples = usable[rng.integers(0, len(usable), size=(1000, len(usable)))].sum(axis=1)
        result["intervals"][name] = {"status": "AVAILABLE", "acquisitions": len(usable),
            "percentile_95": np.quantile(samples[:, 0] / samples[:, 1], [0.025, 0.975]).tolist()}
    return result


def run_comparison(acquisitions: tuple[Acquisition, ...], profile: Profile,
                   recipe: Recipe = Recipe()) -> dict:
    """Run frozen A/B/C plus a statistical baseline on declared numeric portions.

    All split/semantic validation finishes before fitting or scoring. The return
    value contains no pickles and has no path to runtime model promotion.
    """
    split, contract = _validate(acquisitions, profile, recipe)
    declaration = {"design": DESIGN_ID, "profile": asdict(profile), "recipe": asdict(recipe),
                   "contract": contract, "acquisitions": [{"scope": a.scope, "sha256": a.content_sha256,
                       "canonical_frame_sha256": hashlib.sha256(
                           pd.util.hash_pandas_object(a.result.features, index=True).to_numpy().tobytes()).hexdigest(),
                       "role": a.role, "independence_group": a.independence_group,
                       "healthy_support": [asdict(w) for w in a.healthy_support],
                       "review_evidence": a.review_evidence, "portions": [asdict(p) for p in a.portions]}
                       for a in sorted(acquisitions, key=lambda a: a.key)]}
    result = {"schema": "adaptive-comparison-result/3", "declaration": declaration,
              "declaration_sha256": digest(declaration), "splits": split,
              "versions": {name: importlib.metadata.version(name) for name in ("numpy", "pandas", "scikit-learn")},
              "python": platform.python_version(), "results": [],
              "limitations": ["Stored-data comparison; no production or causal claim",
                              "Wilson intervals are descriptive; episodes in one run may be correlated"],
              "lane": profile.lane, "local_scope": profile.local_scope,
              "runtime_integration": False, "model_promotion": False}
    fit, fit_support = _matrix(acquisitions, profile, "source_fit", None, recipe)
    cal, cal_support = _matrix(acquisitions, profile, "source_calibration", None, recipe)
    targets = sorted({a.scope["application"] for a in acquisitions if a.role == "final_target"
                      and any(p.purpose in {"healthy", "fault"} for p in a.portions)})
    for kind in ("isolation_forest", "median_iqr"):
        shared = None
        source_threshold = None
        if (profile.lane != "local_only_unknown" and len(fit) >= recipe.minimum_fit_rows
                and len(cal) >= recipe.minimum_calibration_rows):
            shared = fit_detector(kind, fit, profile, recipe)
            source_threshold = calibrate(shared.scores(cal))
        for application in targets:
            target_fit, tf_support = _matrix(acquisitions, profile, "target_fit", application, recipe)
            target_cal, tc_support = _matrix(acquisitions, profile, "target_calibration", application, recipe)
            local = None
            evaluation_start = min(p.window.start for a in acquisitions
                if a.scope["application"] == application
                for p in a.portions if p.purpose in {"healthy", "fault"})
            later_support = any(p.window.end > evaluation_start for a in acquisitions
                if a.scope["application"] == application
                for p in a.portions if p.purpose.startswith("target_"))
            for experiment in ("A", "B", "C"):
                detector, threshold = shared, source_threshold
                reason = None
                if experiment == "C":
                    if len(target_fit) >= recipe.minimum_fit_rows and len(target_cal) >= recipe.minimum_calibration_rows:
                        local = fit_detector(kind, target_fit, profile, recipe)
                        detector, threshold = local, calibrate(local.scores(target_cal, local_scope=profile.local_scope))
                    else:
                        reason = "insufficient verified target fit/calibration support"
                elif experiment == "B":
                    if shared is not None and len(target_cal) >= recipe.minimum_calibration_rows:
                        threshold = calibrate(shared.scores(target_cal))
                    else:
                        reason = "insufficient shared or verified target calibration support"
                if application == "open5gs" and experiment != "A":
                    reason = "predeclared transfer-only target"
                if profile.lane == "local_only_unknown" and experiment != "C":
                    reason = "LOCAL_ONLY_UNKNOWN_UNITS: shared training, transfer A and calibration B prohibited"
                if detector is None or threshold is None:
                    reason = reason or "insufficient verified shared fit/calibration support"
                record = {"application": application, "detector": kind, "experiment": experiment,
                          "status": "UNAVAILABLE" if reason else "COMPLETE", "reason": reason,
                          "support": {"shared_fit": fit_support, "shared_calibration": cal_support,
                                      "target_fit": tf_support, "target_calibration": tc_support}}
                if not reason:
                    record.update({"model_id": detector.identifier, "threshold": threshold,
                                   "effective_max_samples": (int(detector.estimator.max_samples_)
                                       if detector.estimator is not None else None),
                                   "preprocessing": {"center": detector.center.tolist(),
                                                     "denominator": detector.denominator.tolist()},
                                   "chronology": recipe.mode,
                                   "history_label": ("separate healthy acquisition, not earlier history"
                                       if later_support and experiment != "A" else
                                       "earlier healthy history" if experiment != "A" else "no target adaptation"),
                                   "runs": []})
                    for acq in sorted(acquisitions, key=lambda a: a.key):
                        if acq.scope["application"] == application and acq.role == "final_target":
                            metrics = _evaluate(acq, profile, detector, threshold)
                            if metrics:
                                record["runs"].append({"acquisition": acq.key, "portions": metrics})
                    record["run_uncertainty"] = _run_uncertainty(record["runs"])
                    record["recall"] = {}
                    for seconds in (300, 900):
                        windows = [p["metrics"]["windows"][str(seconds)] for run in record["runs"]
                                   for p in run["portions"] if p["purpose"] == "fault"]
                        available = [w for w in windows if w["status"] == "AVAILABLE"]
                        detected = sum(w["detected"] for w in available)
                        record["recall"][str(seconds)] = {"eligible_episodes": len(available),
                            "unavailable_episodes": len(windows) - len(available), "detected": detected,
                            "value": detected / len(available) if available else None,
                            "wilson_95": _wilson(detected, len(available))}
                result["results"].append(record)
    return result
