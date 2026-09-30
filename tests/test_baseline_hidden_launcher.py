"""The Windows baseline launcher must hide console subprocesses."""

import runpy
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest


@pytest.mark.skipif(sys.platform != "win32", reason="Windows console flags only")
def test_hidden_launcher_applies_to_kubectl_and_ssh(monkeypatch):
    # MODIFIED: pythonw has no window, but its console children need explicit flags.
    launcher = runpy.run_path(
        str(Path(__file__).resolve().parents[1] / "scripts/baseline_attest_hidden.pyw"),
        run_name="baseline_hidden_test",
    )
    original_run = Mock()
    monkeypatch.setattr(subprocess, "run", original_run)
    launcher["_hide_child_consoles"]()

    for command in (["kubectl", "get", "pods"], ["ssh", "example"]):
        subprocess.run(command, capture_output=True)
        args, kwargs = original_run.call_args
        assert args[0] == command
        assert kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW
        assert kwargs["startupinfo"].dwFlags & subprocess.STARTF_USESHOWWINDOW
        assert kwargs["startupinfo"].wShowWindow == subprocess.SW_HIDE
