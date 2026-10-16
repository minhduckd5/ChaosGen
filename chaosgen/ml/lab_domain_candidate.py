"""Frozen lab model adapter for already transformed, UID-bound evaluation rows.

Collection and the source-elapsed feature transform remain separate. This module
does not query telemetry, fit estimators, impute inputs, or authorize a fault.
"""

from __future__ import annotations

import hashlib
import io
import importlib.metadata
import json
import math
import platform
from pathlib import Path

import numpy as np
import pandas as pd

from chaosgen.ml.entity_corpus_features import FEATURE_COLUMNS
from chaosgen.ml.lab_domain_transform import frozen_projection


def _read(ref):
    payload = Path(ref["path"]).read_bytes()
    if hashlib.sha256(payload).hexdigest() != ref["sha256"]:
        raise ValueError("Frozen candidate artifact hash mismatch")
    return payload


def load_candidate(manifest_path, manifest_sha256, *, deserialize=None):
    """Verify the complete artifact set before deserializing any model bytes.

    The caller must select a trusted locally trained manifest. Hashes establish
    byte identity, not trust in pickle. Tests supply a synthetic deserializer.
    """
    manifest = json.loads(_read({"path": manifest_path, "sha256": manifest_sha256}))
    if manifest["schema"] != "lab-domain-fitted-validation-artifact/1":
        raise ValueError("Unsupported candidate manifest")
    if deserialize is None:
        expected = manifest["versions"]
        actual = {name: platform.python_version() if name == "python"
                  else importlib.metadata.version(name) for name in expected}
        if not expected or actual != expected:
            raise ValueError("Frozen candidate numerical environment mismatch")
    references = {"spec": manifest["prefit_spec"], "scalers": manifest["scalers"],
                  "thresholds": manifest["thresholds"], **manifest["models"]}
    payloads = {name: _read(ref) for name, ref in references.items()}
    spec = json.loads(payloads.pop("spec"))
    scalers = json.loads(payloads.pop("scalers"))["entries"]
    thresholds = json.loads(payloads.pop("thresholds"))["groups"]
    if set(payloads) != set(spec["groups"]) or set(thresholds) != set(payloads):
        raise ValueError("Candidate group mismatch")
    if deserialize is None:
        import joblib

        def deserialize(payload):
            return joblib.load(io.BytesIO(payload))
    models = {name: deserialize(payload) for name, payload in payloads.items()}
    for name, model in models.items():
        if (model["columns"] != spec["groups"][name]["ml_columns"]
                or model["scaler_sha256"] != manifest["scalers"]["sha256"]):
            raise ValueError("Frozen model projection/scaler mismatch")
        threshold = thresholds[name]
        if threshold["comparison"] != "score > threshold" or not math.isfinite(threshold["value"]):
            raise ValueError("Invalid frozen threshold")
    return {"manifest_sha256": manifest_sha256, "models": models,
            "model_hashes": {name: ref["sha256"] for name, ref in manifest["models"].items()},
            "groups": spec["groups"], "scalers": scalers, "thresholds": thresholds}


def score_frame(frame: pd.DataFrame, candidate: dict) -> pd.DataFrame:
    """Keep unknown UIDs/missing support UNKNOWN; reuse pinned arithmetic.

    Input is the source-elapsed transform's 88 columns plus identity metadata,
    not the main GUI FeatureEngineer matrix. Scores are model indications only.
    """
    metadata = ["entity", "entity_uid", "cluster_fingerprint", "namespace",
                "segment_id", "timestamp"]
    absent = set(FEATURE_COLUMNS).union(metadata) - set(frame.columns)
    if absent:
        raise ValueError("Source-elapsed feature schema required; columns missing")
    if frame[metadata].isna().any().any() or frame.duplicated(metadata).any():
        raise ValueError("Unique, complete evaluation row identities required")
    result = frame[metadata].copy().reset_index(drop=True)
    source = frame.reset_index(drop=True)
    result["status"] = "UNKNOWN"
    result["reason"] = "unregistered entity or UID"
    result["group"] = None
    result["score"] = np.nan
    result["threshold"] = np.nan
    result["context_cluster"] = pd.Series([None] * len(result), dtype=object)
    assigned = set()
    for name, group in candidate["groups"].items():
        indexes = source.index[source.entity.isin(group["entities"])]
        if assigned.intersection(indexes):
            raise ValueError("Entity belongs to multiple model groups")
        assigned.update(indexes)
        ready = []
        for index in indexes:
            row = source.loc[index]
            key = json.dumps([str(row[k]) for k in
                              ("cluster_fingerprint", "namespace", "entity_uid")],
                             separators=(",", ":"))
            entry = candidate["scalers"].get(key)
            if entry is None or entry["entity"] != row.entity:
                continue
            result.loc[index, "group"] = name
            required = row[group["required_input_columns"]].to_numpy(dtype=float)
            masks = row[group["required_missing_masks"]].to_numpy(dtype=float)
            if (not np.isfinite(required).all() or not np.isfinite(masks).all()
                    or (masks != 0).any()):
                result.loc[index, "reason"] = "missing required input"
                continue
            denominator = np.asarray(entry["denominator"], dtype=float)
            if (len(denominator) != len(group["ml_columns"])
                    or not np.isfinite(denominator).all() or (denominator <= 0).any()):
                raise ValueError("Invalid frozen scaler denominator")
            ready.append(index)
        if not ready:
            continue
        # One estimator call per group; projection orders rows by entity/UID.
        x, projected = frozen_projection(source.loc[ready], group, candidate["scalers"])
        model = candidate["models"][name]
        scores = -np.asarray(model["IsolationForest"].score_samples(x), dtype=float)
        if len(scores) != len(projected) or not np.isfinite(scores).all():
            raise ValueError("Invalid model scores")
        contexts = model["KMeans"].predict(x) if model["KMeans"] is not None else [None] * len(scores)
        keys = ["entity", "entity_uid", "segment_id", "timestamp"]
        lookup = {tuple(source.loc[index, keys]): index for index in ready}
        threshold = candidate["thresholds"][name]["value"]
        for (_, row), score, context in zip(projected.iterrows(), scores, contexts, strict=True):
            index = lookup[tuple(row[keys])]
            result.loc[index, ["score", "threshold"]] = [score, threshold]
            result.loc[index, "status"] = "ANOMALOUS" if score > threshold else "BELOW_THRESHOLD"
            result.loc[index, "reason"] = "model indication; not source health or cause"
            result.loc[index, "context_cluster"] = None if context is None else int(context)
    return result
