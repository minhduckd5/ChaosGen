"""Offline Helm render checks for Chaos Mesh ownership labels (PR3 chart contract).

Proof path: ``helm template`` against the **vendored official** Chaos Mesh
``2.6.3`` chart tarball under ``tests/fixtures/helm/official/``.

The self-built ``chaos-mesh-label-fixture`` is retained only as a non-contract
shape helper — it is not chart-contract evidence.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Optional

import yaml

from chaosgen.lab.helm_adapter import HelmPin
from chaosgen.lab.mesh_session import _OWNED_BY

_REPO_ROOT = Path(__file__).resolve().parents[2]

OFFICIAL_CHART_DIR = _REPO_ROOT / "tests" / "fixtures" / "helm" / "official"
OFFICIAL_CHART_TGZ = OFFICIAL_CHART_DIR / "chaos-mesh-2.6.3.tgz"
EXPECTED_CHART_SHA256 = (
    "64815AFB5BE7E36AB1A9689C9F0762C3E6934C784D5179107FCF7ECFFF0EF545"
)

# Self-built fixture — NOT chart-contract proof.
SYNTHETIC_FIXTURE_CHART = (
    _REPO_ROOT / "tests" / "fixtures" / "helm" / "chaos-mesh-label-fixture"
)

# Resources inventory / readiness actually care about.
INVENTORY_RESOURCES = (
    ("Deployment", "chaos-controller-manager"),
    ("DaemonSet", "chaos-daemon"),
)


def ownership_labels_for_session(session_id: str, pin: HelmPin | None = None) -> dict[str, str]:
    pin = pin or HelmPin()
    return {
        pin.session_label_key: session_id,
        "chaosgen.io/owned-by": _OWNED_BY,
    }


# Back-compat alias (older tests / callers).
common_labels_for_session = ownership_labels_for_session


def official_chart_sha256() -> str:
    data = OFFICIAL_CHART_TGZ.read_bytes()
    return hashlib.sha256(data).hexdigest().upper()


def verify_official_chart_artifact() -> None:
    if not OFFICIAL_CHART_TGZ.is_file():
        raise FileNotFoundError(
            f"official Chaos Mesh chart missing: {OFFICIAL_CHART_TGZ} "
            "(chart contract unverified)"
        )
    digest = official_chart_sha256()
    if digest != EXPECTED_CHART_SHA256:
        raise AssertionError(
            f"official chart SHA256 mismatch: got={digest} expected={EXPECTED_CHART_SHA256}"
        )


def resolve_helm_bin() -> Optional[Path]:
    env = (os.environ.get("CHAOSGEN_HELM_BIN") or "").strip()
    if env:
        p = Path(env)
        if p.is_file():
            return p
    which = shutil.which("helm")
    if which:
        return Path(which)
    # Local verification binary used for PR3 chart-contract evidence (not packaged).
    local = _REPO_ROOT / "scratch" / "helm-tools" / "windows-amd64" / "helm.exe"
    if local.is_file():
        return local
    return None


def helm_available() -> bool:
    return resolve_helm_bin() is not None


def render_official_chart_via_helm_template(
    *,
    session_id: str,
    pin: HelmPin | None = None,
) -> list[dict[str, Any]]:
    """
    Render pinned Chaos Mesh 2.6.3 with ownership ``customLabels``.

    Raises if chart artifact/checksum invalid or helm binary missing.
    """
    verify_official_chart_artifact()
    helm = resolve_helm_bin()
    if helm is None:
        raise RuntimeError(
            "helm binary not found (set CHAOSGEN_HELM_BIN or install helm); "
            "chart contract unverified"
        )
    pin = pin or HelmPin()
    labels = ownership_labels_for_session(session_id, pin)
    values = {"customLabels": labels}
    with tempfile.TemporaryDirectory(prefix="chaosgen-helm-") as tmp:
        values_path = Path(tmp) / "ownership-values.yaml"
        values_path.write_text(yaml.safe_dump(values, sort_keys=True), encoding="utf-8")
        cmd = [
            str(helm),
            "template",
            pin.release_name,
            str(OFFICIAL_CHART_TGZ),
            "--version",
            pin.chart_version,
            "--namespace",
            pin.namespace,
            "-f",
            str(values_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"helm template failed: {proc.stderr or proc.stdout}")
    docs = [d for d in yaml.safe_load_all(proc.stdout) if d]
    return list(docs)


def assert_inventory_resource_ownership(
    docs: list[dict[str, Any]],
    session_id: str,
) -> None:
    """Require ownership labels on Deployment/DaemonSet inventory targets."""
    wanted = ownership_labels_for_session(session_id)
    missing: list[str] = []
    for kind, name in INVENTORY_RESOURCES:
        matched = False
        for doc in docs:
            if doc.get("kind") != kind:
                continue
            meta = doc.get("metadata") or {}
            if meta.get("name") != name:
                continue
            labels = meta.get("labels") or {}
            if all(labels.get(k) == v for k, v in wanted.items()):
                matched = True
                break
        if not matched:
            missing.append(f"{kind}/{name}")
    if missing:
        raise AssertionError(
            "ownership labels missing on inventory resources: " + ", ".join(missing)
        )


def assert_ownership_labels_present(docs: list[dict[str, Any]], session_id: str) -> None:
    found = False
    for doc in docs:
        meta = doc.get("metadata") or {}
        labels = meta.get("labels") or {}
        if labels.get("chaosgen.io/owned-by") == _OWNED_BY and labels.get(
            "chaosgen.io/lab-session"
        ) == session_id:
            found = True
            break
    if not found:
        raise AssertionError(
            f"ownership labels not found in rendered docs for session={session_id!r}"
        )


def render_fixture_labels_offline(
    *,
    session_id: str,
    pin: HelmPin | None = None,
) -> dict[str, Any]:
    """Synthetic ConfigMap — NOT official chart contract proof."""
    pin = pin or HelmPin()
    labels = ownership_labels_for_session(session_id, pin)
    return {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": {
            "name": f"{pin.release_name}-ownership",
            "namespace": pin.namespace,
            "labels": labels,
        },
        "data": {"purpose": "pr3-synthetic-label-fixture-not-chart-proof"},
    }


def render_fixture_labels_via_helm_template(
    *,
    session_id: str,
    pin: HelmPin | None = None,
) -> list[dict[str, Any]]:
    """Deprecated path against synthetic fixture — prefer official chart render."""
    pin = pin or HelmPin()
    helm = resolve_helm_bin()
    if helm is None:
        raise RuntimeError("helm binary not found")
    labels = ownership_labels_for_session(session_id, pin)
    # Synthetic fixture historically used commonLabels; keep for legacy only.
    set_args: list[str] = []
    for k, v in labels.items():
        set_args.extend(["--set", f"commonLabels.{k}={v}"])
    cmd = [
        str(helm),
        "template",
        "chaos-mesh",
        str(SYNTHETIC_FIXTURE_CHART),
        "--namespace",
        pin.namespace,
        *set_args,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"helm template failed: {proc.stderr or proc.stdout}")
    docs = [d for d in yaml.safe_load_all(proc.stdout) if d]
    return list(docs)


def install_set_json_custom_labels(session_id: str, pin: HelmPin | None = None) -> str:
    """JSON payload for ``helm --set-json customLabels=...`` (adapter argv)."""
    return json.dumps(ownership_labels_for_session(session_id, pin), separators=(",", ":"))
