"""Run the bounded lab-domain suite with network/process/data access denied.

Launch with Python -I -S: dependency .pth startup files are not executed. Existing
site-packages are explicitly supplied; no installation or dependency acquisition.
The guard is verification isolation, not a live transport security boundary.
"""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
DEPENDENCIES = Path("H:/Project/AIO-Chaos-Tool/.venv/Lib/site-packages").resolve()
(ROOT / "scratch").mkdir(exist_ok=True)
RUN = Path(tempfile.mkdtemp(prefix="lab-domain-synthetic-", dir=ROOT / "scratch")).resolve()
sys.path[:0] = [str(ROOT), str(DEPENDENCIES)]
os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
os.environ["APPDATA"] = str(RUN / "config")
os.environ["CHAOSGEN_AUDIT_LOG"] = str(RUN / "audit_events.jsonl")
os.environ["TEMP"] = os.environ["TMP"] = str(RUN)
tempfile.tempdir = str(RUN)
CODE_SUFFIXES = {".py", ".pyc", ".pyd", ".dll", ".so", ".ini", ".cfg"}


def guard(event, args):
    if (
        (
            event.startswith(("socket.", "subprocess."))
            or event in {"os.system", "os.spawn", "os.posix_spawn", "os.exec"}
        )
    ):
        raise PermissionError("Synthetic guard denies network/process access")
    if event != "open" or isinstance(args[0], int):
        return
    path = Path(args[0]).resolve()
    if path == Path(os.devnull).resolve():
        return
    lowered = path.as_posix().lower()
    if (
        (
            path.name.lower().startswith(".env")
            or path.suffix.lower() in {".pem", ".key"}
            or any(
                part in lowered for part in (
                    "/.ssh/",
                    "/.kube/",
                    "/secrets/",
                    "/backups/",
                    "/sensitive/",
                    "prospective-holdout",
                    "baseline-attestation",
                    "lab-domain-test-b"
                )
            )
        )
    ):
        raise PermissionError("Synthetic guard denies protected file access")
    mode, flags = args[1], args[2]
    writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
        isinstance(flags, int)
        and bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC))
    )
    if path.is_relative_to(RUN):
        return
    if writing:
        raise PermissionError("Synthetic guard permits writes only in its run folder")
    if path.is_relative_to(DEPENDENCIES) or path.is_relative_to(Path(sys.base_prefix).resolve()):
        return
    if path.is_relative_to(ROOT) and path.suffix.lower() in CODE_SUFFIXES:
        return
    raise PermissionError("Synthetic guard denies data outside source/run/dependencies")


sys.addaudithook(guard)
sys._lab_domain_synthetic_guard = True
sys.dont_write_bytecode = True

import pytest

TARGETS = (
    "test_lab_domain_demo_consumer.py",
    "test_lab_domain_nar.py",
    "test_lab_domain_observer.py",
    "test_lab_domain_source.py",
    "test_lab_domain_metadata.py",
    "test_lab_domain_runner.py",
    "test_lab_domain_window.py",
    "test_lab_domain_transform.py",
    )
requested = sys.argv[1:] or list(TARGETS)
if any(name not in TARGETS for name in requested):
    raise SystemExit("Only the reviewed synthetic target list is permitted")
result = pytest.main(
    [
        "-o",
        "addopts=",
        "-p",
        "no:cacheprovider",
        "-q",
        "--basetemp",
        str(RUN / "pytest"),
        *[str(ROOT / "tests" / name) for name in requested]
    ]
)
print("Synthetic evidence directory:", RUN)
raise SystemExit(result)
