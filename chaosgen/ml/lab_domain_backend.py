"""Pinned validation-only backend diagnostics; never fit or activate a model."""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from chaosgen.ml.lab_domain_transform import frozen_projection

ROOT = Path(__file__).resolve().parents[2]
MANIFEST_HASH = "527b58b50c1d6e603f061c19434b8b7c4e443c87a0ee42a91cddf6d682882c4c"
REPLAY_HASH = "e0d26fef82df165d963d75941ef541c906219b6fba32fa47567b242173d37efe"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verified_json(ref: dict) -> dict:
    path = Path(ref["path"])
    if digest(path) != ref["sha256"]:
        raise ValueError("Pinned artifact hash mismatch: " + path.name)
    return json.loads(path.read_text(encoding="utf-8"))


def load_candidate():
    fitted = verified_json(
        {
            "path": str(
                ROOT
                / "scratch/lab-domain-fit-A-20261008"
                / f"fitted-manifest-{MANIFEST_HASH}.json"
            ),
            "sha256": MANIFEST_HASH,
        }
    )
    for package, version in fitted["versions"].items():
        if package == "python":
            continue
        if importlib.metadata.version(package) != version:
            raise ValueError("Frozen dependency mismatch: " + package)
    spec = verified_json(fitted["prefit_spec"])
    scalers = verified_json(fitted["scalers"])["entries"]
    thresholds = verified_json(fitted["thresholds"])["groups"]
    models = {}
    for group, ref in fitted["models"].items():
        if digest(Path(ref["path"])) != ref["sha256"]:
            raise ValueError("Frozen model hash mismatch")
        model = joblib.load(ref["path"])
        if (
            model["columns"] != spec["groups"][group]["ml_columns"]
            or model["scaler_sha256"] != fitted["scalers"]["sha256"]
        ):
            raise ValueError("Frozen model projection binding mismatch")
        models[group] = model
    return spec, scalers, thresholds, models


def validation_features() -> pd.DataFrame:
    folder = ROOT / "scratch/shared-v2-replay-20261009/final"
    report = verified_json({"path": str(folder / "report.json"), "sha256": REPLAY_HASH})
    if report["status"] != "pass":
        raise ValueError("Golden replay has not passed")
    expected = next(
        x["sha256"]
        for x in report["verified_outputs"]
        if x["name"] == "validation-features.parquet"
    )
    path = folder / "validation-features.parquet"
    if digest(path) != expected:
        raise ValueError("Pinned validation feature hash mismatch")
    return pd.read_parquet(path)


def score_frame(frame, spec, scalers, thresholds, models):
    """Keep every input row; missing/unknown UID abstains without fallback."""
    all_rows, golden_scores = [], []
    with threadpool_limits(limits=1):
        for name, group in spec["groups"].items():
            eligible = frame[frame.entity.isin(group["entities"])].copy()
            known = eligible.apply(
                lambda row: (
                    json.dumps(
                        [
                            str(row[k])
                            for k in ("cluster_fingerprint", "namespace", "entity_uid")
                        ],
                        separators=(",", ":"),
                    )
                    in scalers
                ),
                axis=1,
            )
            valid = np.isfinite(
                eligible[group["required_input_columns"]].to_numpy(dtype=float)
            ).all(axis=1)
            valid &= (
                ~eligible[group["required_missing_masks"]]
                .astype(bool)
                .any(axis=1)
                .to_numpy()
            )
            scoreable = eligible[known & valid]
            if not scoreable.empty:
                matrix, meta = frozen_projection(scoreable, group, scalers)
                meta["group"] = name
                meta["score"] = -models[name]["IsolationForest"].score_samples(matrix)
                meta["positive"] = meta.score > thresholds[name]["value"]
                meta["context_cluster"] = (
                    models[name]["KMeans"].predict(matrix)
                    if models[name]["KMeans"] is not None
                    else -1
                )
                golden_scores.append(meta)
            else:
                meta = pd.DataFrame(
                    columns=[
                        "entity",
                        "entity_uid",
                        "segment_id",
                        "timestamp",
                        "score",
                        "positive",
                    ]
                )
            rows = eligible[["entity", "entity_uid", "segment_id", "timestamp"]].merge(
                meta.drop(columns=["group", "context_cluster"], errors="ignore"),
                how="left",
                on=["entity", "entity_uid", "segment_id", "timestamp"],
                validate="one_to_one",
            )
            rows["group"] = name
            rows["threshold"] = thresholds[name]["value"]
            rows["status"] = np.where(
                rows.score.isna(),
                "INCONCLUSIVE_TELEMETRY_GAP",
                np.where(rows.positive == True, "positive", "negative"),
            )
            rows["reason"] = np.where(
                rows.score.isna(),
                "required_input_missing_or_unknown_deployment_uid",
                "frozen_score",
            )
            all_rows.append(rows)
    return pd.concat(all_rows, ignore_index=True), pd.concat(
        golden_scores, ignore_index=True
    ) if golden_scores else pd.DataFrame()


def analyze_validation(*, synthetic=False, input_mode="features", bundle_id=None):
    if input_mode not in ("features", "raw_bundle"):
        raise ValueError("Unsupported offline input mode")
    if input_mode == "features" and bundle_id is not None:
        raise ValueError("Bundle ID is only valid for cached raw mode")
    if input_mode == "raw_bundle" and (
        synthetic or bundle_id != "historical-v2-train-validation"
    ):
        raise ValueError("Only the fixed non-synthetic raw bundle is admitted")
    spec, scalers, thresholds, models = load_candidate()
    raw_proof = None
    if input_mode == "raw_bundle":
        from chaosgen.ml.lab_domain_cached_raw import rebuild_validation

        report = verified_json(
            {
                "path": str(
                    ROOT / "scratch/shared-v2-replay-20261009/final/report.json"
                ),
                "sha256": REPLAY_HASH,
            }
        )
        if report.get("status") != "pass":
            raise ValueError("Golden raw replay has not passed")
        fitted = verified_json(
            {
                "path": str(
                    ROOT
                    / "scratch/lab-domain-fit-A-20261008"
                    / f"fitted-manifest-{MANIFEST_HASH}.json"
                ),
                "sha256": MANIFEST_HASH,
            }
        )
        frame, raw_proof = rebuild_validation(ROOT, report, fitted)
    else:
        frame = validation_features()
    if synthetic:
        # Preregistered diagnostic only; feature-level perturbation, no raw claim.
        chosen = (frame.entity == "frontend") & (
            frame.segment_id == min(frame.segment_id.unique())
        )
        for column in ("cpu__mean", "cpu__std", "cpu__roc", "cpu__p95"):
            frame.loc[chosen, column] *= 5.0
    rows, scores = score_frame(frame, spec, scalers, thresholds, models)
    if not synthetic:
        path = ROOT / "scratch/lab-domain-fit-A-20261008/validation-scores.parquet"
        if (
            digest(path)
            != "9e16527e51375a3791c0585c2bec3a54f46a5f129d6215d029f404569990f966"
        ):
            raise ValueError("Reference validation scores changed")
        pd.testing.assert_frame_equal(scores, pd.read_parquet(path), check_exact=True)
    summary = []
    for (group, entity), part in rows.groupby(["group", "entity"], sort=True):
        n = int(part.score.notna().sum())
        positives = int((part.status == "positive").sum())
        summary.append(
            {
                "group": group,
                "entity": entity,
                "eligible": len(part),
                "scoreable": n,
                "positive": positives,
                "positive_fraction": positives / n if n else None,
            }
        )
    from chaosgen.ml.anomaly_detector import AnomalyDetector

    anomalies = []
    for entity, part in rows[rows.status == "positive"].groupby("entity", sort=True):
        name = part.iloc[0]["group"]
        group = spec["groups"][name]
        selected = frame.merge(
            part[["entity", "entity_uid", "segment_id", "timestamp"]],
            on=["entity", "entity_uid", "segment_id", "timestamp"],
            validate="one_to_one",
        )
        matrix, _ = frozen_projection(selected, group, scalers)
        decision_mean = -float(part.score.mean()) - float(
            models[name]["IsolationForest"].offset_
        )
        anomalies.append(
            {
                "entity": entity,
                "severity": AnomalyDetector._score_to_severity(decision_mean).value,
                "severity_source": "existing backend decision_function severity heuristic; not calibrated lab-domain severity",
                "features": AnomalyDetector._top_deviating_features(
                    matrix, group["ml_columns"], top_n=3
                ),
                "feature_semantics": "mean absolute train-frozen robust-scaled deviation proxy, not causal attribution or statistical z-score",
                "timestamps": part.timestamp.tolist(),
            }
        )
    if raw_proof is not None:
        # Recheck source and frozen artifacts after both reconstruction and
        # scoring. This detects drift; it does not claim OS-level file locking.
        refs = [
            fitted["prefit_spec"],
            fitted["scalers"],
            fitted["thresholds"],
            *fitted["models"].values(),
        ]
        hashes = {
            **raw_proof.pop("verified_source_hashes"),
            **{ref["path"]: ref["sha256"] for ref in refs},
            str(
                ROOT / "scratch/shared-v2-replay-20261009/final/report.json"
            ): REPLAY_HASH,
            str(
                ROOT
                / "scratch/lab-domain-fit-A-20261008"
                / f"fitted-manifest-{MANIFEST_HASH}.json"
            ): MANIFEST_HASH,
            str(
                ROOT / "scratch/lab-domain-fit-A-20261008/validation-scores.parquet"
            ): "9e16527e51375a3791c0585c2bec3a54f46a5f129d6215d029f404569990f966",
        }
        for name, expected in hashes.items():
            if digest(Path(name)) != expected:
                raise ValueError("Pinned source or model changed during raw scoring")
        raw_proof["artifacts_rechecked_after_scoring"] = True
    return {
        "scope": "synthetic feature diagnostic, not recall"
        if synthetic
        else "validation calibration parity, not out-of-sample performance",
        "model": "lab-domain, not certified",
        "manifest_sha256": MANIFEST_HASH,
        "parity": "not_applicable_synthetic" if synthetic else "exact",
        "summary": summary,
        "anomalies": anomalies,
        "rows": json.loads(rows.to_json(orient="records")),
        "synthetic": synthetic,
        "runtime_default_changed": False,
        "execution_authorized": False,
        "input_mode": input_mode,
        "raw_proof": raw_proof,
    }
