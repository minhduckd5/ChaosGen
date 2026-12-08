"""Run the Python suite only when something it depends on changed since the last full run.

The record (.suite-record.json, git-ignored) keeps a hash of every input of the suite: the source, the tests, their
data files, pytest.ini / requirements.txt / setup.py, the Python version and the installed packages. When all of them
match the last full run that passed, the run is skipped and the recorded result is shown instead.

  python scripts/suite_record.py status            # unchanged or changed, and which inputs changed
  python scripts/suite_record.py run               # full suite if anything changed (or the last run failed)
  python scripts/suite_record.py run --force       # full suite regardless

Run it with the interpreter that runs the tests (the venv): the installed packages are part of the hash.
Only full runs are recorded: a run of a few test files says nothing about the rest of the suite.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import importlib.util
import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RECORD = ROOT / ".suite-record.json"
LOG = ROOT / ".suite-record.log"
INPUTS = ("chaosgen", "tests", "pytest.ini", "requirements.txt", "setup.py")


def fingerprint() -> dict[str, str]:
    """sha256 per input file (tracked and untracked, never ignored), plus the interpreter and its packages."""
    listed = subprocess.run(["git", "ls-files", "-z", "-co", "--exclude-standard", "--", *INPUTS], cwd=ROOT,
                            capture_output=True, check=True).stdout.decode("utf-8").split("\0")
    files = {}
    for name in sorted(n for n in listed if n):
        path = ROOT / name
        if path.is_file():  # a deleted tracked file is listed until it is staged
            files[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    packages = sorted(f"{d.metadata['Name']}=={d.version}" for d in importlib.metadata.distributions() if d.metadata["Name"])
    files["<python>"] = sys.version
    files["<packages>"] = hashlib.sha256("\n".join(packages).encode()).hexdigest()
    return files


def digest(files: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def changes(old: dict[str, str], new: dict[str, str]) -> list[str]:
    return ([f"changed  {n}" for n in sorted(old.keys() & new.keys()) if old[n] != new[n]]
            + [f"added    {n}" for n in sorted(new.keys() - old.keys())]
            + [f"removed  {n}" for n in sorted(old.keys() - new.keys())])


def load() -> dict | None:
    try:
        return json.loads(RECORD.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def describe(record: dict) -> str:
    return f"{record['result']} at {record['finished_at']} on {record['git_head'][:8]}: {record['summary']}"


def status() -> int:
    record, files = load(), fingerprint()
    if record is None:
        print("no record yet: the next run is a full run")
        return 1
    diff = changes(record["files"], files)
    if not diff:
        print(f"unchanged since the last full run, {describe(record)}")
        return 0 if record["result"] == "passed" else 1
    print(f"{len(diff)} input(s) changed since the last full run ({describe(record)}):")
    print("\n".join(f"  {line}" for line in diff[:60]) + (f"\n  ... {len(diff) - 60} more" if len(diff) > 60 else ""))
    return 1


def run(force: bool) -> int:
    record, files = load(), fingerprint()
    if not force and record and record["result"] == "passed" and digest(record["files"]) == digest(files):
        print(f"skipped: nothing changed since the last full run, {describe(record)}")
        return 0
    # pytest.ini's addopts need pytest-cov; without it the run keeps everything else and says so in the record
    args = [] if importlib.util.find_spec("pytest_cov") else ["-o", "addopts="]
    workers = ["-n", "auto"] if importlib.util.find_spec("xdist") else []  # as CI runs it
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *workers, *args]
    started = time.time()
    with LOG.open("w", encoding="utf-8") as log:
        code = subprocess.run(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT).returncode
    text = LOG.read_text(encoding="utf-8", errors="replace")
    summary = next((line.strip("= ") for line in reversed(text.splitlines()) if re.search(r"\d+ (passed|failed|error)", line)),
                   f"no pytest summary (exit {code})")
    failed = re.findall(r"^(?:FAILED|ERROR) (\S+)", text, re.MULTILINE)
    if digest(fingerprint()) != digest(files):
        print(f"inputs changed while the suite ran, so nothing was recorded; result: {summary}")
        return code or 1
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    RECORD.write_text(json.dumps({
        "result": "passed" if code == 0 else "failed", "summary": summary, "failed": failed, "exit_code": code,
        "command": command[2:], "coverage_floor": not args, "git_head": head,
        "finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "seconds": round(time.time() - started),
        "files": files}, indent=1), encoding="utf-8")
    print(f"{'passed' if code == 0 else 'FAILED'} in {round(time.time() - started)}s: {summary}"
          + ("" if not args else " (no coverage floor: pytest-cov is not installed here)"))
    for test in failed:
        print(f"  {test}")
    print(f"log: {LOG}")
    return code


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    go = sub.add_parser("run")
    go.add_argument("--force", action="store_true", help="run even when nothing changed")
    ns = parser.parse_args()
    return status() if ns.cmd == "status" else run(ns.force)


if __name__ == "__main__":
    raise SystemExit(main())
