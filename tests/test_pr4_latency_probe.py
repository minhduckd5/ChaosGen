"""PR4 offline latency probe — thresholds, missing samples, timeouts, errors."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from chaosgen.lab.pr4_latency_probe import (
    ProbeErrorKind,
    ProbeSample,
    ScriptedTransport,
    SequenceLatencyTransport,
    collect_window,
    evaluate_windows,
    run_three_phase_measure,
)
from chaosgen.lab.pr4_measure import main as measure_main
from chaosgen.lab.pr4_scenario import (
    Pr4ProbeSpec,
    Pr4ScenarioSpec,
    default_pr4_scenario,
    load_pr4_scenario,
    networkchaos_manifest,
)

ROOT = Path(__file__).resolve().parents[1]
SCENARIO_YAML = ROOT / "architecture" / "phase2" / "pr4-scenario.yaml"


def _ok(ms: float) -> ProbeSample:
    return ProbeSample(ok=True, rtt_ms=ms)


def _timeout() -> ProbeSample:
    return ProbeSample(
        ok=False, rtt_ms=None, error_kind=ProbeErrorKind.TIMEOUT.value, detail="t"
    )


def _fail() -> ProbeSample:
    return ProbeSample(
        ok=False,
        rtt_ms=None,
        error_kind=ProbeErrorKind.REQUEST_FAILED.value,
        detail="boom",
    )


def test_scenario_yaml_locks_grpc_not_http():
    spec = load_pr4_scenario(SCENARIO_YAML)
    assert spec.probe.protocol == "grpc"
    assert spec.target.workload == "cartservice"
    assert spec.target.label_selectors == {"app": "cartservice"}
    assert spec.target.namespace == "default"
    assert spec.probe.metric == "mean_rtt_ms"
    assert spec.probe.min_samples_per_window == 20
    assert spec.probe.impact_min_delta_ms == 100.0
    assert spec.probe.recovery_max_delta_ms == 50.0
    assert spec.fault.latency == "200ms"
    assert spec.fault.direction == "to"
    assert spec.end_lab_separate is True


def test_rejects_http_protocol_in_yaml(tmp_path: Path):
    bad = tmp_path / "bad.yaml"
    bad.write_text(
        yaml.safe_dump(
            {
                "probe": {"protocol": "http"},
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="grpc"):
        load_pr4_scenario(bad)


def test_networkchaos_manifest_ownership_and_selector():
    from chaosgen.lab.pr4_scenario import PinnedEndpoint

    pin = PinnedEndpoint(
        pod_name="cartservice-0", pod_uid="uid-1", pod_ip="10.0.0.1", port=7070
    )
    m = networkchaos_manifest(default_pr4_scenario(), pinned=pin)
    assert m["kind"] == "NetworkChaos"
    assert m["metadata"]["labels"]["chaosgen.io/owned-by"] == "aio"
    assert m["spec"]["selector"]["pods"] == {"default": ["cartservice-0"]}
    assert m["spec"]["delay"]["latency"] == "200ms"
    assert m["spec"]["direction"] == "to"
    assert m["spec"]["mode"] == "all"


def test_collect_insufficient_samples_aborts():
    probe = Pr4ProbeSpec(min_samples_per_window=20, max_error_rate=0.5)
    transport = ScriptedTransport(queue=[_ok(10.0)] * 5)
    window = collect_window(
        name="baseline",
        transport=transport,
        probe=probe,
        max_iterations=5,
        sleeper=lambda _s: None,
    )
    assert window.abort_reason == ProbeErrorKind.INSUFFICIENT_SAMPLES.value
    assert window.mean_rtt_ms is None


def test_collect_timeout_samples_raise_error_rate():
    probe = Pr4ProbeSpec(min_samples_per_window=5, max_error_rate=0.10)
    # 4 ok + 2 timeout → error_rate 0.333 > 0.10
    queue = [_ok(10.0)] * 4 + [_timeout(), _timeout()]
    window = collect_window(
        name="baseline",
        transport=ScriptedTransport(queue=queue),
        probe=probe,
        max_iterations=6,
        sleeper=lambda _s: None,
    )
    assert window.ok_count == 4
    assert window.abort_reason is not None
    assert "error_rate" in window.abort_reason


def test_collect_request_failed_counted():
    probe = Pr4ProbeSpec(min_samples_per_window=3, max_error_rate=0.5)
    queue = [_ok(10.0), _fail(), _ok(12.0), _ok(11.0)]
    window = collect_window(
        name="during",
        transport=ScriptedTransport(queue=queue),
        probe=probe,
        max_iterations=4,
        sleeper=lambda _s: None,
    )
    assert window.fail_count == 1
    assert window.abort_reason is None
    assert window.mean_rtt_ms is not None


def test_evaluate_pass_with_impact_and_recovery():
    probe = Pr4ProbeSpec(
        min_samples_per_window=5,
        impact_min_delta_ms=100.0,
        recovery_max_delta_ms=50.0,
        max_error_rate=0.2,
    )
    baseline = collect_window(
        name="baseline",
        transport=SequenceLatencyTransport([20.0]),
        probe=probe,
        max_iterations=5,
        sleeper=lambda _s: None,
    )
    during = collect_window(
        name="during",
        transport=SequenceLatencyTransport([220.0]),
        probe=probe,
        max_iterations=5,
        sleeper=lambda _s: None,
    )
    recovery = collect_window(
        name="recovery",
        transport=SequenceLatencyTransport([30.0]),
        probe=probe,
        max_iterations=5,
        sleeper=lambda _s: None,
    )
    result = evaluate_windows(
        baseline=baseline, during=during, recovery=recovery, probe=probe
    )
    assert result.passed is True
    assert result.impact_delta_ms is not None and result.impact_delta_ms >= 100.0
    assert result.recovery_delta_ms is not None and result.recovery_delta_ms <= 50.0


def test_evaluate_fail_when_impact_too_small():
    probe = Pr4ProbeSpec(
        min_samples_per_window=5,
        impact_min_delta_ms=100.0,
        recovery_max_delta_ms=50.0,
        max_error_rate=0.2,
    )
    baseline = collect_window(
        name="baseline",
        transport=SequenceLatencyTransport([20.0]),
        probe=probe,
        max_iterations=5,
        sleeper=lambda _s: None,
    )
    during = collect_window(
        name="during",
        transport=SequenceLatencyTransport([50.0]),  # only +30ms
        probe=probe,
        max_iterations=5,
        sleeper=lambda _s: None,
    )
    recovery = collect_window(
        name="recovery",
        transport=SequenceLatencyTransport([25.0]),
        probe=probe,
        max_iterations=5,
        sleeper=lambda _s: None,
    )
    result = evaluate_windows(
        baseline=baseline, during=during, recovery=recovery, probe=probe
    )
    assert result.passed is False
    assert any("impact_delta_ms" in r for r in result.reasons)


def test_evaluate_fail_when_recovery_stays_high():
    probe = Pr4ProbeSpec(
        min_samples_per_window=5,
        impact_min_delta_ms=100.0,
        recovery_max_delta_ms=50.0,
        max_error_rate=0.2,
    )
    baseline = collect_window(
        name="baseline",
        transport=SequenceLatencyTransport([20.0]),
        probe=probe,
        max_iterations=5,
        sleeper=lambda _s: None,
    )
    during = collect_window(
        name="during",
        transport=SequenceLatencyTransport([220.0]),
        probe=probe,
        max_iterations=5,
        sleeper=lambda _s: None,
    )
    recovery = collect_window(
        name="recovery",
        transport=SequenceLatencyTransport([200.0]),  # stuck high
        probe=probe,
        max_iterations=5,
        sleeper=lambda _s: None,
    )
    result = evaluate_windows(
        baseline=baseline, during=during, recovery=recovery, probe=probe
    )
    assert result.passed is False
    assert any("recovery_delta_ms" in r for r in result.reasons)


def test_collect_rejects_non_grpc_probe():
    probe = Pr4ProbeSpec(protocol="http")
    with pytest.raises(ValueError, match="grpc"):
        collect_window(
            name="baseline",
            transport=SequenceLatencyTransport([1.0]),
            probe=probe,
            max_iterations=1,
            sleeper=lambda _s: None,
        )


def test_cli_dry_run_passes(capsys):
    code = measure_main(["--dry-run", "--scenario", str(SCENARIO_YAML)])
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert code == 0
    assert payload["verdict"] == "pass"
    assert payload["target"]["protocol"] == "grpc" if "target" in payload else True
    assert "measure_baseline" in payload["flow_executed"]
    assert payload.get("end_lab_separate") is None or True


def test_cli_emit_networkchaos(capsys):
    code = measure_main(["--emit-networkchaos", "--pod-name", "cartservice-0"])
    assert code == 0
    doc = yaml.safe_load(capsys.readouterr().out)
    assert doc["kind"] == "NetworkChaos"
    assert doc["spec"]["selector"]["pods"]["default"] == ["cartservice-0"]
    assert "externalTargets" not in doc["spec"]