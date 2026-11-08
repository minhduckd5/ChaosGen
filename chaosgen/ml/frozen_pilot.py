"""Local admission for the owner-approved frozen pilot, before telemetry access."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from chaosgen.ml import lab_local_bundle as lab

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BUNDLE_NAME = "lab-pod-resource-gate-c-20261101T1530"
APPROVAL_PATH = Path("models") / BUNDLE_NAME / "pilot-approval.json"
# Updating this trust anchor requires reviewing the owner approval again.
APPROVAL_SHA256 = "97401af42985d684fb87b1b56a028cc4e3b75a7b7c0c4baf8cc53c530e011ad4"
DETECTORS = {"isolation_forest", "per_service_median_iqr", "pooled_median_iqr"}


class FrozenAdmissionError(ValueError):
    """A visible refusal; callers must never substitute or fit a detector."""


def is_enabled() -> bool:
    return os.environ.get("CHAOSGEN_FROZEN_PILOT") == "1"


def require_enabled() -> None:
    if not is_enabled():
        raise FrozenAdmissionError(
            "No eligible detector: frozen pilot is off. Set CHAOSGEN_FROZEN_PILOT=1 "
            "in the server terminal and restart the server to enable saved-capture analysis."
        )


def _read_pinned(path: Path, expected_sha256: str) -> dict:
    if path.is_symlink():
        raise ValueError("Symlinked metadata denied")
    with path.open("rb") as stream:
        payload = stream.read(2**20 + 1)
    if len(payload) > 2**20 or hashlib.sha256(payload).hexdigest() != expected_sha256:
        raise ValueError("Metadata pin mismatch")
    value = json.loads(payload)
    if not isinstance(value, dict):
        raise ValueError("Metadata object required")
    return value


def admit_frozen_pilot(bindings: dict, *, source_provenance: str, root: Path = PROJECT_ROOT) -> dict:
    """Validate supplied source identities and local pins without collecting data.

    The caller supplies observed capture bindings, not the manifest's own bindings.
    A live adapter must independently obtain and validate identities before scoring.
    Approval pins identify trusted local bytes; they do not authenticate an uploader.
    """
    require_enabled()
    try:
        root = Path(root).resolve()
        approval_path = root / APPROVAL_PATH
        directory = root / "models" / BUNDLE_NAME
        if (not approval_path.resolve().is_relative_to(root)
                or not directory.resolve().is_relative_to(root) or directory.is_symlink()):
            raise ValueError("Pilot files must remain in the owned project")
        try:
            approval = _read_pinned(approval_path, APPROVAL_SHA256)
        except FileNotFoundError as exc:
            raise FrozenAdmissionError("No eligible detector: approval missing. Ask the owner to restore it.") from exc
        if (approval["schema"] != "frozen-pilot-approval/1"
                or approval["bundle"] != BUNDLE_NAME
                or approval["primary_detector"] != "pooled_median_iqr"
                or set(approval["compared_detectors"]) != DETECTORS
                or approval["live_enabled"] is not False
                or not approval["owner_approval"]["statement"]):
            raise ValueError("Invalid pilot approval")
        if source_provenance != approval["source_provenance"]:
            raise FrozenAdmissionError(
                "No eligible detector: source binding differs from the approved source. Analysis stopped."
            )
        if set(approval["bindings"]) != set(lab.SERVICES) or bindings != approval["bindings"]:
            raise FrozenAdmissionError(
                "No eligible detector: identity drift. Telemetry identity differs from "
                "the approved bundle. Analysis stopped."
            )
        manifest = _read_pinned(directory / "manifest.json", approval["manifest_sha256"])
        if (manifest["schema"] != "lab-local-bundle/1" or manifest["domain"] != lab.DOMAIN
                or manifest["domain"] != approval["domain"]
                or manifest["contract"] != lab.CONTRACT
                or manifest["contract_sha256"] != lab.digest(lab.CONTRACT)
                or manifest["contract_sha256"] != approval["contract_sha256"]
                or manifest["artifact_sha256"] != approval["artifact_sha256"]
                or manifest["bindings"] != bindings
                or manifest["evidence"]["source_provenance"] != approval["source_provenance"]
                or set(manifest["thresholds"]) != DETECTORS):
            raise ValueError("Approval and bundle metadata differ")
        if manifest["versions"] != lab.versions():
            raise FrozenAdmissionError(
                "No eligible detector: runtime differs from the frozen bundle. Analysis stopped."
            )
        bundle = lab.load(directory, manifest_sha256=approval["manifest_sha256"])
        if set(bundle["models"]) != DETECTORS:
            raise ValueError("All three frozen detectors are required")
        return {"approval": approval, "approval_sha256": APPROVAL_SHA256, "bundle": bundle}
    except FrozenAdmissionError:
        raise
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise FrozenAdmissionError(
            "No eligible detector: approval, manifest or bundle was altered or is invalid. "
            "Ask the owner to verify the original files."
        ) from exc
