"""Negative boundary tests perform no external access before rejection."""
import os
from pathlib import Path
import socket
import subprocess
import sys

import pytest

from tests.synthetic_boundary import SyntheticBoundary


@pytest.fixture
def boundary(tmp_path):
    return SyntheticBoundary(Path(__file__).resolve().parents[1], tmp_path, [])


@pytest.mark.parametrize("event", ["socket.__new__", "socket.connect", "socket.getaddrinfo"])
def test_every_network_event_denied(boundary, event):
    with pytest.raises(PermissionError, match="network"):
        boundary.hook(event, ())


@pytest.mark.parametrize("relative", ["../escape.json", "../.env", "../baseline-attestation/raw.json"])
def test_external_mutation_denied_without_open(boundary, relative):
    with pytest.raises(PermissionError, match="outside synthetic run"):
        boundary.hook("open", (boundary.run / relative, "w", os.O_WRONLY))


def test_unknown_data_and_credentials_are_not_sources(boundary):
    for relative in ("scratch/copied-export.json", ".env", ".kube/config", "README.key"):
        with pytest.raises(PermissionError):
            boundary.hook("open", (boundary.root / relative, "r", os.O_RDONLY))
    assert not boundary.allowed_source(boundary.root)


def test_only_created_credential_fixtures_can_be_read(boundary):
    credential = boundary.run / ".env.synthetic"
    with pytest.raises(PermissionError, match="unproven credential"):
        boundary.hook("open", (credential, "r", os.O_RDONLY))
    boundary.hook("open", (credential, "w", os.O_WRONLY))
    boundary.hook("open", (credential, "r", os.O_RDONLY))


def test_rename_cannot_escape_run(boundary):
    with pytest.raises(PermissionError):
        boundary.hook("os.rename", (boundary.run / "a", boundary.run / "../b"))


def test_sqlite_cannot_open_external_database(boundary):
    boundary.hook("sqlite3.connect", (":memory:",))
    boundary.hook("sqlite3.connect", (str(boundary.run / "synthetic.db"),))
    with pytest.raises(PermissionError):
        boundary.hook("sqlite3.connect", (str(boundary.root / "private.db"),))


def test_arbitrary_child_and_shell_are_denied(boundary):
    with pytest.raises(PermissionError):
        boundary.hook("subprocess.Popen", (sys.executable, [sys.executable, "-c", "pass"], None, None))
    child = [sys.executable, "-I", "-S", str(boundary.root / "scripts/verify_repository_synthetic.py"),
             "--lock-child", str(boundary.run), str(boundary.run / "lock"), str(boundary.run / "ready")]
    boundary.hook("subprocess.Popen", (sys.executable, child, None, None))
    boundary.hook("subprocess.Popen", (None, child, None, None))
    with pytest.raises(PermissionError):
        boundary.hook("subprocess.Popen", (None, child, None, {"UNREVIEWED": "fixture"}))
    with pytest.raises(PermissionError):
        boundary.hook("subprocess.Popen", ("cmd.exe", child, None, None))
    child[-1] = str(boundary.run / "../escape")
    with pytest.raises(PermissionError):
        boundary.hook("subprocess.Popen", (sys.executable, child, None, None))


@pytest.mark.skipif(not getattr(sys, "_repository_synthetic_guard", False), reason="Requires installed repository boundary")
def test_installed_boundary_blocks_real_apis_and_native_lock(tmp_path):
    from chaosgen.storage import atomic_io
    with pytest.raises(PermissionError):
        socket.getaddrinfo("synthetic.invalid", 1)
    with pytest.raises(PermissionError):
        subprocess.Popen([sys.executable, "-c", "pass"])
    with pytest.raises(PermissionError):
        atomic_io._open_windows_lock(Path(__file__).resolve().parents[1] / "unadmitted.lock")
