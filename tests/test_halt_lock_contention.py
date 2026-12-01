"""HALT vs mutating_lock contention + orphan sweep honesty (G0–G3).

G0: MutatingLockDep is one process-global ``app.state.mutating_lock`` shared by
HALT, approve/direct-run, and PUT /v1/secrets (create_app / get_mutating_lock).
"""

from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from chaosgen.api.app import create_app
from chaosgen.api.routes import control as control_routes
from chaosgen.api.routes import pending as pending_routes
from chaosgen.api.routes import secrets as secrets_routes
from chaosgen.orchestrator import ChaosOrchestrator
from chaosgen.schemas.faults import (
    ChaosExperiment,
    FaultType,
    ProcessFaultSpec,
    TargetSpec,
    TargetType,
)
from chaosgen.storage.orphan_store import read_orphans, sweep_orphans

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402


def _exp(name: str = "halt-contention") -> ChaosExperiment:
    return ChaosExperiment(
        name=name,
        target=TargetSpec(type=TargetType.SERVICE, name="frontend", namespace="default"),
        faults=[ProcessFaultSpec(fault_type=FaultType.PROCESS_KILL, duration="30s")],
        rollback=True,
    )


@pytest.fixture
def orch() -> ChaosOrchestrator:
    return ChaosOrchestrator()


@pytest.fixture
def lock() -> threading.Lock:
    return threading.Lock()


@pytest.fixture
def client(orch: ChaosOrchestrator, lock: threading.Lock) -> TestClient:
    app = create_app(orchestrator=orch, mutating_lock=lock)
    with TestClient(app) as test_client:
        yield test_client


class TestMutatingLockIdentity:
    def test_halt_run_and_secrets_share_app_lock(self, client: TestClient):
        app = client.app
        from chaosgen.api.deps import get_mutating_lock
        from starlette.requests import Request

        scope = {
            "type": "http",
            "app": app,
            "headers": [],
            "method": "GET",
            "path": "/",
            "query_string": b"",
            "server": ("test", 80),
            "client": ("test", 123),
            "scheme": "http",
        }
        req = Request(scope)
        assert get_mutating_lock(req) is app.state.mutating_lock


class TestHaltLockContention:
    def test_halt_accepted_while_approve_runs_outside_lock(
        self, orch: ChaosOrchestrator, lock: threading.Lock
    ):
        """G1/G2: cancel accepted before long approve finishes."""
        injection_started = threading.Event()
        release_injection = threading.Event()
        cancel_seen = threading.Event()

        def _blocking_approve(_index: int = 0, **_kwargs):
            injection_started.set()
            # Poll cancel the way real injection should
            deadline = time.time() + 10.0
            while time.time() < deadline:
                if orch.cancellation_requested():
                    cancel_seen.set()
                    release_injection.set()
                    return {"ran": True, "outcome": "ABORTED", "reason": "halted"}
                if release_injection.wait(timeout=0.05):
                    break
            return {"ran": True, "outcome": "PASS", "reason": None}

        orch.arm_and_run = _blocking_approve  # type: ignore[method-assign]
        orch.halt_active_experiment = lambda: {  # type: ignore[method-assign]
            "ctk_aborted": False,
            "cancel_requested": True,
        }

        halt_accepted = threading.Event()
        halt_waited: dict[str, float] = {}

        def _approve_route():
            return pending_routes.arm_pending(
                orch=orch,
                lock=lock,
                operator="approver",
                _=None,
                index=0,
                expected_scenario_id="0" * 64,
            )

        def _halt_route():
            assert injection_started.wait(timeout=5.0)
            t0 = time.monotonic()
            out = control_routes.halt(
                orch=orch,
                lock=lock,
                operator="halter",
                _=None,
                target_scope="global",
            )
            halt_waited["s"] = time.monotonic() - t0
            halt_accepted.set()
            return out

        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_a = pool.submit(_approve_route)
            fut_h = pool.submit(_halt_route)
            assert injection_started.wait(timeout=5.0)
            assert halt_accepted.wait(timeout=5.0)
            assert cancel_seen.wait(timeout=2.0)
            release_injection.set()
            approve_body = fut_a.result(timeout=10)
            halt_body = fut_h.result(timeout=10)

        assert halt_waited["s"] < 1.0
        assert halt_body.get("cancel_requested") is True
        assert halt_body.get("path_used") == "api_halt"
        assert approve_body.get("outcome") == "ABORTED"

    def test_secrets_put_not_blocked_by_claimed_run(
        self, orch: ChaosOrchestrator, lock: threading.Lock, monkeypatch, tmp_path: Path
    ):
        """Shared lock must stay free for secrets while execution runs outside lock. The secrets file is the
        temporary one from conftest._isolate_secrets (CHAOSGEN_SECRETS_DIR was never read, so this wrote the
        operator's real key until 2026-12-01)."""
        from chaosgen.config import secrets as secrets_module

        assert "secrets-home" in str(secrets_module._ENV_FILE)
        run_started = threading.Event()
        release_run = threading.Event()
        secrets_done = threading.Event()
        secrets_waited: dict[str, float] = {}

        def _blocking_approve(_index: int = 0, **_kwargs):
            run_started.set()
            assert release_run.wait(timeout=10.0)
            return {"ran": True, "outcome": "PASS", "reason": None}

        orch.arm_and_run = _blocking_approve  # type: ignore[method-assign]

        def _approve():
            return pending_routes.arm_pending(
                orch=orch, lock=lock, operator="approver", _=None, index=0, expected_scenario_id="0" * 64
            )

        def _secrets():
            assert run_started.wait(timeout=5.0)
            t0 = time.monotonic()
            secrets_routes.put_secrets(
                body={"OPENAI_API_KEY": "sk-test-not-real"},
                orch=orch,
                lock=lock,
                operator="secrets-op",
                _=None,
            )
            secrets_waited["s"] = time.monotonic() - t0
            secrets_done.set()

        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_a = pool.submit(_approve)
            fut_s = pool.submit(_secrets)
            assert secrets_done.wait(timeout=5.0)
            release_run.set()
            fut_a.result(timeout=10)
            fut_s.result(timeout=10)

        assert secrets_waited["s"] < 1.0


class TestOrphanSweepHonesty:
    def test_api_orphan_sweep_retains_ledger(self, client: TestClient, tmp_path: Path, monkeypatch):
        path = tmp_path / "orphan_resources.json"
        monkeypatch.setattr(
            "chaosgen.storage.orphan_store.DEFAULT_ORPHAN_PATH", path
        )
        path.write_text(
            json.dumps([{"id": "keep-me", "cleanup": "pending"}]),
            encoding="utf-8",
        )
        resp = client.post(
            "/v1/orphan-sweep?older_than_seconds=0",
            headers={"X-Operator-Name": "api-tester"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["swept"] is False
        assert body["cleanup_supported"] is False
        assert body["records_retained"] == 1
        assert json.loads(path.read_text(encoding="utf-8"))[0]["id"] == "keep-me"

    def test_legacy_sweep_helper_still_wipes_file(self, tmp_path: Path, monkeypatch):
        """Document legacy helper; API must not call it for honesty."""
        path = tmp_path / "orphan_resources.json"
        monkeypatch.setattr(
            "chaosgen.storage.orphan_store.DEFAULT_ORPHAN_PATH", path
        )
        path.write_text(json.dumps([{"id": "x"}]), encoding="utf-8")
        removed = sweep_orphans(custom_path=path, older_than_seconds=3600)
        assert len(removed) == 1
        assert read_orphans(custom_path=path) == []


class TestDeadMansSwitchSelfJoin:
    def test_stop_from_monitor_thread_does_not_raise(self):
        from chaosgen.safety.monitor import DeadMansSwitch

        started = threading.Event()
        dms = DeadMansSwitch(
            check_fn=lambda: False,
            trigger_fn=lambda: None,
            interval=1,
        )

        def _trigger():
            started.set()
            dms.stop()  # called from monitor thread via failure path

        dms.trigger_fn = _trigger
        dms.start()
        assert started.wait(timeout=3.0)
        # Second stop from outside must remain idempotent
        dms.stop()
