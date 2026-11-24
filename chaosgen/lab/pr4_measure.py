"""PR4 measure CLI — emit manifests + live baseline/during/recovery windows."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any, Optional

import yaml

from chaosgen.lab.pr4_latency_probe import (
    SequenceLatencyTransport,
    WindowResult,
    collect_window,
    evaluate_windows,
    grpcurl_transport,
)
from chaosgen.lab.pr4_orchestrator import (
    CleanupView,
    MeshFaultView,
    Pr4RunOrchestrator,
    RunVerdict,
)
from chaosgen.lab.pr4_scenario import (
    PinnedEndpoint,
    Pr4ScenarioSpec,
    default_pr4_scenario,
    grpcurl_argv,
    load_pr4_scenario,
    networkchaos_manifest,
)

_REPO = Path(__file__).resolve().parents[2]


def _dry_run_transport(phase_hint: str) -> SequenceLatencyTransport:
    if phase_hint == "baseline":
        return SequenceLatencyTransport(latencies_ms=[18.0, 20.0, 22.0, 19.0])
    if phase_hint == "during":
        return SequenceLatencyTransport(latencies_ms=[210.0, 225.0, 230.0, 215.0])
    return SequenceLatencyTransport(latencies_ms=[22.0, 24.0, 21.0, 23.0])


def _resolve_spec(path: Optional[Path]) -> Pr4ScenarioSpec:
    spec = load_pr4_scenario(path) if path else default_pr4_scenario()
    proto = Path(spec.probe.proto_path)
    if not proto.is_file():
        cand = _REPO / spec.probe.proto_path
        if cand.is_file():
            spec = replace(spec, probe=replace(spec.probe, proto_path=str(cand)))
    return spec


def _build_pin(args: argparse.Namespace, *, port: int) -> PinnedEndpoint:
    probe_host = (getattr(args, "probe_host", None) or "").strip() or None
    return PinnedEndpoint(
        pod_name=args.pod_name,
        pod_uid=args.pod_uid,
        pod_ip=args.pod_ip,
        port=port,
        probe_host=probe_host,
    )


def _window_to_dict(window: WindowResult) -> dict[str, Any]:
    return {
        "name": window.name,
        "mean_rtt_ms": window.mean_rtt_ms,
        "error_rate": window.error_rate,
        "ok_count": window.ok_count,
        "fail_count": window.fail_count,
        "abort_reason": window.abort_reason,
        "samples": [asdict(s) for s in window.samples],
    }


def _load_window(path: Path) -> WindowResult:
    raw = json.loads(path.read_text(encoding="utf-8"))
    samples_raw = raw.get("samples") or []
    from chaosgen.lab.pr4_latency_probe import ProbeSample

    samples = [
        ProbeSample(
            ok=bool(s.get("ok")),
            rtt_ms=s.get("rtt_ms"),
            error_kind=s.get("error_kind"),
            detail=str(s.get("detail") or ""),
        )
        for s in samples_raw
    ]
    window = WindowResult(
        name=str(raw.get("name") or path.stem),
        samples=samples,
        mean_rtt_ms=raw.get("mean_rtt_ms"),
        error_rate=float(raw.get("error_rate") or 0.0),
        ok_count=int(raw.get("ok_count") or 0),
        fail_count=int(raw.get("fail_count") or 0),
        abort_reason=raw.get("abort_reason"),
    )
    return window


def _write_json(path: Optional[Path], payload: dict[str, Any]) -> None:
    text = json.dumps(payload, indent=2) + "\n"
    if path is None:
        sys.stdout.write(text)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    sys.stdout.write(f"wrote {path}\n")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="PR4 cartservice latency measure")
    parser.add_argument("--scenario", type=Path, default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--emit-networkchaos", action="store_true")
    parser.add_argument("--emit-spec", action="store_true")
    parser.add_argument("--emit-grpcurl", action="store_true")
    # --- START MODIFICATION ---
    # Live window measure + evaluate; probe_host dial-only (never pin identity)
    parser.add_argument(
        "--measure-window",
        choices=("baseline", "during", "recovery"),
        default=None,
        help="Collect one live gRPC window via grpcurl against probe endpoint",
    )
    parser.add_argument(
        "--evaluate",
        action="store_true",
        help="Evaluate three window JSON files against locked thresholds",
    )
    parser.add_argument("--baseline-json", type=Path, default=None)
    parser.add_argument("--during-json", type=Path, default=None)
    parser.add_argument("--recovery-json", type=Path, default=None)
    parser.add_argument(
        "--probe-host",
        default=None,
        help="Dial host only (e.g. 127.0.0.1 with port-forward). Does not replace --pod-ip pin.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Write measure/evaluate JSON to this path (default: stdout)",
    )
    # --- END MODIFICATION ---
    parser.add_argument("--pod-ip", default="10.244.0.10")
    parser.add_argument("--pod-uid", default="uid-pr4-cart-1")
    parser.add_argument("--pod-name", default="cartservice-pr4")
    parser.add_argument("--max-iterations", type=int, default=None)
    args = parser.parse_args(argv)

    spec = _resolve_spec(args.scenario)
    pin = _build_pin(args, port=spec.probe.service_port)

    if args.emit_networkchaos:
        # Manifest always uses cluster pod_ip identity, never probe_host.
        yaml.safe_dump(
            networkchaos_manifest(spec, pinned=pin), sys.stdout, sort_keys=False
        )
        return 0

    if args.emit_spec:
        json.dump(spec.to_dict(), sys.stdout, indent=2, default=str)
        sys.stdout.write("\n")
        return 0

    if args.emit_grpcurl:
        argv_g = grpcurl_argv(spec, pinned=pin)
        json.dump(
            {
                "argv": argv_g,
                "shell": " ".join(argv_g),
                "tls_mode": spec.probe.tls_mode,
                "proto_path": spec.probe.proto_path,
                "pinned": pin.identity(),
                "probe_endpoint": pin.host_port(),
                "probe_host": pin.probe_host,
                "reachability": (
                    "Dial probe_endpoint (pod IP:7070 in-cluster, or "
                    f"kubectl -n {spec.target.namespace} port-forward "
                    f"pod/{args.pod_name} 7070:7070 then --probe-host 127.0.0.1). "
                    "Keep --pod-ip as the real cluster pod IP in pin.json."
                ),
                "notes": [
                    "plaintext only — boutique cartservice has no TLS on 7070",
                    "schema from -proto (architecture/phase2/pr4-cart.proto)",
                    "pin pod before baseline; NetworkChaos selector.pods matches pin",
                    "never write 127.0.0.1 into pin.pod_ip",
                ],
            },
            sys.stdout,
            indent=2,
        )
        sys.stdout.write("\n")
        return 0

    if args.evaluate:
        if not (args.baseline_json and args.during_json and args.recovery_json):
            parser.error(
                "--evaluate requires --baseline-json --during-json --recovery-json"
            )
        baseline = _load_window(args.baseline_json)
        during = _load_window(args.during_json)
        recovery = _load_window(args.recovery_json)
        result = evaluate_windows(
            baseline=baseline,
            during=during,
            recovery=recovery,
            probe=spec.probe,
        )
        payload = {
            "passed": result.passed,
            "impact_delta_ms": result.impact_delta_ms,
            "recovery_delta_ms": result.recovery_delta_ms,
            "reasons": list(result.reasons),
            "baseline_mean_rtt_ms": baseline.mean_rtt_ms,
            "during_mean_rtt_ms": during.mean_rtt_ms,
            "recovery_mean_rtt_ms": recovery.mean_rtt_ms,
            "thresholds": {
                "impact_min_delta_ms": spec.probe.impact_min_delta_ms,
                "recovery_max_delta_ms": spec.probe.recovery_max_delta_ms,
                "max_error_rate": spec.probe.max_error_rate,
                "min_samples_per_window": spec.probe.min_samples_per_window,
            },
            "pinned": pin.identity(),
            "probe_endpoint": pin.host_port(),
        }
        _write_json(args.out, payload)
        return 0 if result.passed else 1

    if args.measure_window:
        transport = grpcurl_transport(spec, pinned=pin)
        window = collect_window(
            name=args.measure_window,
            transport=transport,
            probe=spec.probe,
            max_iterations=args.max_iterations,
        )
        payload = {
            **_window_to_dict(window),
            "pinned": pin.identity(),
            "probe_endpoint": pin.host_port(),
            "probe_host": pin.probe_host,
            "scenario_id": spec.scenario_id,
        }
        _write_json(args.out, payload)
        return 1 if window.abort_reason else 0

    if not args.dry_run:
        parser.error(
            "specify --dry-run, --emit-networkchaos, --emit-spec, --emit-grpcurl, "
            "--measure-window, or --evaluate"
        )

    max_iter = args.max_iterations or max(spec.probe.min_samples_per_window, 20)
    calls = {"i": 0}

    def ordered_transport(*, timeout_s: float):
        i = calls["i"]
        calls["i"] += 1
        if i < max_iter:
            return _dry_run_transport("baseline")(timeout_s=timeout_s)
        if i < 2 * max_iter:
            return _dry_run_transport("during")(timeout_s=timeout_s)
        return _dry_run_transport("recovery")(timeout_s=timeout_s)

    def inject(_s, pinned: PinnedEndpoint):
        return {
            "success": True,
            "manifest": networkchaos_manifest(spec, pinned=pinned),
        }

    orch = Pr4RunOrchestrator(
        spec=spec,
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
            fault_remaining_s=45.0,
        ),
        cleanup=lambda _s, _p: CleanupView(verified=True, cr_gone=True),
        transport_for_pin=lambda _s, _p: ordered_transport,
        sleeper=lambda _s: None,
        max_iterations_per_window=max_iter,
    )
    evidence = orch.run(run_id="pr4-dry-run")
    out = evidence.to_dict()
    out["flow"] = list(spec.flow)
    out["blast_radius"] = (
        "All egress from pinned cartservice pod (direction=to); "
        "not Redis-scoped — destination_scoped=false; selector.pods=[pinned]"
    )
    out["limits"] = [
        "PR3 proven local/mock/render only — not live cluster Mesh ops",
        "This CLI does not helm install/uninstall or apply NetworkChaos",
        "Web build remains blocked (tsc baseline WIP)",
    ]
    json.dump(out, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0 if evidence.verdict == RunVerdict.PASS else 1


if __name__ == "__main__":
    raise SystemExit(main())
