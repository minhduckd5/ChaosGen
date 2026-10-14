"""Frozen arithmetic for DEMO-ONLY; acquisition and real artifact loading denied.

The current entry point accepts newly fabricated artifacts under the synthetic
runner only. It never invokes the historical loader, fit, registry or providers.
Joblib is executable serialization: hashes bind owner-trusted bytes, they do
not make an untrusted pickle safe. Real artifacts need a separate reviewed gate.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import io
import json
import math
from pathlib import Path
import platform
import sys

import joblib
import numpy as np

from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ingestion import lab_domain_observer as o
from chaosgen.ingestion import lab_domain_source as s
from chaosgen.ml.lab_domain_backend import MANIFEST_HASH, score_frame

KEYS = ["entity", "entity_uid", "segment_id", "timestamp"]
PACKAGES = {"numpy", "pandas", "scikit-learn", "joblib", "python"}
MAX_JSON = 2**20
MAX_MODEL = 64 * 2**20


def _json(data):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("Duplicate artifact JSON key")
            result[key] = value
        return result
    def invalid(value):
        raise ValueError("Nonfinite artifact JSON")
    return json.loads(data, object_pairs_hook=pairs, parse_constant=invalid)


def _number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("Finite frozen numeric value required")
    return float(value)


class FrozenFixtureScorer:
    """Lazy, immutable artifact pins; read/load only after consumer score claim.

    Construction performs no artifact read. The fixture manifest deliberately
    differs from the owner-confirmed real candidate. No runtime authority is
    inferred from that confirmation or from synthetic approval JSON.
    """

    provenance = "synthetic_fixture"

    def __init__(self, root, candidate_sha256, bindings, thresholds):
        run = getattr(sys, "_repository_synthetic_run", None)
        if not getattr(sys, "_repository_synthetic_guard", False) or run is None:
            raise PermissionError("Synthetic runner required; real model loading blocked")
        root = Path(root)
        if root.is_symlink() or root.resolve() == Path(run).resolve() or not root.resolve().is_relative_to(Path(run).resolve()):
            raise PermissionError("Artifacts must be generated below synthetic run")
        self._root = root.resolve()
        self.candidate_sha256 = s.sha256(candidate_sha256)
        if self.candidate_sha256 == MANIFEST_HASH:
            raise PermissionError("Owner candidate is confirmed for code only, not model loading")
        o.closed(bindings, {"model_sha256", "scaler_sha256", "feature_policy_sha256", "threshold_sha256"})
        for value in bindings.values():
            s.sha256(value)
        if not isinstance(thresholds, dict) or not 1 <= len(thresholds) <= 3:
            raise ValueError("Bounded explicit group thresholds required")
        for key, value in thresholds.items():
            s.bounded_name(key)
            _number(value)
        self._pins = b.canonical({"bindings": bindings, "thresholds": thresholds})

    @property
    def bindings(self):
        return json.loads(self._pins)["bindings"]

    @property
    def threshold(self):
        return json.loads(self._pins)["thresholds"]

    def _bytes(self, ref, limit):
        o.closed(ref, {"path", "sha256"})
        expected = s.sha256(ref["sha256"])
        name = ref["path"]
        if not isinstance(name, str) or not name or "\\" in name or ":" in name:
            raise ValueError("Relative artifact path required")
        path = self._root / name
        if Path(name).is_absolute() or ".." in Path(name).parts or not path.resolve().is_relative_to(self._root):
            raise PermissionError("Artifact path escapes fixture root")
        if any(parent.is_symlink() for parent in (path, *path.parents)):
            raise PermissionError("Artifact symlink denied")
        with path.open("rb") as handle:
            data = handle.read(limit + 1)
        if len(data) > limit:
            raise ValueError("Artifact byte budget exceeded")
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError("Pinned artifact hash mismatch")
        return data

    def _load(self):
        run = getattr(sys, "_repository_synthetic_run", None)
        if not getattr(sys, "_repository_synthetic_guard", False) or run is None or not self._root.is_relative_to(Path(run).resolve()):
            raise PermissionError("Synthetic lifetime ended; model loading denied")
        manifest = _json(self._bytes({"path": "manifest.json", "sha256": self.candidate_sha256}, MAX_JSON))
        o.closed(manifest, {"schema", "provenance", "versions", "prefit_spec", "scalers", "thresholds", "models"})
        if manifest["schema"] != "lab-domain-frozen-demo-fixture/1" or manifest["provenance"] != "synthetic_fixture":
            raise PermissionError("Fabricated fixture manifest required")
        if set(manifest["versions"]) != PACKAGES:
            raise ValueError("Complete frozen dependency pins required")
        for package, version in manifest["versions"].items():
            actual = platform.python_version() if package == "python" else importlib.metadata.version(package)
            if actual != version:
                raise ValueError("Frozen dependency version mismatch")
        models = manifest["models"]
        if not isinstance(models, dict) or set(models) != set(self.threshold):
            raise ValueError("Frozen model/group mismatch")
        bindings = {"model_sha256": b.digest({key: ref["sha256"] for key, ref in models.items()}),
                    "scaler_sha256": manifest["scalers"]["sha256"],
                    "feature_policy_sha256": manifest["prefit_spec"]["sha256"],
                    "threshold_sha256": manifest["thresholds"]["sha256"]}
        if bindings != self.bindings:
            raise ValueError("Frozen artifact approval binding mismatch")
        spec = _json(self._bytes(manifest["prefit_spec"], MAX_JSON))
        scalers = _json(self._bytes(manifest["scalers"], MAX_JSON))["entries"]
        thresholds = _json(self._bytes(manifest["thresholds"], MAX_JSON))["groups"]
        if set(spec["groups"]) != set(models) or set(thresholds) != set(models):
            raise ValueError("Frozen projection/threshold group mismatch")
        if {key: _number(value["value"]) for key, value in thresholds.items()} != self.threshold:
            raise ValueError("Frozen threshold differs from approval")
        entities = []
        for group in spec["groups"].values():
            for field in ("entities", "ml_columns", "required_input_columns", "required_missing_masks"):
                values = group[field]
                if not isinstance(values, list) or not values or len(values) > 128 or len(set(values)) != len(values) or any(not isinstance(x, str) or not x for x in values):
                    raise ValueError("Bounded frozen projection lists required")
            if not set(group["ml_columns"]) <= set(group["required_input_columns"]):
                raise ValueError("Projection requires unchecked input")
            entities.extend(group["entities"])
        if len(entities) != len(set(entities)):
            raise ValueError("Overlapping frozen groups")
        projection = {entity: group["ml_columns"] for group in spec["groups"].values() for entity in group["entities"]}
        for entry in scalers.values():
            columns = entry["columns"]
            if entry["entity"] not in entities or columns != projection[entry["entity"]]:
                raise ValueError("Frozen scaler entity/projection mismatch")
            for field in ("median", "denominator"):
                if len(entry[field]) != len(columns):
                    raise ValueError("Frozen scaler dimensions mismatch")
                numbers = [_number(value) for value in entry[field]]
                if field == "denominator" and any(value <= 0 for value in numbers):
                    raise ValueError("Positive frozen scaler denominators required")
        # Verify ALL model bytes before any deserialization; never hash/reopen.
        snapshots = {key: self._bytes(ref, MAX_MODEL) for key, ref in models.items()}
        loaded = {}
        for key, data in snapshots.items():
            model = joblib.load(io.BytesIO(data))
            if (not isinstance(model, dict) or model.get("columns") != spec["groups"][key]["ml_columns"]
                    or model.get("scaler_sha256") != manifest["scalers"]["sha256"]
                    or not callable(getattr(model.get("IsolationForest"), "score_samples", None))
                    or "KMeans" not in model
                    or (model["KMeans"] is not None and not callable(getattr(model["KMeans"], "predict", None)))):
                raise ValueError("Frozen model metadata/interface mismatch")
            loaded[key] = model
        return spec, scalers, thresholds, loaded

    def score_records(self, frame):
        """Same frozen score_samples sign and strict threshold; no fit/fallback."""
        if frame.empty:
            return []
        if (len(frame) > 20000 or "data_quality_eligible" not in frame or not frame["data_quality_eligible"].map(lambda x: type(x) is bool and x).all()
                or frame.duplicated(KEYS).any() or not np.isfinite(frame["timestamp"].to_numpy(dtype=float)).all()):
            raise ValueError("Unique quality-qualified finite rows required")
        spec, scalers, thresholds, models = self._load()
        if set(frame["entity"]) - {entity for group in spec["groups"].values() for entity in group["entities"]}:
            raise ValueError("Unregistered frozen entity; cannot silently drop rows")
        rows, _ = score_frame(frame, spec, scalers, thresholds, models)
        if len(rows) != len(frame) or rows.duplicated(KEYS).any():
            raise ValueError("Frozen scorer lost or duplicated input rows")
        rows = frame[KEYS].merge(rows, on=KEYS, how="left", validate="one_to_one", sort=False)
        result = []
        for row in rows.to_dict("records"):
            value = None if row["status"] == "INCONCLUSIVE_TELEMETRY_GAP" else _number(row["score"])
            result.append({**{key: row[key] for key in KEYS}, "group": row["group"], "score": value,
                           "threshold": _number(row["threshold"]), "status": "UNKNOWN" if value is None else row["status"],
                           "reason": row["reason"]})
        return result
