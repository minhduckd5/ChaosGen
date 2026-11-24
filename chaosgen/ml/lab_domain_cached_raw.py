"""Sealed, aggregate-only historical raw admission for offline HTTP diagnostics."""

from __future__ import annotations

import fnmatch
import hashlib
import importlib.metadata
import io
import json
import platform
from pathlib import Path

import pyarrow as pa

from chaosgen.ml.lab_domain_raw import assemble_features

BUNDLE_ID = "historical-v2-train-validation"
REFERENCE_MANIFEST_SHA256 = (
    "93fbd7b4781bc5ecdc745ddca7a4935e525bdd8c9d521223f5aaf94b7d0d2d8b"
)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def checked_path(path, root):
    path = Path(path).resolve()
    if not path.is_relative_to((root / "scratch").resolve()):
        raise ValueError("Cached raw evidence outside registered scratch scope")
    lower = path.as_posix().lower()
    if any(
        token in lower
        for token in (
            "prospective-holdout",
            "lab-domain-test-b",
            "entity-v2-baseline-attestation",
            "/.env",
            "/.ssh/",
            "/secrets",
            "/backup",
            "/sensitive",
        )
    ) or path.name.lower().startswith("test-"):
        raise ValueError("Protected or secret evidence is closed")
    return path


class SealedReader:
    """Paths come only from a pinned golden report, never from HTTP input."""

    def __init__(self, root, source_files):
        self.root = root
        self.allowed = {str(checked_path(p, root)): h for p, h in source_files.items()}
        self.verified = {}

    def verify(self, ref):
        path = checked_path(ref["path"], self.root)
        expected = ref["sha256"]
        registered = self.allowed.get(str(path))
        if registered != expected:
            raise ValueError("Unregistered cached raw reference")
        if sha(path) != expected:
            raise ValueError("Cached raw hash mismatch: " + path.name)
        self.verified[str(path)] = expected
        return path

    def load(self, ref):
        path = self.verify(ref)
        if path.suffix != ".json":
            raise ValueError("Only registered JSON evidence can be decoded")
        decoded = json.loads(path.read_bytes())
        if ref["sha256"] == REFERENCE_MANIFEST_SHA256:
            # Only this hash-pinned manifest can admit reference parquet hashes.
            # A train-/validation- filename by itself never authorizes reading.
            for reference in [*decoded["raw_files"], *decoded["feature_files"]]:
                candidate = Path(reference["path"])
                if not candidate.name.startswith(("train-", "validation-")):
                    continue
                candidate = checked_path(candidate, self.root)
                if candidate.suffix != ".parquet":
                    raise ValueError("Invalid golden reference type")
                registered = self.allowed.get(str(candidate))
                if registered is not None and registered != reference["sha256"]:
                    raise ValueError("Conflicting golden reference registration")
                self.allowed[str(candidate)] = reference["sha256"]
        return decoded

    def named(self, folder, pattern, expected=None):
        parent = (self.root / folder).resolve()
        candidates = [
            Path(p)
            for p in self.allowed
            if Path(p).parent == parent and fnmatch.fnmatch(Path(p).name, pattern)
        ]
        if len(candidates) != 1:
            raise ValueError("Unambiguous sealed evidence reference required")
        path = candidates[0]
        expected = expected or self.allowed[str(path)]
        return self.load({"path": str(path), "sha256": expected})

    def responses(self, refs):
        results = []
        for ref in refs:
            item = self.load(ref)
            response = item["response"]
            if response.get("status") != "success":
                raise ValueError("Unsuccessful cached aggregate query")
            # Loki streams contain actual log records and are never admissible.
            data = response.get("data", {})
            if data.get("resultType") not in ("matrix", "vector"):
                raise ValueError("Only numeric telemetry aggregates are admissible")
            for series in data.get("result", []):
                samples = series.get(
                    "values", [series["value"]] if "value" in series else []
                )
                for sample in samples:
                    if not isinstance(sample, list) or len(sample) != 2:
                        raise ValueError("Invalid aggregate sample")
                    float(sample[0])
                    float(sample[1])
            if "response_sha256" in item:
                payload = json.dumps(
                    response, sort_keys=True, separators=(",", ":"), allow_nan=False
                ).encode()
                if hashlib.sha256(payload).hexdigest() != item["response_sha256"]:
                    raise ValueError("Response payload hash mismatch")
            results.append((ref, item))
        return results

    def recheck(self):
        for path, expected in self.verified.items():
            if sha(path) != expected:
                raise ValueError("Cached raw evidence changed during replay")


def parquet_digest(frame):
    stream = io.BytesIO()
    frame.to_parquet(stream, index=False)
    return hashlib.sha256(stream.getvalue()).hexdigest()


def rebuild_validation(root, report, fitted):
    """Rebuild from numeric source responses; never load saved feature values."""
    actual = {
        "python": platform.python_version(),
        **{
            k: importlib.metadata.version(k)
            for k in fitted["versions"]
            if k != "python"
        },
    }
    if actual != fitted["versions"]:
        raise ValueError("Pinned raw numerical environment mismatch")
    reader = SealedReader(root, report["source_files"])
    expected_outputs = {
        item["name"]: item["sha256"] for item in report["verified_outputs"]
    }
    pa.set_cpu_count(1)
    pa.set_io_thread_count(1)

    def emit(name, frame, reference_hash):
        if expected_outputs.get(name) != reference_hash:
            raise ValueError("Golden output binding mismatch")
        actual_hash = parquet_digest(frame)
        if actual_hash != reference_hash:
            raise ValueError("Raw/feature golden byte mismatch: " + name)
        return {"name": name, "sha256": actual_hash}

    frames, checked, segments, _ = assemble_features(reader, fitted, root, emit)
    reader.recheck()
    return frames["validation"], {
        "bundle_id": BUNDLE_ID,
        "raw_transform_invoked": True,
        "verified_outputs": checked,
        "segments": segments,
        "validation_feature_sha256": expected_outputs["validation-features.parquet"],
        "source_files_verified": len(reader.verified),
        "verified_source_hashes": dict(reader.verified),
        "source_scope": "registered train/validation numerical telemetry aggregates",
        "new_live_collection_verified": False,
        "test_or_holdout_read": False,
    }
