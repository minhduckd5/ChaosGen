"""Validation-only selection from an owner-managed local registry; no inference."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

from chaosgen.ml.model_registry import PROJECT_ROOT

PROFILE = "lab-domain-source-elapsed/1"
REGISTRY_PATH = PROJECT_ROOT / "models" / "adaptive-registry.json"


def _read(path, limit=2**20):
    if path.is_symlink():
        raise ValueError("Adaptive registry symlinks are not permitted")
    with path.open("rb") as stream:
        payload = stream.read(limit + 1)
    if len(payload) > limit:
        raise ValueError("Adaptive metadata exceeds byte budget")
    return json.loads(payload), hashlib.sha256(payload).hexdigest()


def _pinned(root, record):
    relative = Path(record["path"])
    path = root / relative
    if relative.is_absolute() or not path.resolve().is_relative_to(root.resolve()):
        raise ValueError("Adaptive metadata must remain inside the registry directory")
    value, digest = _read(path)
    if digest != record["sha256"]:
        raise ValueError("Adaptive metadata hash mismatch")
    return value, path, digest


def _ids(value):
    if (not isinstance(value, list) or len(value) > 10000
            or any(not isinstance(x, str) or not x.strip() for x in value)
            or len(value) != len(set(value))):
        raise ValueError("Distinct validation/final episode IDs required")
    return value


def select_adaptive_bundle():
    """Choose once, before current-window values are read; never promote a default.

    Registry approval is a local owner trust boundary, not source authentication.
    Only the existing source-elapsed numeric-capture adapter is supported.
    """
    try:
        if not REGISTRY_PATH.is_file():
            raise ValueError("UNSUPPORTED_PROFILE: NO_REGISTERED_BUNDLES")
        registry, registry_hash = _read(REGISTRY_PATH, 65536)
        if registry.get("schema") != "adaptive-model-registry/1":
            raise ValueError("Unsupported adaptive registry schema")
        entries = registry["bundles"]
        if not isinstance(entries, list) or len(entries) > 32:
            raise ValueError("Adaptive registry requires at most 32 bundles")
        if not entries:
            raise ValueError("UNSUPPORTED_PROFILE: NO_REGISTERED_BUNDLES")
        rows, seen, cohorts = [], set(), set()
        for entry in entries:
            name = entry["bundle_id"]
            if not isinstance(name, str) or not name.strip() or name in seen:
                raise ValueError("Distinct nonempty adaptive bundle IDs required")
            seen.add(name)
            if entry.get("profile") != PROFILE or entry.get("owner_approved") is not True:
                raise ValueError("UNSUPPORTED_PROFILE: UNAPPROVED_OR_INCOMPATIBLE_BUNDLE")
            manifest, path, manifest_hash = _pinned(REGISTRY_PATH.parent, entry["manifest"])
            if manifest.get("schema") != "lab-domain-fitted-validation-artifact/1":
                raise ValueError("UNSUPPORTED_PROFILE: INCOMPATIBLE_MANIFEST")
            evidence, _, evidence_hash = _pinned(REGISTRY_PATH.parent, entry["validation"])
            if (evidence.get("schema") != "adaptive-bundle-validation/1"
                    or evidence.get("profile") != PROFILE
                    or evidence.get("split") != "validation"
                    or evidence.get("final_data_used") is not False
                    or evidence.get("bundle_manifest_sha256") != manifest_hash
                    or evidence.get("feature_contract_sha256") != manifest["prefit_spec"]["sha256"]):
                raise ValueError("Only matching validation evidence may select an adaptive bundle")
            ids, final = _ids(evidence["episode_ids"]), _ids(evidence["final_episode_ids"])
            if set(ids) & set(final):
                raise ValueError("Validation and final episodes overlap")
            hashes = [evidence[key] for key in ("healthy_cohort_sha256", "coincidence_plan_sha256",
                                               "validation_protocol_sha256", "feature_contract_sha256")]
            if any(not isinstance(h, str) or len(h) != 64 or any(c not in "0123456789abcdef" for c in h)
                   for h in hashes):
                raise ValueError("Pinned validation cohort, plan, protocol and contract required")
            counts = [evidence[key] for key in ("cpu_episodes", "memory_episodes", "right_service_hits_5min",
                      "healthy_incidents", "coincidence_any_hits", "coincidence_assigned_hits", "coincidence_windows")]
            if any(type(x) is not int or x < 0 for x in counts):
                raise ValueError("Nonnegative integer validation counts required")
            cpu, memory, hits, incidents, any_hits, assigned, windows = counts
            if cpu + memory != len(ids) or hits > len(ids) or not 0 <= assigned <= any_hits <= windows or windows <= 0:
                raise ValueError("Validation counts exceed their support")
            coverage, hours, delay = (evidence[key] for key in ("coverage", "healthy_hours", "median_delay_seconds"))
            if (any(type(x) not in (int, float) or not math.isfinite(x) for x in (coverage, hours))
                    or not 0 <= coverage <= 1 or hours <= 0
                    or delay is not None and (type(delay) not in (int, float) or not math.isfinite(delay) or not 0 <= delay <= 300)
                    or (hits > 0) != (delay is not None)):
                raise ValueError("Invalid validation coverage, exposure or delay")
            cohorts.add((tuple(sorted(ids)), tuple(sorted(final)), *hashes, hours, windows, coverage))
            sufficient = len(ids) >= 8 and cpu >= 4 and memory >= 4 and coverage >= .95 and hours >= 2
            rows.append({"bundle_id": name, "path": str(path), "manifest_sha256": manifest_hash,
                         "validation_sha256": evidence_hash, "sufficient": sufficient,
                         "metrics": (hits / len(ids) if ids else 0, incidents / hours, assigned / windows, any_hits / windows),
                         "delay": delay if delay is not None else math.inf})
        if len(cohorts) != 1:
            raise ValueError("Adaptive bundles require identical validation cohorts and contracts")
        reference = next((r for r in rows if r["bundle_id"] == registry["reference_bundle_id"]), None)
        if reference is None:
            raise ValueError("UNSUPPORTED_PROFILE: NO_REGISTERED_REFERENCE")
        if not all(r["sufficient"] for r in rows):
            raise ValueError("UNSUPPORTED_PROFILE: INSUFFICIENT_VALIDATION_EVIDENCE")
        baseline = reference["metrics"]
        eligible = [r for r in rows if r["metrics"][0] - baseline[0] >= .05
                    and all(a <= b for a, b in zip(r["metrics"][1:], baseline[1:]))]
        winner = min(eligible, key=lambda r: (-r["metrics"][0], *r["metrics"][1:], r["delay"], r["bundle_id"])) if eligible else reference
        return {"bundle_id": winner["bundle_id"], "profile": PROFILE,
                "model_path": winner["path"], "manifest_sha256": winner["manifest_sha256"],
                "validation_sha256": winner["validation_sha256"], "registry_sha256": registry_hash,
                "reason": "VALIDATION_ONLY_DOMINANCE_RULE" if eligible else "KEEP_CURRENT",
                "runtime_default_changed": False, "refit": False}
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("Malformed adaptive registry metadata") from exc
