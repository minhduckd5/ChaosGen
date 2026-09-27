"""Pinned Chaos Mesh chart artifact used by Prepare.

The install source is the vendored 2.6.3 tarball shipped with the package.
Prepare must not resolve ``chaos-mesh/chaos-mesh`` from the Helm client repo.
"""

from __future__ import annotations

import hashlib
import tarfile
from pathlib import Path
from typing import Any, Optional

import yaml

EXPECTED_CHART_SHA256 = (
    "64815AFB5BE7E36AB1A9689C9F0762C3E6934C784D5179107FCF7ECFFF0EF545"
)
EXPECTED_CHART_NAME = "chaos-mesh"
EXPECTED_CHART_VERSION = "2.6.3"
_ASSET_NAME = "chaos-mesh-2.6.3.tgz"


class ChartConfigError(RuntimeError):
    """Vendored chart failed preflight. Helm must not be invoked."""


def prepare_chart_path() -> Path:
    """Absolute runtime asset path. Independent of the process working directory."""
    return Path(__file__).resolve().parent / "assets" / _ASSET_NAME


def fixture_chart_tgz() -> Path:
    """Repo provenance copy. Same bytes as the runtime asset; not a CWD lookup."""
    return (
        Path(__file__).resolve().parents[2]
        / "tests"
        / "fixtures"
        / "helm"
        / "official"
        / _ASSET_NAME
    )


def assess_prepare_cluster(scan: dict[str, Any]) -> Optional[str]:
    """Return a block reason, or None when Prepare may install.

    Retained Chaos Mesh CRDs do not count as a release or as partial workloads.
    """
    if scan.get("error"):
        return f"read-only reconcile failed: {scan['error']}"
    if scan.get("release_present") is None or scan.get("partial_workloads") is None:
        return "read-only reconcile incomplete; refusing prepare"
    if scan.get("release_present") or scan.get("partial_workloads"):
        return (
            "refuse prepare: helm release or chart workloads still present; "
            "retained CRDs are not a release and are not deleted"
        )
    return None


def _read_root_chart_yaml(path: Path) -> tuple[str, str]:
    try:
        archive = tarfile.open(path, "r:gz")
    except (tarfile.TarError, OSError) as exc:
        raise ChartConfigError(
            f"chart configuration error: cannot read chart archive {path}: {exc}"
        ) from exc
    with archive:
        members = [
            member
            for member in archive.getmembers()
            if member.isfile() and member.name.replace("\\", "/").endswith("/Chart.yaml")
        ]
        if not members:
            raise ChartConfigError(
                f"chart configuration error: Chart.yaml missing in {path}"
            )
        members.sort(key=lambda member: member.name.replace("\\", "/").count("/"))
        extracted = archive.extractfile(members[0])
        if extracted is None:
            raise ChartConfigError(
                f"chart configuration error: Chart.yaml unreadable in {path}"
            )
        payload = yaml.safe_load(extracted.read()) or {}
    if not isinstance(payload, dict):
        raise ChartConfigError(
            f"chart configuration error: Chart.yaml is not a mapping in {path}"
        )
    return str(payload.get("name") or ""), str(payload.get("version") or "")


def verify_prepare_chart(
    path: Optional[Path] = None,
    *,
    expected_sha256: Optional[str] = None,
) -> Path:
    """Exist, SHA256, and Chart.yaml name/version. Raises before any Helm call."""
    resolved = prepare_chart_path() if path is None else Path(path).resolve()
    if not resolved.is_file():
        raise ChartConfigError(
            f"chart configuration error: vendored chart missing: {resolved}"
        )
    digest = hashlib.sha256(resolved.read_bytes()).hexdigest().upper()
    expected = (expected_sha256 or EXPECTED_CHART_SHA256).upper()
    if digest != expected:
        raise ChartConfigError(
            f"chart configuration error: SHA256 mismatch: got={digest} expected={expected}"
        )
    name, version = _read_root_chart_yaml(resolved)
    if name != EXPECTED_CHART_NAME or version != EXPECTED_CHART_VERSION:
        raise ChartConfigError(
            "chart configuration error: "
            f"Chart.yaml name={name!r} version={version!r}; "
            f"expected name={EXPECTED_CHART_NAME!r} version={EXPECTED_CHART_VERSION!r}"
        )
    return resolved
