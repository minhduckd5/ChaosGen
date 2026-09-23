"""PR5 CLI — emit StressChaos / dry-run / offline orchestration sim (no cluster mutate)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Optional

import yaml

from chaosgen.lab.pr4_orchestrator import CleanupView, MeshFaultView, RunVerdict
from chaosgen.lab.pr4_scenario import PinnedEndpoint
from chaosgen.lab.pr5_cpu_probe import CpuSample
from chaosgen.lab.pr5_orchestrator import Pr5RunOrchestrator
from chaosgen.lab.pr5_scenario import (
    default_pr5_scenario,
    load_pr5_scenario,
    stresschaos_manifest,
)

# Documented demo-only pin — never used unless --demo-pin is explicit.
_DEMO_PIN = PinnedEndpoint(
    pod_name="cartservice-offline-pin",
    pod_uid="00000000-0000-0000-0000-000000000000",
    pod_ip="127.0.0.1",
)

_SERIES = "job=k3s|instance=x|namespace=default|pod=cartservice-offline-pin|container=server"


def _pin_from_args(args: argparse.Namespace) -> PinnedEndpoint:
    fields = {
        "pod-name": args.pod_name,
        "pod-uid": args.pod_uid,
        "pod-ip": args.pod_ip,
    }
    present = {k: v for k, v in fields.items() if v}
    missing = [k for k, v in fields.items() if not v]
    if present and missing:
        raise ValueError(
            f"incomplete pin: missing {', '.join(missing)} "
            f"(provided {', '.join(present)})"
        )
    if missing:
        raise ValueError(
            "emit requires --pod-name, --pod-uid, and --pod-ip "
            "(or pass --demo-pin for a labeled offline demo artifact)"
        )
    return PinnedEndpoint(
        pod_name=str(args.pod_name),
        pod_uid=str(args.pod_uid),
        pod_ip=str(args.pod_ip),
        port=int(args.pod_port or 7070),
    )


class _FakeClock:
    """Deterministic monotonic clock; sleeper advances time instantly."""

    def __init__(self, start: float = 0.0) -> None:
        self.t = float(start)

    def __call__(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += max(0.0, float(seconds))


def build_offline_sim_orchestrator(
    spec: Any,
    *,
    out_dir: Optional[Path] = None,
    pin: Optional[PinnedEndpoint] = None,
    run_id: Optional[str] = None,
) -> Pr5RunOrchestrator:
    """Wire fake clock/transports for full Option A flow (no cluster I/O).

    Identity and fault remaining are consistent across inject / mesh / cleanup:
    - ``run_id`` is shared (CLI/test run id, not a hard-coded offline-sim string)
    - CR name uses ManifestWriter-aligned suffix ``-resource-exhaustion-0``
    - ``fault_remaining_s`` = duration_s − (now − inject_started_mono)
    """
    pinned = pin or _DEMO_PIN
    clock = _FakeClock()
    scrape_n = {"n": 0}
    phase = {"name": "baseline"}
    sim_run_id = str(run_id or "offline-sim")
    # Align with ChaosOrchestrator + ManifestWriter (fault_index 0).
    cr_name = f"{spec.fault.name}-resource-exhaustion-0"
    cr_uid = f"offline-sim-uid-{sim_run_id}"
    inject_started_mono: dict[str, Optional[float]] = {"t": None}

    def transport(*, timeout_s: float) -> CpuSample:
        scrape_n["n"] += 1
        n = scrape_n["n"]
        # Unique counter scrape ts every poll → all fresh under counter_freshness.
        counter_ts = f"{1000.0 + n * 30.0}"
        rate_ts = f"{2000.0 + n}"
        if phase["name"] == "during":
            cores = 0.12
        elif phase["name"] == "recovery":
            cores = 0.015
        else:
            cores = 0.01
        return CpuSample(
            ok=True,
            cpu_cores=cores,
            counter_scrape_ts=counter_ts,
            rate_eval_ts=rate_ts,
            series_id=_SERIES,
            client_monotonic_s=clock(),
        )

    def transport_for_pin(_s: Any, _p: PinnedEndpoint):
        # Mark phase transitions by flow position via call wrapper below.
        return transport

    # Wrap to flip phase based on orchestrator progress (inject → during).
    original_transport_for_pin = transport_for_pin

    def transport_for_pin_phased(s: Any, p: PinnedEndpoint):
        inner = original_transport_for_pin(s, p)

        def _call(*, timeout_s: float) -> CpuSample:
            return inner(timeout_s=timeout_s)

        return _call

    injected_flag = {"done": False}

    def _fault_remaining_s() -> float:
        start = inject_started_mono["t"]
        if start is None:
            return float(spec.fault.duration_s)
        return float(spec.fault.duration_s) - (float(clock()) - float(start))

    def _synth_status(p: PinnedEndpoint, *, injected: bool = True) -> dict[str, Any]:
        # Synthetic Mesh status for offline evidence (not live history).
        return {
            "conditions": [
                {"type": "Selected", "status": "True"},
                {"type": "AllInjected", "status": "True" if injected else "False"},
                {"type": "AllRecovered", "status": "False"},
            ],
            "experiment": {
                "containerRecords": [
                    {
                        "id": f"default/{p.pod_name}/server",
                        "phase": "Injected" if injected else "Not Injected",
                        "injectedCount": 1 if injected else 0,
                    }
                ]
            },
            "_synthetic": True,
        }

    def inject(s: Any, p: PinnedEndpoint) -> dict[str, Any]:
        injected_flag["done"] = True
        phase["name"] = "during"
        inject_started_mono["t"] = float(clock())
        manifest = stresschaos_manifest(s, pinned=p, demo_pin=True)
        # Same CR identity as cleanup (ManifestWriter-aligned name + run-id).
        manifest["metadata"]["name"] = cr_name
        labels = manifest["metadata"].setdefault("labels", {})
        labels["chaosgen.io/run-id"] = sim_run_id
        labels["chaosgen.io/owned-by"] = "aio"
        return {
            "success": True,
            "offline_sim": True,
            "expected_run_id": sim_run_id,
            "declared_manifest": {
                "kind": "StressChaos",
                "name": cr_name,
                "namespace": str(s.target.namespace),
                "source": "offline_sim_manifest_writer_aligned",
            },
            "manifest": manifest,
            "approve_thread_alive": False,
        }

    def await_injected(_s: Any, p: PinnedEndpoint) -> MeshFaultView:
        remaining = _fault_remaining_s()
        return MeshFaultView(
            injected=True,
            selected=True,
            selected_pods=[p],
            fault_active=remaining > 0,
            fault_remaining_s=remaining,
            detail="offline_sim_all_injected",
            raw_status=_synth_status(p),
            client_monotonic_s=clock(),
        )

    def fault_active(_s: Any, p: PinnedEndpoint) -> MeshFaultView:
        remaining = _fault_remaining_s()
        return MeshFaultView(
            injected=True,
            selected=True,
            selected_pods=[p],
            fault_active=remaining > 0,
            fault_remaining_s=remaining,
            detail="offline_sim_fault_active",
            raw_status=_synth_status(p),
            client_monotonic_s=clock(),
        )

    def cleanup(_s: Any, _p: PinnedEndpoint) -> CleanupView:
        phase["name"] = "recovery"
        return CleanupView(
            verified=True,
            cr_gone=True,
            detail="offline_sim_cleanup",
            cr_uid=cr_uid,
            cr_name=cr_name,
            cr_namespace=str(spec.target.namespace),
            ownership={
                "owned_by": "aio",
                "run_id": sim_run_id,
                "expected_run_id": sim_run_id,
                "matched": True,
                "_synthetic": True,
            },
            post_delete_get={
                "returncode": 1,
                "stdout": "",
                "stderr": "NotFound",
                "gone": True,
                "_synthetic": True,
            },
            post_delete_list={
                "items": [],
                "count": 0,
                "_synthetic": True,
            },
            worker_final={
                "alive": False,
                "error": None,
                "result_summary": "offline_sim",
                "harvested_at": "cleanup",
                "_synthetic": True,
            },
        )

    return Pr5RunOrchestrator(
        spec=spec,
        ready_replicas=lambda _s: int(spec.target.require_ready_replicas),
        resolve_endpoint=lambda _s: pinned,
        inject=inject,
        await_injected=await_injected,
        fault_active=fault_active,
        cleanup=cleanup,
        transport_for_pin=transport_for_pin_phased,
        clock=clock,
        sleeper=clock.sleep,
        out_dir=out_dir,
    )


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description="PR5 StressChaos helpers (offline sim + live wiring)"
    )
    p.add_argument(
        "--scenario",
        default=str(
            Path(__file__).resolve().parents[2]
            / "architecture"
            / "phase2"
            / "pr5-scenario.yaml"
        ),
    )
    p.add_argument("--emit-stresschaos", action="store_true")
    p.add_argument(
        "--demo-pin",
        action="store_true",
        help=(
            "Emit with documented offline demo pin (cartservice-offline-pin / "
            "UID zeros / 127.0.0.1). Annotates chaosgen.io/demo-pin=true. "
            "Not valid for live apply."
        ),
    )
    p.add_argument("--dry-run", action="store_true")
    p.add_argument(
        "--run-offline-sim",
        action="store_true",
        help=(
            "Run full Option A orchestration with fake clock/transports "
            "(baseline→inject→during→cleanup→recovery_lag→recovery→evaluate). "
            "Writes raw CpuSample artifacts under --out. No cluster mutate."
        ),
    )
    p.add_argument(
        "--run-live",
        action="store_true",
        help=(
            "Live Option A orchestration: Prometheus + Mesh status + "
            "ChaosOrchestrator Arm/Approve inject. Requires explicit "
            "kubeconfig/context/profile/pin. Refuses without --confirm-live-inject."
        ),
    )
    p.add_argument(
        "--print-live-wiring",
        action="store_true",
        help="Print live code-path wiring JSON (no cluster I/O).",
    )
    p.add_argument(
        "--confirm-live-inject",
        action="store_true",
        help=(
            "Required to actually mutate the cluster via Arm/Approve. "
            "Without this flag --run-live only prints wiring and exits."
        ),
    )
    p.add_argument("--kubeconfig", type=Path)
    p.add_argument("--context")
    p.add_argument("--profile-id", default="boutiq01aaaa")
    p.add_argument("--prometheus-url", default="http://10.50.1.220:9090")
    p.add_argument(
        "--expected-fingerprint",
        default="https://10.50.1.210:6443|13947dc5-b07f-469f-a7f7-a000a4215b0b",
    )
    p.add_argument("--pod-name")
    p.add_argument("--pod-uid")
    p.add_argument("--pod-ip")
    p.add_argument("--pod-port", type=int, default=7070)
    p.add_argument("--out", type=Path)
    p.add_argument("--run-id", default="pr5-offline-sim")
    args = p.parse_args(argv)

    try:
        spec = load_pr5_scenario(args.scenario) if args.scenario else default_pr5_scenario()
    except ValueError as exc:
        print(f"scenario invalid: {exc}", file=sys.stderr)
        return 2

    if args.dry_run:
        payload = spec.to_dict()
        text = json.dumps(payload, indent=2, sort_keys=True)
        if args.out:
            args.out.write_text(text, encoding="utf-8")
        else:
            print(text)
        return 0

    if args.print_live_wiring or (args.run_live and not args.confirm_live_inject):
        from chaosgen.lab.pr5_live import LiveBinding, live_wiring_manifest

        binding = LiveBinding(
            kubeconfig=str(args.kubeconfig or r"C:\Users\A\.kube\config"),
            context=str(args.context or "default"),
            profile_id=str(args.profile_id),
            prometheus_url=str(args.prometheus_url),
            expected_fingerprint=str(args.expected_fingerprint or "") or None,
        )
        payload = live_wiring_manifest(binding)
        payload["confirm_live_inject"] = bool(args.confirm_live_inject)
        payload["refused_reason"] = (
            None
            if args.confirm_live_inject
            else "missing --confirm-live-inject (no cluster mutate)"
        )
        print(json.dumps(payload, indent=2))
        if args.run_live and not args.confirm_live_inject:
            print(
                "refused: pass --confirm-live-inject only after explicit live approval",
                file=sys.stderr,
            )
            return 3
        return 0

    if args.run_live and args.confirm_live_inject:
        from chaosgen.lab.pr5_live import LiveBinding, build_live_pr5_orchestrator

        if args.out is None:
            print("error: --run-live requires --out <dir>", file=sys.stderr)
            return 2
        if not args.kubeconfig or not args.context:
            print(
                "error: --run-live requires --kubeconfig and --context "
                "(no ambient current-context)",
                file=sys.stderr,
            )
            return 2
        try:
            pinned = _pin_from_args(args)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        if not Path(args.kubeconfig).is_file():
            print(f"error: kubeconfig not found: {args.kubeconfig}", file=sys.stderr)
            return 2
        out_dir = Path(args.out)
        out_dir.mkdir(parents=True, exist_ok=True)
        binding = LiveBinding(
            kubeconfig=str(args.kubeconfig.resolve()),
            context=str(args.context),
            profile_id=str(args.profile_id),
            prometheus_url=str(args.prometheus_url),
            expected_fingerprint=str(args.expected_fingerprint or "") or None,
        )
        orch = build_live_pr5_orchestrator(
            spec,
            binding=binding,
            pin=pinned,
            out_dir=out_dir,
            run_id=str(args.run_id),
        )
        ev = orch.run(run_id=str(args.run_id))
        summary = {
            "run_id": ev.run_id,
            "verdict": ev.verdict.value,
            "reasons": list(ev.reasons),
            "flow_executed": list(ev.flow_executed),
            "binding": {
                "kubeconfig": binding.kubeconfig,
                "context": binding.context,
                "profile_id": binding.profile_id,
                "prometheus_url": binding.prometheus_url,
            },
            "artifact_dir": str(out_dir.resolve()),
            "inject_path": (ev.inject_result or {}).get("path"),
        }
        print(json.dumps(summary, indent=2))
        return 0 if ev.verdict == RunVerdict.PASS else 1

    if args.run_offline_sim:
        if args.out is None:
            print("error: --run-offline-sim requires --out <dir>", file=sys.stderr)
            return 2
        out_dir = Path(args.out)
        out_dir.mkdir(parents=True, exist_ok=True)
        orch = build_offline_sim_orchestrator(
            spec, out_dir=out_dir, run_id=str(args.run_id)
        )
        ev = orch.run(run_id=str(args.run_id))
        summary = {
            "run_id": ev.run_id,
            "verdict": ev.verdict.value,
            "reasons": list(ev.reasons),
            "flow_executed": list(ev.flow_executed),
            "fault_duration": spec.fault.duration,
            "fault_duration_s": spec.fault.duration_s,
            "artifact_dir": str(out_dir.resolve()),
            "baseline_samples": 0 if ev.baseline is None else len(ev.baseline.samples),
            "during_samples": 0 if ev.during is None else len(ev.during.samples),
            "recovery_samples": 0 if ev.recovery is None else len(ev.recovery.samples),
            "sim_note": (
                "9 fresh/9 polls is simulated (unique counter_scrape_ts per poll); "
                "not lab 30s scrape cadence evidence"
            ),
        }
        print(json.dumps(summary, indent=2))
        return 0 if ev.verdict == RunVerdict.PASS else 1

    if args.emit_stresschaos:
        try:
            if args.demo_pin:
                if args.pod_name or args.pod_uid or args.pod_ip:
                    print(
                        "error: --demo-pin cannot be combined with --pod-*",
                        file=sys.stderr,
                    )
                    return 2
                pinned = _DEMO_PIN
                demo = True
            else:
                pinned = _pin_from_args(args)
                demo = False
            doc = stresschaos_manifest(spec, pinned=pinned, demo_pin=demo)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        text = yaml.safe_dump(doc, sort_keys=False)
        if args.out:
            args.out.write_text(text, encoding="utf-8")
        else:
            print(text, end="")
        return 0

    p.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
