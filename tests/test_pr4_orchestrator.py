"""PR4 orchestrator — phase order, pin-before-baseline, cleanup-finally."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from chaosgen.lab.pr4_latency_probe import ProbeSample
from chaosgen.lab.pr4_measure import main as measure_main
from chaosgen.lab.pr4_orchestrator import (
    CleanupView,
    MeshFaultView,
    Pr4RunOrchestrator,
    RunVerdict,
)
from chaosgen.lab.pr4_scenario import (
    PinnedEndpoint,
    default_pr4_scenario,
    grpcurl_argv,
    load_pr4_scenario,
    networkchaos_manifest,
)

ROOT = Path(__file__).resolve().parents[1]
SCENARIO_YAML = ROOT / "architecture" / "phase2" / "pr4-scenario.yaml"
PROTO = ROOT / "architecture" / "phase2" / "pr4-cart.proto"


def _pin(uid: str = "uid-1", ip: str = "10.244.0.10") -> PinnedEndpoint:
    return PinnedEndpoint(pod_name="cartservice-0", pod_uid=uid, pod_ip=ip, port=7070)


def _orch(**over) -> Pr4RunOrchestrator:
    pin = over.pop("pin", _pin())
    max_iter = over.pop("max_iter", 20)
    phase_ms = over.pop(
        "phase_ms", {"baseline": 20.0, "during": 220.0, "recovery": 25.0}
    )
    calls = {"i": 0}

    def ordered(*, timeout_s: float):
        i = calls["i"]
        calls["i"] += 1
        if i < max_iter:
            return ProbeSample(ok=True, rtt_ms=phase_ms["baseline"])
        if i < 2 * max_iter:
            return ProbeSample(ok=True, rtt_ms=phase_ms["during"])
        return ProbeSample(ok=True, rtt_ms=phase_ms["recovery"])

    def inject(_s, pinned: PinnedEndpoint):
        return {"success": True, "manifest": networkchaos_manifest(_s, pinned=pinned)}

    base = dict(
        spec=load_pr4_scenario(SCENARIO_YAML),
        ready_replicas=lambda _s: 1,
        resolve_endpoint=lambda _s: pin,
        inject=inject,
        await_injected=lambda _s, p: MeshFaultView(
            injected=True,
            selected=True,
            selected_pods=[p],
            fault_active=True,
            fault_remaining_s=50.0,
        ),
        fault_active=lambda _s, p: MeshFaultView(
            injected=True,
            selected=True,
            selected_pods=[p],
            fault_active=True,
            fault_remaining_s=40.0,
        ),
        cleanup=lambda _s, _p: CleanupView(verified=True, cr_gone=True),
        transport_for_pin=lambda _s, _p: ordered,
        sleeper=lambda _s: None,
        max_iterations_per_window=max_iter,
    )
    base.update(over)
    return Pr4RunOrchestrator(**base)


def test_flow_pin_before_baseline_before_inject():
    spec = load_pr4_scenario(SCENARIO_YAML)
    assert spec.flow.index("resolve_and_pin_pod") < spec.flow.index("measure_baseline")
    assert spec.flow.index("measure_baseline") < spec.flow.index("inject")
    assert spec.flow.index("await_injected_verify_pin") < spec.flow.index("measure_during")
    assert spec.flow.index("await_cleanup_verified") < spec.flow.index("measure_recovery")


def test_manifest_requires_pin_and_targets_pod():
    with pytest.raises(ValueError, match="pinned"):
        networkchaos_manifest(default_pr4_scenario())
    pin = _pin()
    m = networkchaos_manifest(default_pr4_scenario(), pinned=pin)
    assert "externalTargets" not in m["spec"]
    assert m["spec"]["selector"]["pods"] == {"default": [pin.pod_name]}
    assert "labelSelectors" not in m["spec"]["selector"]
    assert m["spec"]["mode"] == "all"
    assert m["metadata"]["labels"]["chaosgen.io/pinned-pod-uid"] == pin.pod_uid


def test_grpcurl_argv_uses_proto_plaintext_and_pod_ip():
    spec = load_pr4_scenario(SCENARIO_YAML)
    spec = replace(spec, probe=replace(spec.probe, proto_path=str(PROTO)))
    pin = _pin(ip="10.244.9.9")
    argv = grpcurl_argv(spec, pinned=pin)
    assert "-plaintext" in argv
    assert str(PROTO) in argv
    assert "10.244.9.9:7070" in argv


def test_probe_host_does_not_replace_pin_pod_ip_in_manifest():
    pin = PinnedEndpoint(
        pod_name="cartservice-0",
        pod_uid="uid-1",
        pod_ip="10.42.2.51",
        port=7070,
        probe_host="127.0.0.1",
    )
    assert pin.host_port() == "127.0.0.1:7070"
    assert pin.identity()["pod_ip"] == "10.42.2.51"
    m = networkchaos_manifest(default_pr4_scenario(), pinned=pin)
    assert m["metadata"]["annotations"]["chaosgen.io/pinned-pod-ip"] == "10.42.2.51"
    assert "127.0.0.1" not in json.dumps(m)


def test_orchestrator_happy_path_pass():
    ev = _orch().run(run_id="t-pass")
    assert ev.verdict == RunVerdict.PASS
    assert "resolve_and_pin_pod" in ev.flow_executed
    assert ev.flow_executed.index("resolve_and_pin_pod") < ev.flow_executed.index(
        "measure_baseline"
    )
    assert ev.inject_result and "manifest" in ev.inject_result
    pods = ev.inject_result["manifest"]["spec"]["selector"]["pods"]
    assert pods["default"] == ["cartservice-0"]
    assert ev.cleanup_attempted is True


def test_mesh_selected_mismatch_inconclusive():
    pin_a = _pin(uid="uid-a", ip="10.0.0.1")
    pin_b = _pin(uid="uid-b", ip="10.0.0.2")
    orch = _orch(
        pin=pin_a,
        await_injected=lambda _s, _p: MeshFaultView(
            injected=True,
            selected=True,
            selected_pods=[pin_b],
            fault_active=True,
            fault_remaining_s=50.0,
        ),
    )
    ev = orch.run(run_id="t-mismatch")
    assert ev.verdict == RunVerdict.INCONCLUSIVE
    assert any("mesh_selected_pod_mismatch" in r for r in ev.reasons)
    assert ev.cleanup_attempted is True


def test_cleanup_runs_when_during_probe_fails():
    pin = _pin()
    cleaned = {"n": 0}
    max_iter = 5
    calls = {"i": 0}
    spec = load_pr4_scenario(SCENARIO_YAML)
    spec = replace(
        spec, probe=replace(spec.probe, min_samples_per_window=5, max_error_rate=0.5)
    )

    def mixed(*, timeout_s: float):
        calls["i"] += 1
        if calls["i"] <= max_iter:
            return ProbeSample(ok=True, rtt_ms=20.0)
        raise RuntimeError("probe_boom")

    def do_cleanup(_s, _p):
        cleaned["n"] += 1
        return CleanupView(verified=True, cr_gone=True)

    orch = Pr4RunOrchestrator(
        spec=spec,
        ready_replicas=lambda _s: 1,
        resolve_endpoint=lambda _s: pin,
        inject=lambda _s, p: {"manifest": networkchaos_manifest(_s, pinned=p)},
        await_injected=lambda _s, p: MeshFaultView(
            injected=True,
            selected=True,
            selected_pods=[p],
            fault_active=True,
            fault_remaining_s=50.0,
        ),
        fault_active=lambda _s, p: MeshFaultView(
            injected=True,
            selected=True,
            selected_pods=[p],
            fault_active=True,
            fault_remaining_s=40.0,
        ),
        cleanup=do_cleanup,
        transport_for_pin=lambda _s, _p: mixed,
        sleeper=lambda _s: None,
        max_iterations_per_window=max_iter,
    )
    ev = orch.run(run_id="t-cleanup")
    assert cleaned["n"] == 1
    assert ev.cleanup_attempted is True
    assert ev.verdict != RunVerdict.PASS


def test_fault_expired_during_window_inconclusive():
    pin = _pin()
    max_iter = 5
    calls = {"i": 0}
    fault_n = {"n": 0}
    spec = load_pr4_scenario(SCENARIO_YAML)
    spec = replace(
        spec, probe=replace(spec.probe, min_samples_per_window=5, max_error_rate=0.5)
    )

    def transport(*, timeout_s: float):
        calls["i"] += 1
        return ProbeSample(ok=True, rtt_ms=20.0 if calls["i"] <= max_iter else 220.0)

    def fault_active(_s, p):
        fault_n["n"] += 1
        if fault_n["n"] > 1:
            return MeshFaultView(
                injected=True,
                selected=True,
                selected_pods=[p],
                fault_active=False,
                fault_remaining_s=0.0,
            )
        return MeshFaultView(
            injected=True,
            selected=True,
            selected_pods=[p],
            fault_active=True,
            fault_remaining_s=40.0,
        )

    orch = Pr4RunOrchestrator(
        spec=spec,
        ready_replicas=lambda _s: 1,
        resolve_endpoint=lambda _s: pin,
        inject=lambda _s, p: {"manifest": networkchaos_manifest(_s, pinned=p)},
        await_injected=lambda _s, p: MeshFaultView(
            injected=True,
            selected=True,
            selected_pods=[p],
            fault_active=True,
            fault_remaining_s=50.0,
        ),
        fault_active=fault_active,
        cleanup=lambda _s, _p: CleanupView(verified=True, cr_gone=True),
        transport_for_pin=lambda _s, _p: transport,
        sleeper=lambda _s: None,
        max_iterations_per_window=max_iter,
    )
    ev = orch.run(run_id="t-expire")
    assert ev.verdict == RunVerdict.INCONCLUSIVE
    assert any("fault_expired" in r for r in ev.reasons)


def test_cleanup_unverified_skips_recovery_keeps_evidence():
    pin = _pin()
    max_iter = 5
    calls = {"i": 0}
    spec = load_pr4_scenario(SCENARIO_YAML)
    spec = replace(
        spec, probe=replace(spec.probe, min_samples_per_window=5, max_error_rate=0.5)
    )

    def transport(*, timeout_s: float):
        calls["i"] += 1
        return ProbeSample(ok=True, rtt_ms=20.0 if calls["i"] <= max_iter else 220.0)

    orch = Pr4RunOrchestrator(
        spec=spec,
        ready_replicas=lambda _s: 1,
        resolve_endpoint=lambda _s: pin,
        inject=lambda _s, p: {"manifest": networkchaos_manifest(_s, pinned=p)},
        await_injected=lambda _s, p: MeshFaultView(
            injected=True,
            selected=True,
            selected_pods=[p],
            fault_active=True,
            fault_remaining_s=50.0,
        ),
        fault_active=lambda _s, p: MeshFaultView(
            injected=True,
            selected=True,
            selected_pods=[p],
            fault_active=True,
            fault_remaining_s=40.0,
        ),
        cleanup=lambda _s, _p: CleanupView(verified=False, detail="cr still present"),
        transport_for_pin=lambda _s, _p: transport,
        sleeper=lambda _s: None,
        max_iterations_per_window=max_iter,
    )
    ev = orch.run(run_id="t-unclean")
    assert ev.cleanup_attempted is True
    assert ev.during is not None
    assert ev.recovery is None
    assert any("cleanup_unverified" in r for r in ev.reasons)


def test_cli_dry_run_and_emit(capsys):
    code = measure_main(["--dry-run", "--scenario", str(SCENARIO_YAML)])
    payload = __import__("json").loads(capsys.readouterr().out)
    assert code == 0
    assert payload["verdict"] == "pass"
    assert "resolve_and_pin_pod" in payload["flow_executed"]

    code2 = measure_main(
        ["--emit-networkchaos", "--pod-name", "cart-x", "--scenario", str(SCENARIO_YAML)]
    )
    doc = yaml.safe_load(capsys.readouterr().out)
    assert code2 == 0
    assert doc["spec"]["selector"]["pods"]["default"] == ["cart-x"]
    assert "labelSelectors" not in doc["spec"]["selector"]


def test_selected_true_all_injected_false_refuses_during():
    """Live gap regression: Selected without AllInjected must not start during."""
    from chaosgen.lab.pr4_orchestrator import parse_networkchaos_status

    pin = _pin()
    status = {
        "conditions": [
            {"type": "Selected", "status": "True"},
            {"type": "AllInjected", "status": "False"},
            {"type": "AllRecovered", "status": "False"},
            {"type": "Paused", "status": "False"},
        ],
        "experiment": {
            "containerRecords": [
                {
                    "id": "default/cartservice-0",
                    "phase": "Not Injected/Wait",
                    "injectedCount": 0,
                    "recoveredCount": 0,
                }
            ],
            "desiredPhase": "Run",
        },
        "instances": {"default/cartservice-0": 1},
    }
    view = parse_networkchaos_status(
        status, pinned=pin, fault_remaining_s=50.0, client_monotonic_s=100.0
    )
    assert view.selected is True
    assert view.injected is False
    assert view.fault_active is False
    assert view.raw_status is not None

    orch = _orch(
        await_injected=lambda _s, _p: view,
    )
    ev = orch.run(run_id="t-selected-not-injected")
    assert ev.verdict == RunVerdict.INCONCLUSIVE
    assert any("selected_but_not_all_injected" in r for r in ev.reasons)
    assert ev.during is None
    assert ev.mesh_at_during_start is not None
    assert ev.mesh_at_during_start.raw_status == status
    assert ev.cleanup_attempted is True


def test_remaining_s_uses_single_client_monotonic_clock():
    from chaosgen.lab.pr4_orchestrator import remaining_s_from_client_monotonic

    # Same clock domain only — not apiserver creationTimestamp.
    rem = remaining_s_from_client_monotonic(
        inject_started_mono=1000.0, now_mono=1010.0, duration_s=60.0
    )
    assert rem == 50.0
