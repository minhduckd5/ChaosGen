"""Full Python synthetic suite + unchanged repository coverage gate.

Use an existing interpreter with -I -S and --dependencies pointing at existing
site-packages. No dependencies are acquired. A fresh run retains all failures.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]


def configure_environment(run, dependencies):
    keep = {key: os.environ[key] for key in ("SystemRoot", "WINDIR", "COMSPEC", "PATHEXT", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS", "OS") if key in os.environ}
    os.environ.clear()
    os.environ.update(keep)
    os.environ.update({
        "PATH": str(Path(sys.base_prefix)) + os.pathsep + str(Path(sys.executable).parent),
        "APPDATA": str(run / "appdata"), "LOCALAPPDATA": str(run / "localappdata"),
        "USERPROFILE": str(run / "profile"), "HOME": str(run / "profile"),
        "XDG_CONFIG_HOME": str(run / "config"), "XDG_CACHE_HOME": str(run / "cache"),
        "TEMP": str(run), "TMP": str(run), "MPLCONFIGDIR": str(run / "matplotlib"),
        "CHAOSGEN_AUDIT_LOG": str(run / "audit.jsonl"), "QT_QPA_PLATFORM": "offscreen",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "PYTHONDONTWRITEBYTECODE": "1",
        "COVERAGE_FILE": str(run / ".coverage"),
        "REPOSITORY_SYNTHETIC_DEPENDENCIES": json.dumps([str(path) for path in dependencies]),
    })
    tempfile.tempdir = str(run)
    sys.dont_write_bytecode = True
    sys.path[:0] = [str(ROOT), *[str(path) for path in dependencies]]


def install_boundary(run, dependencies):
    from tests.synthetic_boundary import SyntheticBoundary
    boundary = SyntheticBoundary(ROOT, run, dependencies)
    sys.addaudithook(boundary.hook)
    # Native CreateFileW is not intercepted by Python's open audit event.
    from chaosgen.storage import atomic_io
    original = atomic_io._open_windows_lock
    def guarded_lock(path):
        boundary.generated_path(path)
        return original(path)
    atomic_io._open_windows_lock = guarded_lock
    sys._lab_domain_synthetic_guard = True
    sys._repository_synthetic_guard = True
    sys._repository_synthetic_run = str(run)
    return boundary


def install_in_memory_event_loop():
    # ASGI TestClient needs cross-thread wakeups. Avoid its normal socketpair,
    # using a bounded polling selector instead; no socket creation is admitted.
    import asyncio
    import selectors
    class PollingSelector(selectors.SelectSelector):
        def select(self, timeout=None):
            wait = 0.01 if timeout is None else min(max(timeout, 0), 0.01)
            if not self.get_map():
                time.sleep(wait)
                return []
            return super().select(wait)
    class InMemoryLoop(asyncio.SelectorEventLoop):
        def __init__(self):
            super().__init__(selector=PollingSelector())
        def _make_self_pipe(self):
            self._ssock = self._csock = None
        def _close_self_pipe(self):
            pass
        def _write_to_self(self):
            pass
    class Policy(asyncio.DefaultEventLoopPolicy):
        def new_event_loop(self):
            return InMemoryLoop()
    asyncio.set_event_loop_policy(Policy())


def install_absent_tool_fixtures():
    # Preserve fallback semantics without probing installed kubectl/Docker.
    # Tests mocking subprocess.run still replace this fixture normally.
    import subprocess
    original = subprocess.run
    def run(command, *args, **kwargs):
        if command in (["kubectl", "version", "--client"], ["docker", "version"]):
            raise FileNotFoundError("External tool absent in synthetic fixture")
        return original(command, *args, **kwargs)
    subprocess.run = run


class EvidenceStream:
    def __init__(self, original, file):
        self.original, self.file, self.size = original, file, 0
    def write(self, value):
        self.size += len(value.encode("utf-8"))
        if self.size > 8 * 2**20:
            raise RuntimeError("Synthetic output byte budget exceeded")
        self.file.write(value)
        return self.original.write(value)
    def flush(self):
        self.file.flush()
        self.original.flush()
    def isatty(self):
        return False


class EvidencePlugin:
    def __init__(self, run, boundary):
        self.run, self.boundary = run, boundary
        self.results = {"passed": 0, "failed": 0, "skipped": 0, "errors": 0}
        self.skips, self.failures = [], []
        self.collected = 0

    def pytest_configure(self, config):
        import pytest
        selected = config.getoption("cov_source")
        threshold = config.getoption("cov_fail_under")
        active = config.pluginmanager.get_plugin("_cov") is not None
        (self.run / "gate-config.json").write_text(json.dumps({
            "coverage_source": selected, "coverage_threshold": threshold,
            "coverage_plugin_active": active, "config_file": str(config.inipath)
        }, indent=2), encoding="utf-8")
        if selected != ["chaosgen"] or threshold != 70 or not active:
            raise pytest.UsageError("Unchanged full coverage gate must be active")

    def pytest_collection_modifyitems(self, items):
        import pytest
        self.collected = len(items)
        for item in items:
            if "/environments/" in item.path.as_posix():
                item.add_marker(pytest.mark.skip(reason="Synthetic mode: service/process/network integration excluded"))
            if item.name == "test_official_chart_2_6_3_ownership_on_inventory_resources":
                item.add_marker(pytest.mark.skip(reason="Synthetic mode: external helm process not admitted; chart proof pending"))

    def pytest_collectreport(self, report):
        if report.failed:
            self.results["errors"] += 1
            self.failures.append({"nodeid": report.nodeid, "phase": "collection"})
        elif report.skipped:
            self.results["skipped"] += 1
            self.skips.append({"nodeid": report.nodeid, "reason": str(report.longrepr)})

    def pytest_runtest_logreport(self, report):
        if report.passed and report.when == "call":
            self.results["passed"] += 1
        elif report.failed:
            key = "failed" if report.when == "call" else "errors"
            self.results[key] += 1
            self.failures.append({"nodeid": report.nodeid, "phase": report.when})
        elif report.skipped:
            self.results["skipped"] += 1
            self.skips.append({"nodeid": report.nodeid, "reason": str(report.longrepr)})
        if report.failed:
            with (self.run / "failures.txt").open("a", encoding="utf-8") as output:
                output.write(report.nodeid + "\n" + str(report.longrepr) + "\n")

    def pytest_sessionfinish(self, session, exitstatus):
        value = {"schema": "repository-synthetic-verification/1", "provenance": "generated_synthetic_only",
                 "exit_status": int(exitstatus), "collected": self.collected, **self.results,
                 "skips": self.skips, "failures": self.failures, "denied_operations": self.boundary.denials,
                 "coverage_threshold": 70, "coverage_source": "entire chaosgen package",
                 "network_allowed": False, "real_data_allowed": False,
                 "os_sandbox": False, "asgi_io": "in-memory with polling wakeups"}
        (self.run / "verification.json").write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def main():
    if not sys.flags.isolated or not sys.flags.no_site:
        raise SystemExit("Launch with -I -S; site startup is not admitted")
    child = len(sys.argv) > 1 and sys.argv[1] == "--lock-child"
    if child:
        if len(sys.argv) != 5:
            raise SystemExit("Fixed lock-child arguments required")
        run = Path(sys.argv[2]).resolve()
        dependencies = [Path(path).resolve() for path in json.loads(os.environ["REPOSITORY_SYNTHETIC_DEPENDENCIES"])]
        if run.parent != ROOT / "scratch" or not run.name.startswith("repo-synthetic-") or not run.is_dir():
            raise SystemExit("Child run must be the parent's generated evidence directory")
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--dependencies", type=Path, action="append", required=True)
        parser.add_argument("--collect-only", action="store_true")
        parser.add_argument("--target", type=Path, action="append", default=[],
                            help="Diagnostic source tests only; cannot count as a full repository gate")
        parser.add_argument("--diagnostic-maxfail", type=int, default=0,
                            help="Stop a diagnostic run early; never counts as a full gate")
        args = parser.parse_args()
        targets = [path.resolve() for path in args.target]
        if any(not path.is_relative_to(ROOT / "tests") or path.suffix != ".py" or not path.is_file() for path in targets):
            raise SystemExit("Explicit repository Python test source required")
        dependencies = [path.resolve() for path in args.dependencies]
        if any(not path.is_dir() or path.name != "site-packages" for path in dependencies):
            raise SystemExit("Existing site-packages directory required")
        (ROOT / "scratch").mkdir(exist_ok=True)
        run = Path(tempfile.mkdtemp(prefix="repo-synthetic-", dir=ROOT / "scratch")).resolve()
    configure_environment(run, dependencies)
    boundary = install_boundary(run, dependencies)
    if child:
        lock, ready = (boundary.generated_path(value) for value in sys.argv[3:])
        import socket
        try:
            socket.getaddrinfo("synthetic.invalid", 1)
        except PermissionError:
            pass
        else:
            raise RuntimeError("Child network denial failed")
        from chaosgen.storage.atomic_io import ExclusiveFileLock
        with ExclusiveFileLock(lock):
            ready.write_text("ready", encoding="utf-8")
            time.sleep(60)
        return 0
    install_in_memory_event_loop()
    install_absent_tool_fixtures()
    import socket
    socket.gethostname = lambda: "synthetic-host"
    import pytest
    command = ["-c", str(ROOT / "pytest.ini"), "-p", "pytest_cov.plugin", "-p", "anyio.pytest_plugin",
               "-p", "no:cacheprovider", "-q", "--tb=short",
               "--basetemp", str(run / "pytest"), "--cov-report=json:" + str(run / "coverage.json"),
               "--junitxml=" + str(run / "junit.xml"), *[str(path) for path in (targets or [ROOT / "tests"])]]
    if args.collect_only:
        command.append("--collect-only")
    if args.diagnostic_maxfail:
        if args.diagnostic_maxfail < 1:
            raise SystemExit("Positive diagnostic maxfail required")
        command.append("--maxfail=" + str(args.diagnostic_maxfail))
    print("Synthetic run:", run, flush=True)
    old_stdout, old_stderr = sys.stdout, sys.stderr
    plugin = EvidencePlugin(run, boundary)
    with (run / "pytest-output.txt").open("w", encoding="utf-8") as output:
        sys.stdout = EvidenceStream(old_stdout, output)
        sys.stderr = EvidenceStream(old_stderr, output)
        try:
            result = pytest.main(command, plugins=[plugin])
        except Exception as exc:
            import traceback
            (run / "startup-failure.txt").write_text(traceback.format_exc(), encoding="utf-8")
            (run / "verification.json").write_text(json.dumps({
                "schema": "repository-synthetic-verification/1", "exit_status": 1,
                "startup_failure": type(exc).__name__, "denied_operations": boundary.denials,
                "full_gate_passed": False}, indent=2), encoding="utf-8")
            result = 1
            print("BLOCKED: synthetic startup " + type(exc).__name__)
        finally:
            sys.stdout, sys.stderr = old_stdout, old_stderr
    print("Retained synthetic evidence:", run, flush=True)
    receipt_path = run / "verification.json"
    if receipt_path.exists():
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        coverage_path = run / "coverage.json"
        percent = (json.loads(coverage_path.read_text(encoding="utf-8"))["totals"]["percent_covered"]
                   if coverage_path.exists() else None)
        receipt.update({
            "collect_only": args.collect_only, "diagnostic_maxfail": args.diagnostic_maxfail,
            "diagnostic_targets": [str(path.relative_to(ROOT)) for path in targets],
            "coverage_percent": percent,
            "full_gate_passed": not args.collect_only and not args.diagnostic_maxfail and not targets
            and int(result) == 0 and percent is not None and percent >= 70,
            "python": sys.version, "interpreter": sys.executable,
            "dependencies": [str(path) for path in dependencies], "pytest_version": pytest.__version__,
            "code_sha256": {
                str(path.relative_to(ROOT)).replace("\\", "/"): hashlib.sha256(path.read_bytes()).hexdigest()
                for group in ("chaosgen", "scripts", "tests") for path in sorted((ROOT / group).rglob("*.py"))
            },
            "pytest_ini_sha256": hashlib.sha256((ROOT / "pytest.ini").read_bytes()).hexdigest(),
        })
        receipt_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return result


if __name__ == "__main__":
    raise SystemExit(main())
