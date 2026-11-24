"""Isolated fake-only Advisor CLI. No server, credential or real inference mode."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True


class OfflineBoundary:
    """Fail-closed Python audit hook, not an OS sandbox claim."""

    def __init__(self, output: Path, fixture: Path):
        self.output, self.fixture = output.resolve(), fixture.resolve()
        self.denied: list[str] = []

    def hook(self, event, args):
        if event in (
            "socket.connect",
            "socket.getaddrinfo",
            "subprocess.Popen",
            "os.system",
        ):
            self.denied.append(event)
            raise PermissionError("Sandbox prohibits network/subprocess")
        if (
            event != "open"
            or not args
            or not isinstance(args[0], (str, bytes, os.PathLike))
        ):
            return
        path = Path(os.fsdecode(args[0])).resolve()
        normalized = path.as_posix().lower()
        mode, flags = args[1], args[2]
        writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
            isinstance(flags, int)
            and bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT))
        )
        secret = path.name.lower().startswith(".env") or any(
            part in normalized
            for part in ("/.ssh/", "/secrets/", "/backups/", "/sensitive/")
        )
        protected = (
            "/scratch/" in normalized
            and path != self.fixture
            and not path.is_relative_to(self.output)
        )
        if secret or protected or (writing and not path.is_relative_to(self.output)):
            self.denied.append(path.name)
            raise PermissionError("Sandbox data/write boundary rejected path")


def run(output: Path, *, demo_a=False):
    output = output.resolve()
    if not output.is_relative_to(
        (ROOT / "scratch/advisor-sandbox-mock-20261009").resolve()
    ):
        raise ValueError("Output must be inside the isolated mock evidence directory")
    if output.exists():
        raise ValueError("Use a fresh evidence directory; no silent rerun or overwrite")
    output.mkdir(parents=True)
    fixture = (
        ROOT
        / "scratch/lab-domain-backend-diagnostic-20261009/followup-drafts/advisor-fixture-v1.json"
    )
    boundary = OfflineBoundary(output, fixture)
    sys.addaudithook(boundary.hook)

    from chaosgen.advisor.compiler import RunnableScenarioCompiler
    from chaosgen.advisor.sandbox import (
        BoundedFakeProvider,
        FakeTransport,
        SandboxAbort,
        run_fixture,
        success_replies,
    )
    from chaosgen.advisor.scenario_generator import ScenarioGenerator
    from chaosgen.advisor.target_inventory import TargetSnapshot
    from chaosgen.config.settings import ChaosGenSettings, EvaluationSettings
    from chaosgen.schemas.faults import FaultType
    from chaosgen.schemas.scenarios import CompileStatus
    from chaosgen.ucal.capability import annotate_experiments_readiness

    settings = ChaosGenSettings(
        evaluation=EvaluationSettings(
            target_criteria={
                "sandbox/frontend": {"http_health": "http://frontend.invalid/health"},
            }
        )
    )
    settings.safety.target_roles = {"sandbox/frontend": "application"}
    settings.inject.enabled = True
    settings.history.enabled = False

    class SyntheticCompiler(RunnableScenarioCompiler):
        def _snapshot_for(self, hypothesis, available_targets):
            if hypothesis.target_hint != "frontend":
                raise ValueError("Synthetic inventory has only frontend")
            return TargetSnapshot(
                connect_id="synthetic",
                cluster_fingerprint="synthetic-only",
                namespace="sandbox",
                kind="Deployment",
                name="frontend",
                uid="synthetic-deployment",
                resource_version="1",
                selector={"synthetic": "frontend"},
                pod_uids=("synthetic-pod",),
                owner_uids=("synthetic-deployment",),
                captured_at=datetime(2026, 10, 9, tzinfo=timezone.utc),
            )

    def synthetic_capabilities(experiments, **kwargs):
        # Every callback is explicit; none of the settings-backed live defaults run.
        annotate_experiments_readiness(
            experiments,
            settings=kwargs["settings"],
            list_crds=lambda: ["stresschaos.chaos-mesh.org"],
            check_controller=lambda: True,
            check_run_rbac=lambda: True,
            check_run_rbac_for_fault=lambda fault: (
                fault == FaultType.RESOURCE_EXHAUSTION
            ),
            target_resolvable=True,
            resolve_target=lambda experiment: True,
        )

    compiler = SyntheticCompiler(
        settings=settings, generator=ScenarioGenerator(confidence_threshold=0.6)
    )

    def compile_hypothesis(hypothesis):
        # The production module has no readiness DI. This patch lives exclusively
        # in this standalone one-thread process, never in the imported HTTP app.
        with patch(
            "chaosgen.advisor.compiler.annotate_experiments_readiness",
            synthetic_capabilities,
        ):
            result, experiment = compiler.compile_one(hypothesis)
        if result.status != CompileStatus.READY or experiment is None:
            raise SandboxAbort("Real compiler rejected synthetic capability fixture")
        if experiment.target_snapshot["uid"] != "synthetic-deployment":
            raise SandboxAbort("Synthetic compiler inventory mismatch")
        # Do not serialize executable faults/selector/export into the temporary queue.
        return {
            "status": "SANDBOX_READY",
            "target": "frontend",
            "inventory": "synthetic",
        }

    provider = BoundedFakeProvider(FakeTransport(success_replies()))
    try:
        report = run_fixture(
            fixture.read_bytes(),
            provider=provider,
            compile_hypothesis=compile_hypothesis,
            demo_a=demo_a,
        )
    except SandboxAbort as exc:
        report = {
            "status": "stopped",
            "reason": str(exc),
            "audit": provider.audit,
            "execution_authorized": False,
            "real_provider_called": False,
        }
    report["code_sha256"] = {
        str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in (
            Path(__file__),
            ROOT / "chaosgen/advisor/sandbox.py",
            ROOT / "chaosgen/advisor/compiler.py",
            ROOT / "chaosgen/advisor/llm_advisor.py",
            ROOT / "chaosgen/advisor/scenario_describer.py",
            ROOT / "chaosgen/ml/gatekeeper.py",
            ROOT / "chaosgen/ucal/capability.py",
        )
    }
    report["versions"] = {
        "python": platform.python_version(),
        "pydantic": importlib.metadata.version("pydantic"),
    }
    report["denied_operations"] = boundary.denied
    report["guard_scope"] = "Python audit hook; not OS sandbox; fake transport only"
    target = output / "report.json"
    target.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    (output / "report.sha256").write_text(
        hashlib.sha256(target.read_bytes()).hexdigest(), encoding="ascii"
    )
    print(json.dumps({"status": report["status"], "report": str(target)}))
    return 0 if report["status"] == "mock_pass" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--demo-a",
        action="store_true",
        help="Owner-approved, visibly marked synthetic bypass context",
    )
    args = parser.parse_args()
    raise SystemExit(run(args.output, demo_a=args.demo_a))
