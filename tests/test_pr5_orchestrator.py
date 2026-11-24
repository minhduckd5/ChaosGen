"""PR5 orchestrator — Option A flow, fake clock, raw CpuSample artifacts."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from chaosgen.lab.pr4_orchestrator import CleanupView, MeshFaultView, RunVerdict
from chaosgen.lab.pr4_scenario import PinnedEndpoint
from chaosgen.lab.pr5_cpu_probe import CpuSample
from chaosgen.lab.pr5_measure import build_offline_sim_orchestrator, main as measure_main
from chaosgen.lab.pr5_orchestrator import Pr5RunOrchestrator
from chaosgen.lab.pr5_scenario import (
    default_pr5_scenario,
    load_pr5_scenario,
    stresschaos_manifest,
)

ROOT = Path(__file__).resolve().parents[1]
SCENARIO_YAML = ROOT / "architecture" / "phase2" / "pr5-scenario.yaml"
_SERIES = "job=k3s|instance=x|namespace=default|pod=cartservice-0|container=server"


def _pin(uid: str = "uid-1", ip: str = "10.244.0.10") -> PinnedEndpoint:
    return PinnedEndpoint(
        pod_name="cartservice-0", pod_uid=uid, pod_ip=ip, port=7070
    )


class _FakeClock:
    def __init__(self, start: float = 0.0) -> None:
        self.t = float(start)

    def __call__(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += max(0.0, float(seconds))


def test_option_a_defaults_locked():
    spec = load_pr5_scenario(SCENARIO_YAML)
    assert spec.fault.duration == "120s"
    assert spec.fault.duration_s == 120.0
    assert spec.probe.window_baseline_s == 90.0
    assert spec.probe.window_during_s == 90.0
    assert spec.probe.window_recovery_s == 90.0
    assert spec.probe.recovery_lag_s == 150.0
    assert spec.probe.impact_min_delta_cores == 0.05
    assert spec.probe.recovery_max_delta_cores == 0.02
    assert spec.probe.min_fault_remaining_at_during_start_s == 90.0


def test_emit_manifest_duration_120s():
    pin = _pin()
    doc = stresschaos_manifest(default_pr5_scenario(), pinned=pin)
    assert doc["spec"]["duration"] == "120s"
    assert doc["kind"] == "StressChaos"


def test_orchestrator_offline_happy_path_raw_samples(tmp_path: Path):
    out = tmp_path / "run"
    run_id = "pr5-orch-offline"
    orch = build_offline_sim_orchestrator(
        load_pr5_scenario(SCENARIO_YAML), out_dir=out, run_id=run_id
    )
    ev = orch.run(run_id=run_id)
    assert ev.verdict == RunVerdict.PASS
    expected = [
        "prepare_mesh",
        "resolve_and_pin_pod",
        "measure_baseline",
        "hitl_arm",
        "hitl_approve",
        "inject",
        "await_injected_verify_pin",
        "measure_during",
        "cleanup",
        "await_cleanup_verified",
        "recovery_lag_wait",
        "measure_recovery",
        "evaluate",
    ]
    for step in expected:
        assert step in ev.flow_executed, step
    assert ev.flow_executed.index("measure_baseline") < ev.flow_executed.index("inject")
    assert ev.flow_executed.index("cleanup") < ev.flow_executed.index("recovery_lag_wait")
    assert ev.cleanup_attempted is True
    assert ev.baseline and len(ev.baseline.samples) >= 4
    assert ev.during and len(ev.during.samples) >= 4
    assert ev.recovery and len(ev.recovery.samples) >= 4

    # Raw evidence on disk — summary alone is insufficient.
    baseline_path = out / "measure-baseline.json"
    during_path = out / "measure-during.json"
    recovery_path = out / "measure-recovery.json"
    verdict_path = out / "verdict.json"
    assert baseline_path.is_file()
    assert during_path.is_file()
    assert recovery_path.is_file()
    assert verdict_path.is_file()

    for path in (baseline_path, during_path, recovery_path):
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert "samples" in payload
        assert len(payload["samples"]) >= 4
        sample = payload["samples"][0]
        for key in (
            "ok",
            "cpu_cores",
            "counter_scrape_ts",
            "rate_eval_ts",
            "series_id",
            "client_monotonic_s",
        ):
            assert key in sample, key
        assert sample["counter_scrape_ts"]
        assert sample["series_id"]

    verdict = json.loads(verdict_path.read_text(encoding="utf-8"))
    assert verdict["verdict"] == "pass"
    assert verdict["baseline"]["samples"]
    assert verdict["thresholds"]["impact_min_delta_cores"] == 0.05
    # Required evidence on disk (synthetic offline Mesh/cleanup — not live history).
    assert verdict["mesh_at_during_start"]["raw_status"]
    assert verdict["mesh_at_during_mid"]["raw_status"]
    assert verdict["mesh_at_during_end"]["raw_status"]
    assert verdict["mesh_at_during_mid"]["raw_status"].get("_synthetic") is True
    cleanup = verdict["cleanup"]
    assert cleanup["cr_uid"]
    assert cleanup["cr_name"]
    assert cleanup["ownership"]["matched"] is True
    assert cleanup["post_delete_get"]["gone"] is True
    assert cleanup["worker_final"]["alive"] is False
    assert cleanup["worker_final"]["error"] is None
    assert verdict["evidence_gaps"] == []
    assert (out / "mesh-during-mid.json").is_file()
    assert (out / "mesh-during-end.json").is_file()
    assert (out / "cleanup-evidence.json").is_file()

    # Fixture consistency: remaining TTL from inject clock; one identity end-to-end.
    inject_mono = float(verdict["inject_started_mono"])
    duration_s = 120.0
    for key in ("mesh_at_during_start", "mesh_at_during_mid", "mesh_at_during_end"):
        mesh = verdict[key]
        expected_rem = duration_s - (
            float(mesh["client_monotonic_s"]) - inject_mono
        )
        assert mesh["fault_remaining_s"] == pytest.approx(expected_rem, abs=1e-6), key
    assert verdict["run_id"] == run_id
    assert cleanup["ownership"]["expected_run_id"] == run_id
    assert cleanup["ownership"]["run_id"] == run_id
    declared = (verdict.get("inject_result") or {}).get("declared_manifest") or {}
    assert declared["name"] == cleanup["cr_name"]
    assert cleanup["cr_name"].endswith("-resource-exhaustion-0")
    assert declared["name"] == (
        (verdict.get("inject_result") or {}).get("manifest") or {}
    ).get("metadata", {}).get("name")
    assert (verdict.get("inject_result") or {}).get("expected_run_id") == run_id


def test_missing_required_evidence_blocks_pass(tmp_path: Path):
    """Metrics can pass while incomplete Mesh/cleanup evidence forces INCONCLUSIVE."""
    pin = _pin()
    clock = _FakeClock()
    scrape_n = {"n": 0}

    def transport(*, timeout_s: float) -> CpuSample:
        scrape_n["n"] += 1
        n = scrape_n["n"]
        # Impact large enough to satisfy thresholds if windows complete.
        cores = 0.01 if n <= 9 else (0.12 if n <= 18 else 0.015)
        return CpuSample(
            ok=True,
            cpu_cores=cores,
            counter_scrape_ts=f"{1000 + n * 30}",
            rate_eval_ts=f"{2000 + n}",
            series_id=_SERIES,
            client_monotonic_s=clock(),
        )

    def await_injected(_s, p):
        return MeshFaultView(
            injected=True,
            selected=True,
            selected_pods=[p],
            fault_active=True,
            fault_remaining_s=100.0,
            # raw_status intentionally omitted → start evidence gap
            detail="test_no_raw",
        )

    def fault_active(_s, p):
        # No raw_status → mid/end gaps
        return MeshFaultView(
            injected=True,
            selected=True,
            selected_pods=[p],
            fault_active=True,
            fault_remaining_s=95.0,
        )

    orch = Pr5RunOrchestrator(
        spec=load_pr5_scenario(SCENARIO_YAML),
        ready_replicas=lambda _s: 1,
        resolve_endpoint=lambda _s: pin,
        inject=lambda _s, _p: {"approve_thread_alive": True},
        await_injected=await_injected,
        fault_active=fault_active,
        cleanup=lambda _s, _p: CleanupView(
            verified=True,
            cr_gone=True,
            detail="incomplete_pack",
            # missing cr_uid / ownership / post_delete / worker_final
        ),
        transport_for_pin=lambda _s, _p: transport,
        clock=clock,
        sleeper=clock.sleep,
        out_dir=tmp_path / "gaps",
    )
    ev = orch.run(run_id="t-evidence-gaps")
    assert ev.verdict == RunVerdict.INCONCLUSIVE
    assert any("evidence_incomplete" in r for r in ev.reasons)
    disk = json.loads((tmp_path / "gaps" / "verdict.json").read_text(encoding="utf-8"))
    assert disk["verdict"] == "inconclusive"
    assert disk["evaluation"]["verdict"] == "pass"  # metrics alone
    assert disk["evidence_gaps"]
    assert "cleanup.cr_uid_missing" in disk["evidence_gaps"]
    assert disk["inject_result"]["approve_thread_alive"] is True
    # worker_final absent — inject snapshot must not be treated as final
    assert (disk.get("cleanup") or {}).get("worker_final") is None


def test_worker_final_error_blocks_pass_even_if_metrics_ok(tmp_path: Path):
    pin = _pin()
    clock = _FakeClock()
    scrape_n = {"n": 0}
    status = {
        "conditions": [
            {"type": "Selected", "status": "True"},
            {"type": "AllInjected", "status": "True"},
            {"type": "AllRecovered", "status": "False"},
        ],
        "experiment": {
            "containerRecords": [
                {"id": f"default/{pin.pod_name}/server", "phase": "Injected"}
            ]
        },
        "_synthetic": True,
    }

    def transport(*, timeout_s: float) -> CpuSample:
        scrape_n["n"] += 1
        n = scrape_n["n"]
        cores = 0.01 if n <= 9 else (0.12 if n <= 18 else 0.015)
        return CpuSample(
            ok=True,
            cpu_cores=cores,
            counter_scrape_ts=f"{1000 + n * 30}",
            rate_eval_ts=f"{2000 + n}",
            series_id=_SERIES,
            client_monotonic_s=clock(),
        )

    def mesh(_s, p):
        return MeshFaultView(
            injected=True,
            selected=True,
            selected_pods=[p],
            fault_active=True,
            fault_remaining_s=100.0,
            raw_status=status,
            client_monotonic_s=clock(),
        )

    orch = Pr5RunOrchestrator(
        spec=load_pr5_scenario(SCENARIO_YAML),
        ready_replicas=lambda _s: 1,
        resolve_endpoint=lambda _s: pin,
        inject=lambda _s, _p: {},
        await_injected=mesh,
        fault_active=mesh,
        cleanup=lambda _s, _p: CleanupView(
            verified=True,  # runner claimed clean but worker error remains
            cr_gone=True,
            detail="bad",
            cr_uid="uid-x",
            cr_name="cr-x",
            cr_namespace="default",
            ownership={"matched": True, "expected_run_id": "r", "owned_by": "aio"},
            post_delete_get={"gone": True, "returncode": 1},
            post_delete_list={"count": 0, "items": []},
            worker_final={"alive": False, "error": "RuntimeError: boom", "result_summary": None},
        ),
        transport_for_pin=lambda _s, _p: transport,
        clock=clock,
        sleeper=clock.sleep,
        out_dir=tmp_path / "werr",
    )
    ev = orch.run(run_id="t-worker-err-evidence")
    assert ev.verdict != RunVerdict.PASS
    disk = json.loads((tmp_path / "werr" / "verdict.json").read_text(encoding="utf-8"))
    assert disk["verdict"] != "pass"
    assert "worker_final_error" in disk["evidence_gaps"]


def test_baseline_invalid_stops_before_inject(tmp_path: Path):
    pin = _pin()
    clock = _FakeClock()
    injected = {"n": 0}

    def bad_transport(*, timeout_s: float) -> CpuSample:
        raise TimeoutError("prom down")

    def do_inject(_s, _p):
        injected["n"] += 1
        return {}

    orch = Pr5RunOrchestrator(
        spec=load_pr5_scenario(SCENARIO_YAML),
        ready_replicas=lambda _s: 1,
        resolve_endpoint=lambda _s: pin,
        inject=do_inject,
        await_injected=lambda _s, p: MeshFaultView(
            injected=True, selected=True, selected_pods=[p], fault_active=True,
            fault_remaining_s=100.0,
        ),
        cleanup=lambda _s, _p: CleanupView(verified=True, cr_gone=True),
        transport_for_pin=lambda _s, _p: bad_transport,
        clock=clock,
        sleeper=clock.sleep,
        out_dir=tmp_path,
    )
    ev = orch.run(run_id="t-baseline-abort")
    assert injected["n"] == 0
    assert ev.cleanup_attempted is False
    assert ev.verdict == RunVerdict.INCONCLUSIVE
    assert any("baseline:" in r for r in ev.reasons)


def test_insufficient_budget_inconclusive_cleanup(tmp_path: Path):
    pin = _pin()
    clock = _FakeClock()
    scrape_n = {"n": 0}

    def transport(*, timeout_s: float) -> CpuSample:
        scrape_n["n"] += 1
        return CpuSample(
            ok=True,
            cpu_cores=0.01,
            counter_scrape_ts=f"{1000 + scrape_n['n'] * 30}",
            rate_eval_ts=f"{2000 + scrape_n['n']}",
            series_id=_SERIES,
            client_monotonic_s=clock(),
        )

    cleaned = {"n": 0}

    def do_cleanup(_s, _p):
        cleaned["n"] += 1
        return CleanupView(verified=True, cr_gone=True)

    orch = Pr5RunOrchestrator(
        spec=load_pr5_scenario(SCENARIO_YAML),
        ready_replicas=lambda _s: 1,
        resolve_endpoint=lambda _s: pin,
        inject=lambda _s, p: {"manifest": stresschaos_manifest(_s, pinned=p)},
        await_injected=lambda _s, p: MeshFaultView(
            injected=True,
            selected=True,
            selected_pods=[p],
            fault_active=True,
            fault_remaining_s=30.0,  # < 90s window budget
        ),
        cleanup=do_cleanup,
        transport_for_pin=lambda _s, _p: transport,
        clock=clock,
        sleeper=clock.sleep,
        out_dir=tmp_path,
    )
    ev = orch.run(run_id="t-budget")
    assert ev.verdict == RunVerdict.INCONCLUSIVE
    assert any("fault_remaining_s" in r for r in ev.reasons)
    assert ev.during is None
    assert cleaned["n"] == 1
    assert ev.cleanup_attempted is True


def test_cli_run_offline_sim(tmp_path: Path, capsys):
    out = tmp_path / "cli-sim"
    code = measure_main(
        [
            "--run-offline-sim",
            "--scenario",
            str(SCENARIO_YAML),
            "--out",
            str(out),
            "--run-id",
            "cli-sim-1",
        ]
    )
    printed = json.loads(capsys.readouterr().out)
    assert code == 0
    assert printed["verdict"] == "pass"
    assert printed["fault_duration"] == "120s"
    assert printed["fault_duration_s"] == 120.0
    assert printed["baseline_samples"] >= 4
    raw = json.loads((out / "measure-during.json").read_text(encoding="utf-8"))
    assert raw["samples"][0]["series_id"]
    assert raw["samples"][0]["counter_scrape_ts"]


def test_cli_emit_120s(capsys):
    code = measure_main(
        [
            "--emit-stresschaos",
            "--demo-pin",
            "--scenario",
            str(SCENARIO_YAML),
        ]
    )
    doc = yaml.safe_load(capsys.readouterr().out)
    assert code == 0
    assert doc["spec"]["duration"] == "120s"
    assert doc["metadata"]["annotations"]["chaosgen.io/demo-pin"] == "true"
