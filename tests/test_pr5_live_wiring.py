"""PR5 live wiring — ownership cleanup failure paths + HITL concurrency."""

from __future__ import annotations

import json
import subprocess
import threading
from dataclasses import replace
from pathlib import Path
from typing import Any

from chaosgen.lab.pr4_orchestrator import RunVerdict
from chaosgen.lab.pr4_scenario import PinnedEndpoint
from chaosgen.lab.pr5_cpu_probe import CpuSample
from chaosgen.lab.pr5_live import (
    LiveBinding,
    bound_kubectl_argv,
    build_live_pr5_orchestrator,
    evaluate_cleanup_preconditions,
    live_wiring_manifest,
)
from chaosgen.lab.pr5_measure import main as measure_main
from chaosgen.lab.pr5_scenario import load_pr5_scenario

ROOT = Path(__file__).resolve().parents[1]
SCENARIO = ROOT / "architecture" / "phase2" / "pr5-scenario.yaml"

CR_UID = "cr-uid-owned-1"
RUN_ID = "run-pr5-test-1"


def _pin() -> PinnedEndpoint:
    return PinnedEndpoint(
        pod_name="cartservice-776d548597-57gdf",
        pod_uid="ac8c21d8-11a0-447f-a9ae-21f3a3c9d38d",
        pod_ip="10.42.2.51",
        port=7070,
    )


def _owned_doc(
    *,
    uid: str = CR_UID,
    run_id: str = RUN_ID,
    all_injected: bool = True,
    name: str = "aio-pr5-cartservice-cpu-stress",
) -> dict:
    pin = _pin()
    return {
        "apiVersion": "chaos-mesh.org/v1alpha1",
        "kind": "StressChaos",
        "metadata": {
            "name": name,
            "namespace": "default",
            "uid": uid,
            "labels": {
                "chaosgen.io/owned-by": "aio",
                "chaosgen.io/run-id": run_id,
                "chaosgen.io/pinned-pod-uid": pin.pod_uid,
            },
            "annotations": {
                "chaosgen.io/pinned-pod-name": pin.pod_name,
                "chaosgen.io/pinned-pod-ip": pin.pod_ip,
            },
        },
        "spec": {
            "selector": {"pods": {"default": [pin.pod_name]}},
        },
        "status": {
            "conditions": [
                {"type": "Selected", "status": "True"},
                {
                    "type": "AllInjected",
                    "status": "True" if all_injected else "False",
                },
                {"type": "AllRecovered", "status": "False"},
            ],
            "experiment": {
                "containerRecords": [
                    {
                        # Live StressChaos shape (not NetworkChaos instances).
                        "id": f"default/{pin.pod_name}/server",
                        "phase": "Injected" if all_injected else "Not Injected/Wait",
                        "injectedCount": 1 if all_injected else 0,
                    }
                ]
            },
        },
    }


def _declared(name: str = "aio-pr5-cartservice-cpu-stress") -> dict[str, str]:
    return {
        "kind": "StressChaos",
        "name": name,
        "namespace": "default",
        "source": "test_declared_manifest",
    }


class _FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += max(0.0, float(s))


def _binding(tmp_path: Path) -> LiveBinding:
    kc = tmp_path / "kubeconfig"
    kc.write_text("apiVersion: v1\n", encoding="utf-8")
    return LiveBinding(
        kubeconfig=str(kc),
        context="lab-ctx",
        profile_id="boutiq01aaaa",
        prometheus_url="http://prom.test:9090",
    )


def test_bound_kubectl_requires_explicit_kubeconfig_context():
    binding = LiveBinding(
        kubeconfig=r"C:\Users\A\.kube\config",
        context="default",
        profile_id="boutiq01aaaa",
        prometheus_url="http://10.50.1.220:9090",
    )
    argv = bound_kubectl_argv(binding, "get", "ns")
    assert argv[:5] == [
        "kubectl",
        "--kubeconfig",
        r"C:\Users\A\.kube\config",
        "--context",
        "default",
    ]


def test_cleanup_preconditions_use_expected_run_id_not_cr_echo():
    owned = _owned_doc(run_id="from-cr")
    # Expected run-id is ours; CR carries a different label → refuse.
    ok, reason, _uid = evaluate_cleanup_preconditions(
        owned,
        expected_run_id=RUN_ID,
        tracked_uid=CR_UID,
        intent_name="aio-pr5-cartservice-cpu-stress",
        intent_namespace="default",
    )
    assert ok is False
    assert reason == "ownership_mismatch_refuse_delete"

    ok, reason, adopted = evaluate_cleanup_preconditions(
        _owned_doc(),
        expected_run_id=RUN_ID,
        tracked_uid=None,  # adopt by intent+ownership
        intent_name="aio-pr5-cartservice-cpu-stress",
        intent_namespace="default",
    )
    assert ok is True
    assert reason == "owned_by_intent_uid_adopted"
    assert adopted == CR_UID


def test_cleanup_deletes_when_all_injected_false(tmp_path: Path):
    """CR created but never AllInjected must still clean if owned."""
    pin = _pin()
    binding = _binding(tmp_path)
    deleted: list[bool] = []
    present = {"doc": _owned_doc(all_injected=False)}
    cancel_calls: list[bool] = []

    def fake_kubectl(argv: list[str]) -> subprocess.CompletedProcess[str]:
        joined = " ".join(argv)
        if "readyReplicas" in joined:
            return subprocess.CompletedProcess(argv, 0, stdout="1", stderr="")
        if "metadata.uid" in joined:
            return subprocess.CompletedProcess(
                argv, 0, stdout=f"{pin.pod_uid} {pin.pod_ip} Running", stderr=""
            )
        if "get" in argv and "stresschaos" in argv and "json" in argv:
            if present["doc"] is None:
                return subprocess.CompletedProcess(
                    argv, 1, stdout="", stderr="NotFound"
                )
            return subprocess.CompletedProcess(
                argv, 0, stdout=json.dumps(present["doc"]), stderr=""
            )
        if "delete" in argv and "stresschaos" in argv:
            deleted.append(True)
            present["doc"] = None
            return subprocess.CompletedProcess(argv, 0, stdout="deleted", stderr="")
        if "get" in argv and "stresschaos" in argv and "name" in joined:
            if present["doc"] is None:
                return subprocess.CompletedProcess(argv, 1, stdout="", stderr="NotFound")
            return subprocess.CompletedProcess(argv, 0, stdout="stresschaos/x", stderr="")
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    def hitl(_s, _p):
        def cancel():
            cancel_calls.append(True)
            return {"cancel_requested": True}

        return {
            "path": "chaos_orchestrator_approve_and_run",
            "holder": {},
            "approve_thread": None,
            "cancel_fn": cancel,
            "expected_run_id": RUN_ID,
            "declared_manifest": _declared(),
        }

    orch = build_live_pr5_orchestrator(
        load_pr5_scenario(SCENARIO),
        binding=binding,
        pin=pin,
        run_id=RUN_ID,
        kubectl_run=fake_kubectl,
        hitl_inject=hitl,
        prom_factory=lambda _u, _p: (
            lambda *, timeout_s: CpuSample(ok=True, cpu_cores=0.01)
        ),
        sleeper=lambda _s: None,
        await_timeout_s=0.01,
        await_poll_s=0.0,
        final_worker_join_timeout_s=0.05,
    )
    orch.inject(orch.spec, pin)
    mesh = orch.await_injected(orch.spec, pin)
    assert mesh.injected is False  # never AllInjected
    assert mesh.detail == "await_injected_timeout"
    cleaned = orch.cleanup(orch.spec, pin)
    assert cleaned.verified is True
    assert deleted == [True]
    assert cancel_calls == [True]


def test_cleanup_refuses_foreign_and_uid_mismatch(tmp_path: Path):
    pin = _pin()
    binding = _binding(tmp_path)
    deleted: list[bool] = []
    present = {"doc": _owned_doc()}

    def fake_kubectl(argv: list[str]) -> subprocess.CompletedProcess[str]:
        joined = " ".join(argv)
        if "readyReplicas" in joined:
            return subprocess.CompletedProcess(argv, 0, stdout="1", stderr="")
        if "metadata.uid" in joined:
            return subprocess.CompletedProcess(
                argv, 0, stdout=f"{pin.pod_uid} {pin.pod_ip} Running", stderr=""
            )
        if "get" in argv and "stresschaos" in argv and "json" in argv:
            if present["doc"] is None:
                return subprocess.CompletedProcess(
                    argv, 1, stdout="", stderr="NotFound"
                )
            return subprocess.CompletedProcess(
                argv, 0, stdout=json.dumps(present["doc"]), stderr=""
            )
        if "delete" in argv:
            deleted.append(True)
            present["doc"] = None
            return subprocess.CompletedProcess(argv, 0, stdout="deleted", stderr="")
        if "name" in joined:
            return subprocess.CompletedProcess(
                argv,
                1 if present["doc"] is None else 0,
                stdout="" if present["doc"] is None else "x",
                stderr="NotFound" if present["doc"] is None else "",
            )
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    def hitl(_s, _p):
        return {
            "path": "chaos_orchestrator_approve_and_run",
            "holder": {},
            "cancel_fn": lambda: {"cancel_requested": True},
            "expected_run_id": RUN_ID,
            "declared_manifest": _declared(),
        }

    orch = build_live_pr5_orchestrator(
        load_pr5_scenario(SCENARIO),
        binding=binding,
        pin=pin,
        run_id=RUN_ID,
        kubectl_run=fake_kubectl,
        hitl_inject=hitl,
        prom_factory=lambda _u, _p: (
            lambda *, timeout_s: CpuSample(ok=True, cpu_cores=0.01)
        ),
        sleeper=lambda _s: None,
        await_timeout_s=1.0,
        await_poll_s=0.0,
        final_worker_join_timeout_s=0.05,
    )
    orch.inject(orch.spec, pin)
    orch.await_injected(orch.spec, pin)
    # Flip to foreign before cleanup
    present["doc"] = _owned_doc()
    present["doc"]["metadata"]["labels"] = {"app": "foreign"}
    cleaned = orch.cleanup(orch.spec, pin)
    assert cleaned.verified is False
    assert "ownership_mismatch" in cleaned.detail
    assert deleted == []

    # UID mismatch
    present["doc"] = _owned_doc()
    orch2 = build_live_pr5_orchestrator(
        load_pr5_scenario(SCENARIO),
        binding=binding,
        pin=pin,
        run_id=RUN_ID,
        kubectl_run=fake_kubectl,
        hitl_inject=hitl,
        prom_factory=lambda _u, _p: (
            lambda *, timeout_s: CpuSample(ok=True, cpu_cores=0.01)
        ),
        sleeper=lambda _s: None,
        await_timeout_s=1.0,
        await_poll_s=0.0,
        final_worker_join_timeout_s=0.05,
    )
    orch2.inject(orch2.spec, pin)
    orch2.await_injected(orch2.spec, pin)
    present["doc"] = _owned_doc(uid="uid-replaced")
    cleaned2 = orch2.cleanup(orch2.spec, pin)
    assert cleaned2.verified is False
    assert "uid_mismatch" in cleaned2.detail
    assert deleted == []


def test_late_apply_after_timeout_not_reported_clean(tmp_path: Path):
    """Worker applies CR after await timeout / cleanup empty-GET → not clean."""
    pin = _pin()
    binding = _binding(tmp_path)
    present: dict[str, Any] = {"doc": None}
    cancel_flag = threading.Event()
    get_n = {"n": 0}

    def fake_kubectl(argv: list[str]) -> subprocess.CompletedProcess[str]:
        joined = " ".join(argv)
        if "readyReplicas" in joined:
            return subprocess.CompletedProcess(argv, 0, stdout="1", stderr="")
        if "metadata.uid" in joined:
            return subprocess.CompletedProcess(
                argv, 0, stdout=f"{pin.pod_uid} {pin.pod_ip} Running", stderr=""
            )
        if "get" in argv and "stresschaos" in argv and "json" in argv:
            get_n["n"] += 1
            # After cancel+cleanup starts, simulate late apply on re-GET.
            if get_n["n"] >= 2 and present["doc"] is None and cancel_flag.is_set():
                present["doc"] = _owned_doc(all_injected=False)
            if present["doc"] is None:
                return subprocess.CompletedProcess(
                    argv, 1, stdout="", stderr="NotFound"
                )
            return subprocess.CompletedProcess(
                argv, 0, stdout=json.dumps(present["doc"]), stderr=""
            )
        if "delete" in argv:
            present["doc"] = None
            return subprocess.CompletedProcess(argv, 0, stdout="deleted", stderr="")
        if "name" in joined:
            return subprocess.CompletedProcess(
                argv,
                1 if present["doc"] is None else 0,
                stdout="" if present["doc"] is None else "x",
                stderr="NotFound" if present["doc"] is None else "",
            )
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    def hitl(_s, _p):
        holder: dict[str, Any] = {}
        started = threading.Event()

        def worker() -> None:
            started.set()
            # Stay alive until cancel; then "late apply" via kubectl mock.
            cancel_flag.wait(timeout=2.0)
            holder["result"] = {"ran": True}

        t = threading.Thread(target=worker, daemon=True)
        t.start()
        started.wait(timeout=1.0)

        def cancel():
            cancel_flag.set()
            return {"cancel_requested": True}

        return {
            "path": "chaos_orchestrator_approve_and_run",
            "approve_thread": t,
            "approve_started_event": started,
            "holder": holder,
            "cancel_fn": cancel,
            "expected_run_id": RUN_ID,
            "declared_manifest": _declared(),
        }

    orch = build_live_pr5_orchestrator(
        load_pr5_scenario(SCENARIO),
        binding=binding,
        pin=pin,
        run_id=RUN_ID,
        kubectl_run=fake_kubectl,
        hitl_inject=hitl,
        prom_factory=lambda _u, _p: (
            lambda *, timeout_s: CpuSample(ok=True, cpu_cores=0.01)
        ),
        sleeper=lambda _s: None,
        await_timeout_s=0.01,
        await_poll_s=0.0,
        approve_join_timeout_s=0.05,
        final_worker_join_timeout_s=1.0,
    )
    orch.inject(orch.spec, pin)
    orch.await_injected(orch.spec, pin)  # timeout, no CR yet
    cleaned = orch.cleanup(orch.spec, pin)
    assert cleaned.verified is False
    assert "late_apply" in cleaned.detail or "ledger_kept" in cleaned.detail


def test_late_worker_error_harvested_before_verdict(tmp_path: Path):
    """Error published after cancel (past short join) must appear in cleanup detail."""
    pin = _pin()
    binding = _binding(tmp_path)
    present = {"doc": _owned_doc()}
    holder: dict[str, Any] = {}
    cancel_flag = threading.Event()
    error_after_short_join = threading.Event()

    def fake_kubectl(argv: list[str]) -> subprocess.CompletedProcess[str]:
        joined = " ".join(argv)
        if "readyReplicas" in joined:
            return subprocess.CompletedProcess(argv, 0, stdout="1", stderr="")
        if "metadata.uid" in joined:
            return subprocess.CompletedProcess(
                argv, 0, stdout=f"{pin.pod_uid} {pin.pod_ip} Running", stderr=""
            )
        if "get" in argv and "stresschaos" in argv and "json" in argv:
            if present["doc"] is None:
                return subprocess.CompletedProcess(
                    argv, 1, stdout="", stderr="NotFound"
                )
            return subprocess.CompletedProcess(
                argv, 0, stdout=json.dumps(present["doc"]), stderr=""
            )
        if "delete" in argv:
            present["doc"] = None
            return subprocess.CompletedProcess(argv, 0, stdout="deleted", stderr="")
        if "name" in joined:
            return subprocess.CompletedProcess(
                argv,
                1 if present["doc"] is None else 0,
                stdout="" if present["doc"] is None else "x",
                stderr="NotFound" if present["doc"] is None else "",
            )
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    def hitl(_s, _p):
        started = threading.Event()

        def worker() -> None:
            started.set()
            assert cancel_flag.wait(timeout=5.0)
            # Publish error only after short-join window would have elapsed.
            assert error_after_short_join.wait(timeout=5.0)
            holder["error"] = "RuntimeError: late_inject_boom"

        t = threading.Thread(target=worker, daemon=True)
        t.start()
        started.wait(timeout=1.0)

        def cancel():
            cancel_flag.set()
            return {"cancel_requested": True}

        return {
            "path": "chaos_orchestrator_approve_and_run",
            "approve_thread": t,
            "approve_started_event": started,
            "holder": holder,
            "cancel_fn": cancel,
            "expected_run_id": RUN_ID,
            "declared_manifest": _declared(),
        }

    orch = build_live_pr5_orchestrator(
        load_pr5_scenario(SCENARIO),
        binding=binding,
        pin=pin,
        run_id=RUN_ID,
        kubectl_run=fake_kubectl,
        hitl_inject=hitl,
        prom_factory=lambda _u, _p: (
            lambda *, timeout_s: CpuSample(ok=True, cpu_cores=0.01)
        ),
        sleeper=lambda _s: None,
        await_timeout_s=1.0,
        await_poll_s=0.0,
        approve_join_timeout_s=0.01,
        final_worker_join_timeout_s=2.0,
    )
    orch.inject(orch.spec, pin)
    ws = getattr(orch, "_pr5_worker_state", {})
    assert ws.get("thread") is not None, "worker thread not bound for harvest"
    assert ws.get("holder") is holder
    orch.await_injected(orch.spec, pin)

    # Drive the late-error race: after inject, release error mid-cleanup via side thread.
    def release_error_soon() -> None:
        __import__("time").sleep(0.05)  # after short join (0.01s), during final join
        error_after_short_join.set()

    threading.Thread(target=release_error_soon, daemon=True).start()
    cleaned = orch.cleanup(orch.spec, pin)
    assert "late_inject_boom" in cleaned.detail
    assert cleaned.verified is False  # worker error blocks clean claim


def test_intent_never_seen_not_reported_clean(tmp_path: Path):
    pin = _pin()
    binding = _binding(tmp_path)

    def fake_kubectl(argv: list[str]) -> subprocess.CompletedProcess[str]:
        joined = " ".join(argv)
        if "readyReplicas" in joined:
            return subprocess.CompletedProcess(argv, 0, stdout="1", stderr="")
        if "metadata.uid" in joined:
            return subprocess.CompletedProcess(
                argv, 0, stdout=f"{pin.pod_uid} {pin.pod_ip} Running", stderr=""
            )
        if "stresschaos" in joined:
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr="NotFound")
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    def hitl(_s, _p):
        done = threading.Event()

        def worker() -> None:
            done.set()

        t = threading.Thread(target=worker, daemon=True)
        t.start()
        done.wait(timeout=1.0)
        return {
            "path": "chaos_orchestrator_approve_and_run",
            "approve_thread": t,
            "holder": {},
            "cancel_fn": lambda: {"cancel_requested": True},
            "expected_run_id": RUN_ID,
            "declared_manifest": _declared(),
        }

    orch = build_live_pr5_orchestrator(
        load_pr5_scenario(SCENARIO),
        binding=binding,
        pin=pin,
        run_id=RUN_ID,
        kubectl_run=fake_kubectl,
        hitl_inject=hitl,
        prom_factory=lambda _u, _p: (
            lambda *, timeout_s: CpuSample(ok=True, cpu_cores=0.01)
        ),
        sleeper=lambda _s: None,
        await_timeout_s=0.01,
        await_poll_s=0.0,
        final_worker_join_timeout_s=0.5,
    )
    orch.inject(orch.spec, pin)
    orch.await_injected(orch.spec, pin)
    cleaned = orch.cleanup(orch.spec, pin)
    assert cleaned.verified is False
    assert "intent_unverified" in cleaned.detail


def test_during_starts_while_approve_worker_still_active(tmp_path: Path):
    pin = _pin()
    binding = _binding(tmp_path)
    clock = _FakeClock()
    release_worker = threading.Event()
    during_started = threading.Event()
    alive_at_during: dict[str, bool] = {}
    cancel_flag = threading.Event()
    holder: dict[str, Any] = {}
    present = {"doc": _owned_doc()}
    scrape_n = {"n": 0}

    def fake_kubectl(argv: list[str]) -> subprocess.CompletedProcess[str]:
        joined = " ".join(argv)
        if "readyReplicas" in joined:
            return subprocess.CompletedProcess(argv, 0, stdout="1", stderr="")
        if "metadata.uid" in joined:
            return subprocess.CompletedProcess(
                argv, 0, stdout=f"{pin.pod_uid} {pin.pod_ip} Running", stderr=""
            )
        if "get" in argv and "stresschaos" in argv and "json" in argv:
            if present["doc"] is None:
                return subprocess.CompletedProcess(
                    argv, 1, stdout="", stderr="NotFound"
                )
            return subprocess.CompletedProcess(
                argv, 0, stdout=json.dumps(present["doc"]), stderr=""
            )
        if "delete" in argv and "stresschaos" in argv:
            present["doc"] = None
            return subprocess.CompletedProcess(argv, 0, stdout="deleted", stderr="")
        if "get" in argv and "stresschaos" in argv and "name" in joined:
            if present["doc"] is None:
                return subprocess.CompletedProcess(argv, 1, stdout="", stderr="NotFound")
            return subprocess.CompletedProcess(argv, 0, stdout="stresschaos/x", stderr="")
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    def hitl(_s, _p):
        started = threading.Event()

        def worker() -> None:
            started.set()
            assert during_started.wait(timeout=5.0)
            alive_at_during["ok"] = True
            # Finish promptly after cancel so cleanup can verify cleanly.
            cancel_flag.wait(timeout=5.0)
            release_worker.wait(timeout=5.0)
            holder["result"] = {"ran": True, "outcome": "PASS"}

        t = threading.Thread(target=worker, name="fake-approve", daemon=True)
        holder["_thread"] = t
        t.start()
        assert started.wait(timeout=2.0)

        def cancel():
            cancel_flag.set()
            return {"cancel_requested": True}

        return {
            "path": "chaos_orchestrator_approve_and_run",
            "approve_thread": t,
            "approve_started_event": started,
            "holder": holder,
            "cancel_fn": cancel,
            "expected_run_id": RUN_ID,
            "declared_manifest": _declared(),
        }

    def prom_factory(_url: str, _pod: str):
        def _t(*, timeout_s: float) -> CpuSample:
            scrape_n["n"] += 1
            if scrape_n["n"] > 4:
                thr = holder.get("_thread")
                if thr is not None and thr.is_alive() and not during_started.is_set():
                    during_started.set()
            cores = 0.01
            if scrape_n["n"] > 4:
                cores = 0.12
            if scrape_n["n"] > 8:
                cores = 0.015
            return CpuSample(
                ok=True,
                cpu_cores=cores,
                counter_scrape_ts=str(1000.0 + scrape_n["n"] * 30.0),
                rate_eval_ts=str(2000.0 + scrape_n["n"]),
                series_id="job=k3s|pod=cart",
                client_monotonic_s=clock(),
            )

        return _t

    spec = load_pr5_scenario(SCENARIO)
    spec = replace(
        spec,
        probe=replace(
            spec.probe,
            window_baseline_s=40.0,
            window_during_s=40.0,
            window_recovery_s=40.0,
            sample_interval_s=10.0,
            recovery_lag_s=20.0,
            min_samples_per_window=4,
            min_fresh_samples=3,
            min_fault_remaining_at_during_start_s=30.0,
        ),
    )

    orch = build_live_pr5_orchestrator(
        spec,
        binding=binding,
        pin=pin,
        run_id=RUN_ID,
        out_dir=tmp_path / "out",
        kubectl_run=fake_kubectl,
        hitl_inject=hitl,
        prom_factory=prom_factory,
        clock=clock,
        sleeper=clock.sleep,
        await_timeout_s=5.0,
        await_poll_s=0.0,
        approve_join_timeout_s=0.05,
        final_worker_join_timeout_s=2.0,
    )

    # Release worker shortly after during starts so final harvest can complete.
    def _releaser() -> None:
        during_started.wait(timeout=5.0)
        release_worker.set()

    threading.Thread(target=_releaser, daemon=True).start()
    ev = orch.run(run_id="barrier-1")

    assert during_started.is_set()
    assert alive_at_during.get("ok") is True
    assert "measure_during" in ev.flow_executed
    assert ev.cleanup is not None
    assert ev.verdict == RunVerdict.PASS
    assert ev.cleanup.verified is True


def test_cli_run_live_refuses_without_confirm(capsys):
    code = measure_main(
        [
            "--run-live",
            "--kubeconfig",
            r"C:\Users\A\.kube\config",
            "--context",
            "default",
            "--pod-name",
            "cartservice-x",
            "--pod-uid",
            "uid",
            "--pod-ip",
            "10.0.0.1",
            "--out",
            "architecture/phase2/live-runs/_refused",
        ]
    )
    out = capsys.readouterr()
    payload = json.loads(out.out)
    assert code == 3
    assert payload["cleanup"]["all_injected_required"] is False
    assert "expected_run_id from pre-apply" in payload["cleanup"]["pre_delete"][2]
    assert payload["refused_reason"]


def test_print_live_wiring():
    man = live_wiring_manifest(
        LiveBinding(
            kubeconfig=r"C:\Users\A\.kube\config",
            context="default",
            profile_id="boutiq01aaaa",
            prometheus_url="http://10.50.1.220:9090",
        )
    )
    assert man["adapters"].endswith("build_live_pr5_orchestrator")
    assert man["option_a"]["fault_duration_s"] == 120
    assert man["cleanup"]["all_injected_required"] is False


def _short_option_a_spec():
    spec = load_pr5_scenario(SCENARIO)
    return replace(
        spec,
        probe=replace(
            spec.probe,
            window_baseline_s=40.0,
            window_during_s=40.0,
            window_recovery_s=40.0,
            sample_interval_s=10.0,
            recovery_lag_s=20.0,
            min_samples_per_window=4,
            min_fresh_samples=3,
            min_fault_remaining_at_during_start_s=30.0,
        ),
    )


def test_worker_alive_past_final_join_blocks_pass_verdict(tmp_path: Path):
    """Worker still alive after final_worker_join_timeout → not verified, not PASS."""
    pin = _pin()
    binding = _binding(tmp_path)
    clock = _FakeClock()
    release_worker = threading.Event()
    cancel_flag = threading.Event()
    holder: dict[str, Any] = {}
    present = {"doc": _owned_doc()}
    scrape_n = {"n": 0}

    def fake_kubectl(argv: list[str]) -> subprocess.CompletedProcess[str]:
        joined = " ".join(argv)
        if "readyReplicas" in joined:
            return subprocess.CompletedProcess(argv, 0, stdout="1", stderr="")
        if "metadata.uid" in joined:
            return subprocess.CompletedProcess(
                argv, 0, stdout=f"{pin.pod_uid} {pin.pod_ip} Running", stderr=""
            )
        if "get" in argv and "stresschaos" in argv and "json" in argv:
            if present["doc"] is None:
                return subprocess.CompletedProcess(
                    argv, 1, stdout="", stderr="NotFound"
                )
            return subprocess.CompletedProcess(
                argv, 0, stdout=json.dumps(present["doc"]), stderr=""
            )
        if "delete" in argv:
            present["doc"] = None
            return subprocess.CompletedProcess(argv, 0, stdout="deleted", stderr="")
        if "name" in joined:
            return subprocess.CompletedProcess(
                argv,
                1 if present["doc"] is None else 0,
                stdout="" if present["doc"] is None else "x",
                stderr="NotFound" if present["doc"] is None else "",
            )
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    def hitl(_s, _p):
        started = threading.Event()

        def worker() -> None:
            started.set()
            cancel_flag.wait(timeout=5.0)
            # Stay alive past final_worker_join_timeout unless released in finally.
            release_worker.wait(timeout=30.0)

        t = threading.Thread(target=worker, name="alive-past-timeout", daemon=True)
        t.start()
        started.wait(timeout=2.0)

        def cancel():
            cancel_flag.set()
            return {"cancel_requested": True}

        return {
            "path": "chaos_orchestrator_approve_and_run",
            "approve_thread": t,
            "approve_started_event": started,
            "holder": holder,
            "cancel_fn": cancel,
            "expected_run_id": RUN_ID,
            "declared_manifest": _declared(),
        }

    def prom_factory(_url: str, _pod: str):
        def _t(*, timeout_s: float) -> CpuSample:
            scrape_n["n"] += 1
            cores = 0.01
            if scrape_n["n"] > 4:
                cores = 0.12
            if scrape_n["n"] > 8:
                cores = 0.015
            return CpuSample(
                ok=True,
                cpu_cores=cores,
                counter_scrape_ts=str(1000.0 + scrape_n["n"] * 30.0),
                rate_eval_ts=str(2000.0 + scrape_n["n"]),
                series_id="job=k3s|pod=cart",
                client_monotonic_s=clock(),
            )

        return _t

    orch = build_live_pr5_orchestrator(
        _short_option_a_spec(),
        binding=binding,
        pin=pin,
        run_id=RUN_ID,
        out_dir=tmp_path / "out-alive",
        kubectl_run=fake_kubectl,
        hitl_inject=hitl,
        prom_factory=prom_factory,
        clock=clock,
        sleeper=clock.sleep,
        await_timeout_s=5.0,
        await_poll_s=0.0,
        approve_join_timeout_s=0.01,
        final_worker_join_timeout_s=0.05,  # expire while worker still held
    )
    try:
        ev = orch.run(run_id="alive-past-timeout")
        assert ev.cleanup is not None
        assert ev.cleanup.verified is False
        assert "worker_alive" in (ev.cleanup.detail or "")
        assert "ledger_kept" in (ev.cleanup.detail or "")
        assert ev.verdict != RunVerdict.PASS
        assert any("cleanup_unverified" in r for r in ev.reasons)
        assert any("worker_alive" in r or "cleanup:" in r for r in ev.reasons)
        intent = getattr(orch, "_pr5_intent", None)
        assert intent is not None
        assert intent.seen is True
        assert intent.tracked_uid == CR_UID
        assert intent.ledger  # recovery trail retained
        # Evidence on disk must record non-PASS + cleanup failure.
        verdict = json.loads((tmp_path / "out-alive" / "verdict.json").read_text(encoding="utf-8"))
        assert verdict["verdict"] != "pass"
        assert verdict["cleanup_verified"] is False
    finally:
        release_worker.set()
        thr = getattr(orch, "_pr5_worker_state", {}).get("thread")
        if thr is not None:
            thr.join(timeout=2.0)


def test_late_worker_error_blocks_pass_verdict(tmp_path: Path):
    """Late worker error must make final verdict not PASS (not detail-only)."""
    pin = _pin()
    binding = _binding(tmp_path)
    clock = _FakeClock()
    cancel_flag = threading.Event()
    error_gate = threading.Event()
    holder: dict[str, Any] = {}
    present = {"doc": _owned_doc()}
    scrape_n = {"n": 0}

    def fake_kubectl(argv: list[str]) -> subprocess.CompletedProcess[str]:
        joined = " ".join(argv)
        if "readyReplicas" in joined:
            return subprocess.CompletedProcess(argv, 0, stdout="1", stderr="")
        if "metadata.uid" in joined:
            return subprocess.CompletedProcess(
                argv, 0, stdout=f"{pin.pod_uid} {pin.pod_ip} Running", stderr=""
            )
        if "get" in argv and "stresschaos" in argv and "json" in argv:
            if present["doc"] is None:
                return subprocess.CompletedProcess(
                    argv, 1, stdout="", stderr="NotFound"
                )
            return subprocess.CompletedProcess(
                argv, 0, stdout=json.dumps(present["doc"]), stderr=""
            )
        if "delete" in argv:
            present["doc"] = None
            return subprocess.CompletedProcess(argv, 0, stdout="deleted", stderr="")
        if "name" in joined:
            return subprocess.CompletedProcess(
                argv,
                1 if present["doc"] is None else 0,
                stdout="" if present["doc"] is None else "x",
                stderr="NotFound" if present["doc"] is None else "",
            )
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    def hitl(_s, _p):
        started = threading.Event()

        def worker() -> None:
            started.set()
            assert cancel_flag.wait(timeout=5.0)
            assert error_gate.wait(timeout=5.0)
            holder["error"] = "RuntimeError: late_inject_boom"
            # Exit after publishing error (alive-past-timeout covered separately).

        t = threading.Thread(target=worker, name="late-err-verdict", daemon=True)
        t.start()
        started.wait(timeout=2.0)

        def cancel():
            cancel_flag.set()
            return {"cancel_requested": True}

        return {
            "path": "chaos_orchestrator_approve_and_run",
            "approve_thread": t,
            "approve_started_event": started,
            "holder": holder,
            "cancel_fn": cancel,
            "expected_run_id": RUN_ID,
            "declared_manifest": _declared(),
        }

    def prom_factory(_url: str, _pod: str):
        def _t(*, timeout_s: float) -> CpuSample:
            scrape_n["n"] += 1
            cores = 0.01
            if scrape_n["n"] > 4:
                cores = 0.12
            if scrape_n["n"] > 8:
                cores = 0.015
            return CpuSample(
                ok=True,
                cpu_cores=cores,
                counter_scrape_ts=str(1000.0 + scrape_n["n"] * 30.0),
                rate_eval_ts=str(2000.0 + scrape_n["n"]),
                series_id="job=k3s|pod=cart",
                client_monotonic_s=clock(),
            )

        return _t

    orch = build_live_pr5_orchestrator(
        _short_option_a_spec(),
        binding=binding,
        pin=pin,
        run_id=RUN_ID,
        out_dir=tmp_path / "out-err",
        kubectl_run=fake_kubectl,
        hitl_inject=hitl,
        prom_factory=prom_factory,
        clock=clock,
        sleeper=clock.sleep,
        await_timeout_s=5.0,
        await_poll_s=0.0,
        approve_join_timeout_s=0.01,
        final_worker_join_timeout_s=2.0,
    )

    def release_error_soon() -> None:
        __import__("time").sleep(0.05)
        error_gate.set()

    threading.Thread(target=release_error_soon, daemon=True).start()
    try:
        ev = orch.run(run_id="late-err-verdict")
        assert ev.cleanup is not None
        assert ev.cleanup.verified is False
        assert "late_inject_boom" in (ev.cleanup.detail or "")
        assert "worker_error" in (ev.cleanup.detail or "") or "worker:" in (
            ev.cleanup.detail or ""
        )
        assert ev.verdict != RunVerdict.PASS
        assert any("late_inject_boom" in r or "cleanup:" in r for r in ev.reasons)
        verdict = json.loads((tmp_path / "out-err" / "verdict.json").read_text(encoding="utf-8"))
        assert verdict["verdict"] != "pass"
        assert verdict["cleanup_verified"] is False
        assert any("late_inject_boom" in r for r in verdict["reasons"])
    finally:
        error_gate.set()
        thr = getattr(orch, "_pr5_worker_state", {}).get("thread")
        if thr is not None:
            thr.join(timeout=2.0)


def test_parse_stresschaos_status_uses_container_records_not_instances():
    from chaosgen.lab.pr5_orchestrator import parse_stresschaos_status

    pin = _pin()
    # Real live shape: ns/pod/server, no status.instances
    status = {
        "conditions": [
            {"type": "Selected", "status": "True"},
            {"type": "AllInjected", "status": "True"},
            {"type": "AllRecovered", "status": "False"},
        ],
        "experiment": {
            "containerRecords": [
                {
                    "id": f"default/{pin.pod_name}/server",
                    "phase": "Injected",
                    "injectedCount": 1,
                }
            ]
        },
    }
    view = parse_stresschaos_status(
        status, pinned=pin, expected_container="server", detail="unit"
    )
    assert view.injected is True
    assert view.selected is True
    assert view.selected_pods == [pin]
    assert view.fault_active is True

    # Wrong container → no selected_pods even if Selected=True
    bad = parse_stresschaos_status(
        status, pinned=pin, expected_container="other", detail="unit"
    )
    assert bad.selected is False
    assert bad.selected_pods == []

    # instances-only (NetworkChaos fixture) must NOT fabricate selection
    instances_only = {
        "conditions": [
            {"type": "Selected", "status": "True"},
            {"type": "AllInjected", "status": "True"},
            {"type": "AllRecovered", "status": "False"},
        ],
        "instances": {f"default/{pin.pod_name}": 1},
    }
    no_rec = parse_stresschaos_status(
        instances_only, pinned=pin, expected_container="server"
    )
    assert no_rec.selected is False
    assert no_rec.selected_pods == []


def test_manifest_writer_suffix_flows_to_await_and_cleanup(tmp_path: Path):
    """Integration: production ManifestWriter name → await → cleanup same UID.

    Mocks only the kubectl transport. Writer naming is real (suffix -resource-exhaustion-0).
    """
    import yaml
    from chaosgen.advisor.manifest_writer import ManifestWriter
    from chaosgen.schemas.faults import (
        ChaosExperiment,
        FaultType,
        ResourceFaultSpec,
        TargetSpec,
        TargetType,
    )

    pin = _pin()
    binding = _binding(tmp_path)
    writer = ManifestWriter(output_dir=str(tmp_path / "mw"))
    exp = ChaosExperiment(
        name="aio-pr5-cartservice-cpu-stress",
        description="pr5",
        target=TargetSpec(
            type=TargetType.SERVICE,
            name="cartservice",
            namespace="default",
            selector={
                "app": "cartservice",
                "pinned_pod": pin.pod_name,
                "pod_uid": pin.pod_uid,
                "pod_ip": pin.pod_ip,
            },
        ),
        faults=[
            ResourceFaultSpec(
                fault_type=FaultType.RESOURCE_EXHAUSTION,
                duration="120s",
                cpu_percent=80,
            )
        ],
    )
    rendered = writer.write_chaosmesh_fault(exp, exp.faults[0], run_id=RUN_ID, suffix="0")
    rendered_doc = yaml.safe_load(rendered.read_text(encoding="utf-8"))
    actual_name = rendered_doc["metadata"]["name"]
    assert actual_name == "aio-pr5-cartservice-cpu-stress-resource-exhaustion-0"
    assert actual_name != "aio-pr5-cartservice-cpu-stress"

    cr_uid = "uid-mw-suffix-1"
    present = {"doc": _owned_doc(uid=cr_uid, name=actual_name, all_injected=True)}
    deleted: list[str] = []
    get_names: list[str] = []

    def fake_kubectl(argv: list[str]) -> subprocess.CompletedProcess[str]:
        joined = " ".join(argv)
        if "readyReplicas" in joined:
            return subprocess.CompletedProcess(argv, 0, stdout="1", stderr="")
        if "metadata.uid" in joined:
            return subprocess.CompletedProcess(
                argv, 0, stdout=f"{pin.pod_uid} {pin.pod_ip} Running", stderr=""
            )
        if "get" in argv and "stresschaos" in argv and "-l" in argv:
            items = [present["doc"]] if present["doc"] is not None else []
            return subprocess.CompletedProcess(
                argv,
                0,
                stdout=json.dumps({"apiVersion": "v1", "kind": "List", "items": items}),
                stderr="",
            )
        if "get" in argv and "stresschaos" in argv and "json" in argv:
            name_idx = argv.index("stresschaos") + 1
            queried = argv[name_idx]
            get_names.append(queried)
            assert queried == actual_name
            if present["doc"] is None:
                return subprocess.CompletedProcess(argv, 1, stdout="", stderr="NotFound")
            return subprocess.CompletedProcess(
                argv, 0, stdout=json.dumps(present["doc"]), stderr=""
            )
        if "delete" in argv and "stresschaos" in argv:
            name_idx = argv.index("stresschaos") + 1
            deleted.append(argv[name_idx])
            assert argv[name_idx] == actual_name
            present["doc"] = None
            return subprocess.CompletedProcess(argv, 0, stdout="deleted", stderr="")
        if "get" in argv and "stresschaos" in argv and "name" in joined:
            if present["doc"] is None:
                return subprocess.CompletedProcess(argv, 1, stdout="", stderr="NotFound")
            return subprocess.CompletedProcess(
                argv, 0, stdout=f"stresschaos/{actual_name}", stderr=""
            )
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    def hitl(_s, _p):
        return {
            "path": "chaos_orchestrator_approve_and_run",
            "holder": {},
            "approve_thread": None,
            "cancel_fn": lambda: {"cancel_requested": True},
            "expected_run_id": RUN_ID,
            "declared_manifest": {
                "kind": "StressChaos",
                "name": actual_name,
                "namespace": "default",
                "source": "manifest_writer_pre_apply",
            },
        }

    clock = _FakeClock()
    orch = build_live_pr5_orchestrator(
        load_pr5_scenario(SCENARIO),
        binding=binding,
        pin=pin,
        run_id=RUN_ID,
        kubectl_run=fake_kubectl,
        hitl_inject=hitl,
        prom_factory=lambda _u, _p: (
            lambda *, timeout_s: CpuSample(ok=True, cpu_cores=0.01)
        ),
        clock=clock,
        sleeper=clock.sleep,
        await_timeout_s=2.0,
        await_poll_s=0.0,
        final_worker_join_timeout_s=0.05,
    )
    meta = orch.inject(orch.spec, pin)
    assert meta["intent"]["name"] == actual_name
    assert meta["intent"]["identity_bound"] is True

    mesh = orch.await_injected(orch.spec, pin)
    assert mesh.injected is True
    assert mesh.selected is True
    assert mesh.selected_pods == [pin]
    assert mesh.fault_active is True
    assert actual_name in get_names

    cleaned = orch.cleanup(orch.spec, pin)
    assert cleaned.verified is True
    assert deleted == [actual_name]
