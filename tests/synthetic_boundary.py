"""Fail-closed Python audit boundary for repository synthetic verification.

This is an audited development harness, not an OS security sandbox. Production
paths remain forbidden even when tests deliberately use synthetic credential
strings in their own newly generated temporary files.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys

SOURCE_SUFFIXES = {".py", ".pyw", ".pyc", ".pyd", ".dll", ".so"}
TEXT_SOURCE_ROOTS = {"examples", "architecture", "labs", "chaosgen"}
TEXT_SOURCE_SUFFIXES = {".yaml", ".yml", ".md", ".sh", ".ps1", ".j2", ".jinja2"}


class SyntheticBoundary:
    def __init__(self, root: Path, run: Path, dependencies):
        self.root, self.run = root.resolve(), run.resolve()
        self.dependencies = tuple(path.resolve() for path in dependencies)
        self.stdlib = Path(sys.base_prefix).resolve()
        self.created_credentials: set[Path] = set()
        self.denials: list[dict] = []

    def deny(self, event, category):
        self.denials.append({"event": event, "category": category})
        raise PermissionError("Synthetic boundary denied " + category)

    def path(self, value):
        if isinstance(value, int):
            return None
        return Path(os.fsdecode(value)).resolve()

    def generated_path(self, value):
        path = self.path(value)
        if path is None or not path.is_relative_to(self.run):
            self.deny("mutation", "write outside synthetic run")
        return path

    def allowed_source(self, path):
        if not path.is_relative_to(self.root):
            return False
        parts = path.relative_to(self.root).parts
        if not parts:
            return False
        if path.suffix.lower() in SOURCE_SUFFIXES and parts[0] in {"chaosgen", "scripts", "tests"}:
            return True
        if len(parts) == 1 and path.name in {"pytest.ini", "requirements.txt", "README.md"}:
            return True
        if parts[0] in TEXT_SOURCE_ROOTS and path.suffix.lower() in TEXT_SOURCE_SUFFIXES:
            return True
        fixed = {
            "tests/fixtures/advisor/eligible-synthetic.json",
            "tests/fixtures/helm/official/chaos-mesh-2.6.3.tgz",
            "chaosgen/lab/assets/chaos-mesh-2.6.3.tgz",
            "architecture/phase2/pr4-cart.proto",
            "tests/fixtures/helm/chaos-mesh-label-fixture/Chart.yaml",
            "tests/fixtures/helm/chaos-mesh-label-fixture/values.yaml",
            "tests/fixtures/helm/chaos-mesh-label-fixture/templates/ownership-configmap.yaml",
        }
        return path.relative_to(self.root).as_posix() in fixed

    def hook(self, event, args):
        if event.startswith("socket."):
            self.deny(event, "network/process: network")
        if event.startswith("subprocess."):
            command = args[1] if len(args) > 1 else None
            if isinstance(command, str):
                import shlex
                command = [part.strip('"') for part in shlex.split(command, posix=False)]
            runner = str(self.root / "scripts/verify_repository_synthetic.py")
            common = (
                isinstance(command, (list, tuple)) and len(command) == 8
                and (args[0] is None or Path(args[0]).resolve() == Path(sys.executable).resolve())
                and (args[3] is None or args[3] == dict(os.environ))
                and Path(command[0]).resolve() == Path(sys.executable).resolve()
                and list(command[1:3]) == ["-I", "-S"]
                and Path(command[5]).resolve() == self.run
            )
            allowed = common and (
                (command[3] == runner and command[4] == "--lock-child"
                 and all(Path(x).resolve().is_relative_to(self.run) for x in command[6:]))
                or (command[3] == str(self.root / "scripts/reader_deadline_fixture.py")
                    and command[4] == "--fixture-child"
                    and command[6] in {"ok", "hang", "flood", "exit", "tree", "descendant", "noinput"}
                    and Path(command[7]).resolve().is_relative_to(self.run)))
            if not allowed:
                self.deny(event, "network/process: unapproved process")
            return
        if event in {"os.system", "os.spawn", "os.posix_spawn", "os.exec", "os.startfile"}:
            self.deny(event, "unapproved process")
        if event == "sqlite3.connect":
            if args[0] != ":memory:":
                self.generated_path(args[0])
            return
        if event in {"os.remove", "os.rmdir", "os.mkdir", "os.chmod", "os.utime", "shutil.rmtree"}:
            self.generated_path(args[0])
            return
        if event in {"os.rename", "os.link", "os.symlink"}:
            left, right = self.generated_path(args[0]), self.generated_path(args[1])
            if left in self.created_credentials:
                self.created_credentials.add(right)
            return
        if event in {"os.listdir", "os.scandir"}:
            path = self.path(args[0])
            if path is not None and not any(path.is_relative_to(base) for base in (self.root, self.run, self.stdlib, *self.dependencies)):
                self.deny(event, "external directory")
            return
        if event != "open" or isinstance(args[0], int):
            return
        path = self.path(args[0])
        if path == Path(os.devnull).resolve():
            return
        mode, flags = args[1], args[2]
        writing = (isinstance(mode, str) and any(x in mode for x in "wax+")) or (
            isinstance(flags, int) and bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC)))
        credential = path.name.lower().startswith(".env") or path.suffix.lower() in {".pem", ".key"}
        if path.is_relative_to(self.run):
            if credential:
                if writing:
                    self.created_credentials.add(path)
                elif path not in self.created_credentials:
                    self.deny(event, "protected: unproven credential fixture")
            return
        if writing:
            self.deny(event, "write outside synthetic run")
        lowered = path.as_posix().lower()
        if credential or any(part in lowered for part in ("/.ssh/", "/.kube/", "/secrets/", "/backups/", "prospective-holdout", "lab-domain-test-b", "baseline-attestation")):
            self.deny(event, "protected data")
        if any(path.is_relative_to(base) for base in self.dependencies) or path.is_relative_to(self.stdlib) or self.allowed_source(path):
            return
        self.deny(event, "non-source data")
