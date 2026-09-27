"""Prepare installs the vendored Chaos Mesh 2.6.3 chart, not a Helm repo name."""

from __future__ import annotations

import hashlib
import io
import tarfile
from dataclasses import asdict
from pathlib import Path

import yaml

from chaosgen.lab.chart_source import (
    ChartConfigError,
    EXPECTED_CHART_NAME,
    EXPECTED_CHART_SHA256,
    EXPECTED_CHART_VERSION,
    assess_prepare_cluster,
    fixture_chart_tgz,
    prepare_chart_path,
    verify_prepare_chart,
)
from chaosgen.lab.factory import build_mesh_lab_session, mock_fingerprint
from chaosgen.lab.helm_adapter import HelmAdapter, HelmClusterBinding, HelmPin
from chaosgen.lab.mesh_session import MeshLabSession, MeshSessionRecord, MeshSessionStore


def _ok_inventory():
    return {
        "release_present": True,
        "aio_owned": True,
        "controller_healthy": True,
        "foreign_crs": False,
        "aio_experiment_crs": False,
        "foreign_workloads": False,
    }


def _binding() -> HelmClusterBinding:
    fp = mock_fingerprint()
    return HelmClusterBinding(
        kubeconfig="C:/mock/kubeconfig",
        context="mock-context",
        fingerprint_key=fp.key(),
    )


def _chart_tgz(path: Path, *, name: str, version: str) -> Path:
    payload = yaml.safe_dump(
        {"apiVersion": "v2", "name": name, "version": version, "description": "test"}
    ).encode("utf-8")
    info = tarfile.TarInfo(name=f"{name}/Chart.yaml")
    info.size = len(payload)
    with tarfile.open(path, "w:gz") as tar:
        tar.addfile(info, io.BytesIO(payload))
    return path


def test_verify_prepare_chart_accepts_vendored_artifact():
    path = verify_prepare_chart()
    assert path.is_absolute()
    assert path.name == "chaos-mesh-2.6.3.tgz"
    assert path == prepare_chart_path()
    assert hashlib.sha256(path.read_bytes()).hexdigest().upper() == EXPECTED_CHART_SHA256
    fixture = fixture_chart_tgz()
    assert hashlib.sha256(fixture.read_bytes()).hexdigest().upper() == EXPECTED_CHART_SHA256


def test_verify_prepare_chart_rejects_missing_file(tmp_path: Path):
    missing = tmp_path / "missing-chaos-mesh-2.6.3.tgz"
    try:
        verify_prepare_chart(missing)
    except ChartConfigError as exc:
        message = str(exc)
    else:
        raise AssertionError("missing chart must fail before Helm")
    assert "chart configuration error" in message
    assert "missing" in message


def test_verify_prepare_chart_rejects_bad_sha(tmp_path: Path):
    path = _chart_tgz(tmp_path / "chaos-mesh-2.6.3.tgz", name="chaos-mesh", version="2.6.3")
    try:
        verify_prepare_chart(path, expected_sha256="0" * 64)
    except ChartConfigError as exc:
        message = str(exc)
    else:
        raise AssertionError("sha mismatch must fail before Helm")
    assert "chart configuration error" in message
    assert "SHA256" in message


def test_verify_prepare_chart_rejects_wrong_chart_yaml(tmp_path: Path):
    path = _chart_tgz(tmp_path / "wrong.tgz", name="chaos-mesh", version="9.9.9")
    digest = hashlib.sha256(path.read_bytes()).hexdigest().upper()
    try:
        verify_prepare_chart(path, expected_sha256=digest)
    except ChartConfigError as exc:
        message = str(exc)
    else:
        raise AssertionError("Chart.yaml mismatch must fail before Helm")
    assert "chart configuration error" in message
    assert EXPECTED_CHART_NAME in message
    assert EXPECTED_CHART_VERSION in message
    assert "9.9.9" in message


def test_local_chart_argv_omits_version_and_keeps_one_path_token():
    chart = r"C:\Program Files\Chaos Mesh\chaos-mesh-2.6.3.tgz"
    fp = mock_fingerprint()
    adapter = HelmAdapter(
        pin=HelmPin(chart=chart, chart_version="2.6.3"),
        cluster=_binding(),
    )
    rec = MeshSessionRecord(
        session_id="s1",
        fingerprint_key=fp.key(),
        fingerprint={},
        state="preparing",
        release_name="chaos-mesh",
        namespace="chaos-mesh",
        chart=chart,
        chart_version="2.6.3",
    )
    argv = adapter.install_argv(rec)
    assert argv[4] == chart
    assert argv.count(chart) == 1
    assert "--version" not in argv
    assert "chaos-mesh/chaos-mesh" not in argv
    assert "--kubeconfig" in argv
    assert "--kube-context" in argv
    assert any(part.startswith("customLabels=") for part in argv)


def test_uninstall_accepts_vendored_archive_for_repo_ledger_chart():
    fp = mock_fingerprint()
    captured: list[list[str]] = []
    chart = str(verify_prepare_chart())
    adapter = HelmAdapter(
        pin=HelmPin(chart=chart, chart_version="2.6.3"),
        runner=lambda argv: captured.append(list(argv)) or {"success": True},
        cluster=_binding(),
    )
    rec = MeshSessionRecord(
        session_id="s1",
        fingerprint_key=fp.key(),
        fingerprint={},
        state="ready",
        release_name="chaos-mesh",
        namespace="chaos-mesh",
        chart="chaos-mesh/chaos-mesh",
        chart_version="2.6.3",
    )
    out = adapter.uninstall(rec)
    assert out["success"] is True
    assert captured[0][1] == "uninstall"
    assert "chaos-mesh" in captured[0]


def test_repo_chart_still_passes_version():
    adapter = HelmAdapter(
        pin=HelmPin(chart="chaos-mesh/chaos-mesh", chart_version="2.6.3"),
        cluster=_binding(),
    )
    fp = mock_fingerprint()
    rec = MeshSessionRecord(
        session_id="s1",
        fingerprint_key=fp.key(),
        fingerprint={},
        state="preparing",
        release_name="chaos-mesh",
        namespace="chaos-mesh",
        chart="chaos-mesh/chaos-mesh",
        chart_version="2.6.3",
    )
    argv = adapter.install_argv(rec)
    assert "chaos-mesh/chaos-mesh" in argv
    assert "--version" in argv
    assert "2.6.3" in argv


def test_crds_alone_do_not_block_prepare():
    reason = assess_prepare_cluster(
        {
            "release_present": False,
            "partial_workloads": False,
            "crds_present": True,
        }
    )
    assert reason is None


def test_failed_repo_not_found_retries_with_local_chart(tmp_path: Path):
    chart = verify_prepare_chart()
    fp = mock_fingerprint()
    store = MeshSessionStore(tmp_path / "mesh_lab_session.json")
    store.save(
        MeshSessionRecord(
            session_id="failed-before-release",
            fingerprint_key=fp.key(),
            fingerprint=asdict(fp),
            state="failed",
            error="Error: repo chaos-mesh not found",
            chart="chaos-mesh/chaos-mesh",
            chart_version="2.6.3",
            release_name="chaos-mesh",
            namespace="chaos-mesh",
        )
    )
    seen: list[list[str]] = []

    def install(rec: MeshSessionRecord):
        adapter = HelmAdapter(
            pin=HelmPin(chart="chaos-mesh/chaos-mesh", chart_version="2.6.3"),
            cluster=HelmClusterBinding(
                kubeconfig="C:/mock/kubeconfig",
                context="mock-context",
                fingerprint_key=fp.key(),
            ),
        )
        seen.append(adapter.install_argv(rec))
        return {"success": True, "inventory": _ok_inventory()}

    sess = MeshLabSession(
        store=store,
        resolve_fingerprint=lambda: fp,
        helm_install=install,
        helm_uninstall=lambda _r: {"success": True},
        inventory_scan=lambda _r: _ok_inventory(),
        chart_preflight=lambda: chart,
        release_preflight=lambda: {
            "release_present": False,
            "partial_workloads": False,
            "crds_present": True,
        },
    )
    rec = sess.prepare()
    assert rec.state == "ready"
    assert rec.session_id == "failed-before-release"
    assert seen
    assert seen[0][4] == str(chart)
    assert "--version" not in seen[0]
    assert "chaos-mesh/chaos-mesh" not in seen[0]


def test_partial_release_stops_at_needs_recovery_without_helm(tmp_path: Path):
    fp = mock_fingerprint()
    store = MeshSessionStore(tmp_path / "mesh_lab_session.json")
    store.save(
        MeshSessionRecord(
            session_id="failed-before-release",
            fingerprint_key=fp.key(),
            fingerprint=asdict(fp),
            state="failed",
            error="Error: repo chaos-mesh not found",
            chart="chaos-mesh/chaos-mesh",
            chart_version="2.6.3",
            release_name="chaos-mesh",
            namespace="chaos-mesh",
        )
    )
    called = {"helm": 0}

    def install(_rec):
        called["helm"] += 1
        return {"success": True, "inventory": _ok_inventory()}

    sess = MeshLabSession(
        store=store,
        resolve_fingerprint=lambda: fp,
        helm_install=install,
        helm_uninstall=lambda _r: {"success": True},
        inventory_scan=lambda _r: _ok_inventory(),
        chart_preflight=verify_prepare_chart,
        release_preflight=lambda: {
            "release_present": True,
            "partial_workloads": True,
            "crds_present": True,
        },
    )
    rec = sess.prepare()
    assert called["helm"] == 0
    assert rec.state == "needs_recovery"
    assert rec.session_id == "failed-before-release"
    assert store.ledger_path.is_file()
    loaded = store.load()
    assert loaded is not None
    assert loaded.state == "needs_recovery"
    assert "release" in (loaded.error or "")


def test_bad_chart_does_not_rewrite_failed_ledger(tmp_path: Path):
    fp = mock_fingerprint()
    store = MeshSessionStore(tmp_path / "mesh_lab_session.json")
    store.save(
        MeshSessionRecord(
            session_id="failed-before-release",
            fingerprint_key=fp.key(),
            fingerprint=asdict(fp),
            state="failed",
            error="Error: repo chaos-mesh not found",
            chart="chaos-mesh/chaos-mesh",
            chart_version="2.6.3",
        )
    )
    before = store.ledger_path.read_bytes()
    called = {"helm": 0}

    def install(_rec):
        called["helm"] += 1
        return {"success": True}

    def bad_chart() -> Path:
        raise ChartConfigError("chart configuration error: SHA256 mismatch")

    sess = MeshLabSession(
        store=store,
        resolve_fingerprint=lambda: fp,
        helm_install=install,
        helm_uninstall=lambda _r: {"success": True},
        inventory_scan=lambda _r: {},
        chart_preflight=bad_chart,
        release_preflight=lambda: {"release_present": False, "partial_workloads": False},
    )
    try:
        sess.prepare()
    except ChartConfigError as exc:
        assert "chart configuration error" in str(exc)
    else:
        raise AssertionError("bad chart must surface before Helm")
    assert called["helm"] == 0
    assert store.ledger_path.read_bytes() == before


def test_release_scan_missing_release_ignores_crds():
    from chaosgen.lab.live_bind import CommandResult, read_only_release_scan

    calls: list[list[str]] = []

    def runner(argv, _timeout):
        calls.append(list(argv))
        if len(argv) > 1 and argv[1] == "status":
            return CommandResult(1, "", "Error: release: not found")
        return CommandResult(0, "", "No resources found in chaos-mesh namespace\n")

    scan = read_only_release_scan(
        runner,
        helm_path=r"H:\tools\helm.exe",
        kubeconfig=r"C:\kube\config",
        context="default",
        release_name="chaos-mesh",
        namespace="chaos-mesh",
    )
    assert scan["release_present"] is False
    assert scan["partial_workloads"] is False
    assert scan["error"] is None
    joined = " ".join(" ".join(cmd) for cmd in calls).lower()
    assert "customresourcedefinition" not in joined
    assert " crd" not in joined


def test_factory_prepare_installs_absolute_tgz(tmp_path: Path):
    calls: list[list[str]] = []

    def runner(argv):
        calls.append(list(argv))
        return {"success": True, "inventory": _ok_inventory()}

    sess = build_mesh_lab_session(
        ledger_path=tmp_path / "mesh.json",
        helm_runner=runner,
        resolve_fingerprint=mock_fingerprint,
        post_install_probe=lambda _r: _ok_inventory(),
        release_preflight=lambda: {
            "release_present": False,
            "partial_workloads": False,
            "crds_present": True,
        },
    )
    rec = sess.prepare()
    assert rec.state == "ready"
    argv = calls[0]
    chart = argv[4]
    assert Path(chart).is_absolute()
    assert chart.endswith("chaos-mesh-2.6.3.tgz")
    assert "--version" not in argv
    assert "chaos-mesh/chaos-mesh" not in argv
