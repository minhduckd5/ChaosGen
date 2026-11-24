"""PR4 run orchestration: baseline → inject → during → cleanup → recovery.

Ensures:
- measure_baseline before inject
- probe pinned to injected pod (UID/IP stable across phases)
- during starts only after injected confirmed + enough fault TTL remaining
- during aborted if fault expires / goes inactive mid-window
- recovery only after cleanup verified
- any post-inject failure still runs cleanup in ``finally``
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Optional

from chaosgen.lab.pr4_latency_probe import (
    EvaluationResult,
    ProbeTransport,
    WindowResult,
    collect_window,
    evaluate_windows,
    reject_http_protocol,
)
from chaosgen.lab.pr4_scenario import (
    PinnedEndpoint,
    Pr4ScenarioSpec,
    default_pr4_scenario,
)


class RunVerdict(str, Enum):
    PASS = "pass"
    FAIL = "fail"
    INCONCLUSIVE = "inconclusive"
    ABORT = "abort"


@dataclass
class MeshFaultView:
    """Operator/Mesh-reported state for the NetworkChaos object.

    ``injected`` means Mesh condition AllInjected=True (not merely Selected).
    ``selected`` means Selected=True. During must not start on Selected-only.
    ``fault_remaining_s`` must come from a single trusted clock domain
    (prefer client monotonic since inject start) — never certify TTL by
    subtracting unverified apiserver↔client wall clocks.
    """

    injected: bool
    selected_pods: list[PinnedEndpoint] = field(default_factory=list)
    fault_active: bool = False
    fault_remaining_s: Optional[float] = None
    detail: str = ""
    # --- START MODIFICATION ---
    selected: bool = False
    raw_status: Optional[dict[str, Any]] = None
    client_monotonic_s: Optional[float] = None
    # --- END MODIFICATION ---


def condition_status(status: Optional[dict[str, Any]], cond_type: str) -> Optional[str]:
    if not status:
        return None
    for cond in status.get("conditions") or []:
        if str(cond.get("type") or "") == cond_type:
            return str(cond.get("status") or "")
    return None


def parse_networkchaos_status(
    status: Optional[dict[str, Any]],
    *,
    pinned: Optional[PinnedEndpoint] = None,
    fault_remaining_s: Optional[float] = None,
    client_monotonic_s: Optional[float] = None,
    detail: str = "",
) -> MeshFaultView:
    """Map Chaos Mesh NetworkChaos.status → MeshFaultView.

    Selected alone does **not** set ``injected``. AllInjected=True is required.
    """
    selected = condition_status(status, "Selected") == "True"
    all_injected = condition_status(status, "AllInjected") == "True"
    all_recovered = condition_status(status, "AllRecovered") == "True"
    pods: list[PinnedEndpoint] = []
    if pinned is not None and selected:
        pods = [pinned]
    return MeshFaultView(
        injected=all_injected,
        selected=selected,
        selected_pods=pods,
        fault_active=bool(all_injected and not all_recovered),
        fault_remaining_s=fault_remaining_s,
        detail=detail,
        raw_status=dict(status) if status else None,
        client_monotonic_s=client_monotonic_s,
    )


def remaining_s_from_client_monotonic(
    *,
    inject_started_mono: float,
    now_mono: float,
    duration_s: float,
) -> float:
    """Fault TTL remaining on one client monotonic clock (not apiserver wall time)."""
    return float(duration_s) - (float(now_mono) - float(inject_started_mono))


@dataclass
class CleanupView:
    verified: bool
    cr_gone: bool = False
    detail: str = ""
    # --- START MODIFICATION ---
    # Optional evidence pack (PR5). Absent fields mean not collected — not "clean".
    cr_uid: Optional[str] = None
    cr_name: Optional[str] = None
    cr_namespace: Optional[str] = None
    ownership: Optional[dict[str, Any]] = None
    post_delete_get: Optional[dict[str, Any]] = None
    post_delete_list: Optional[dict[str, Any]] = None
    worker_final: Optional[dict[str, Any]] = None
    # --- END MODIFICATION ---


# Callables mocked in offline tests; live adapters wire kubectl/Mesh later.
ReadyReplicasFn = Callable[[Pr4ScenarioSpec], int]
ResolveEndpointFn = Callable[[Pr4ScenarioSpec], PinnedEndpoint]
InjectFn = Callable[[Pr4ScenarioSpec, PinnedEndpoint], dict[str, Any]]
AwaitInjectedFn = Callable[[Pr4ScenarioSpec, PinnedEndpoint], MeshFaultView]
FaultActiveFn = Callable[[Pr4ScenarioSpec, PinnedEndpoint], MeshFaultView]
CleanupFn = Callable[[Pr4ScenarioSpec, PinnedEndpoint], CleanupView]
TransportForPinFn = Callable[[Pr4ScenarioSpec, PinnedEndpoint], ProbeTransport]


@dataclass
class Pr4RunEvidence:
    run_id: str
    scenario_id: str
    flow_executed: list[str] = field(default_factory=list)
    pinned: Optional[PinnedEndpoint] = None
    baseline: Optional[WindowResult] = None
    during: Optional[WindowResult] = None
    recovery: Optional[WindowResult] = None
    evaluation: Optional[EvaluationResult] = None
    inject_result: Optional[dict[str, Any]] = None
    mesh_at_during_start: Optional[MeshFaultView] = None
    cleanup: Optional[CleanupView] = None
    cleanup_attempted: bool = False
    verdict: RunVerdict = RunVerdict.ABORT
    reasons: list[str] = field(default_factory=list)
    phase_errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "scenario_id": self.scenario_id,
            "verdict": self.verdict.value,
            "reasons": list(self.reasons),
            "phase_errors": list(self.phase_errors),
            "flow_executed": list(self.flow_executed),
            "pinned": None
            if self.pinned is None
            else {
                "pod_name": self.pinned.pod_name,
                "pod_uid": self.pinned.pod_uid,
                "pod_ip": self.pinned.pod_ip,
                "port": self.pinned.port,
            },
            "baseline_mean_rtt_ms": None
            if self.baseline is None
            else self.baseline.mean_rtt_ms,
            "during_mean_rtt_ms": None if self.during is None else self.during.mean_rtt_ms,
            "recovery_mean_rtt_ms": None
            if self.recovery is None
            else self.recovery.mean_rtt_ms,
            "impact_delta_ms": None
            if self.evaluation is None
            else self.evaluation.impact_delta_ms,
            "recovery_delta_ms": None
            if self.evaluation is None
            else self.evaluation.recovery_delta_ms,
            "cleanup_attempted": self.cleanup_attempted,
            "cleanup_verified": bool(self.cleanup and self.cleanup.verified),
            "inject_result": self.inject_result,
            "mesh_at_during_start": None
            if self.mesh_at_during_start is None
            else {
                "injected": self.mesh_at_during_start.injected,
                "selected": self.mesh_at_during_start.selected,
                "fault_active": self.mesh_at_during_start.fault_active,
                "fault_remaining_s": self.mesh_at_during_start.fault_remaining_s,
                "client_monotonic_s": self.mesh_at_during_start.client_monotonic_s,
                "detail": self.mesh_at_during_start.detail,
                "raw_status": self.mesh_at_during_start.raw_status,
            },
        }


def endpoints_match(a: PinnedEndpoint, b: PinnedEndpoint) -> bool:
    return a.pod_uid == b.pod_uid and a.pod_ip == b.pod_ip and a.port == b.port


@dataclass
class Pr4RunOrchestrator:
    """Coordinates PR4 phases with cleanup-in-finally after inject."""

    spec: Pr4ScenarioSpec = field(default_factory=default_pr4_scenario)
    ready_replicas: Optional[ReadyReplicasFn] = None
    resolve_endpoint: Optional[ResolveEndpointFn] = None
    inject: Optional[InjectFn] = None
    await_injected: Optional[AwaitInjectedFn] = None
    fault_active: Optional[FaultActiveFn] = None
    cleanup: Optional[CleanupFn] = None
    transport_for_pin: Optional[TransportForPinFn] = None
    clock: Callable[[], float] = time.monotonic
    sleeper: Callable[[float], None] = time.sleep
    max_iterations_per_window: Optional[int] = None

    def run(self, *, run_id: str = "pr4-offline") -> Pr4RunEvidence:
        reject_http_protocol(self.spec)
        ev = Pr4RunEvidence(run_id=run_id, scenario_id=self.spec.scenario_id)
        injected = False

        try:
            # --- prepare readiness gate (replicas) ---
            if self.ready_replicas is None:
                raise RuntimeError("ready_replicas probe not configured")
            replicas = self.ready_replicas(self.spec)
            if replicas != self.spec.target.require_ready_replicas:
                ev.verdict = RunVerdict.INCONCLUSIVE
                ev.reasons.append(
                    f"ready_replicas={replicas}!={self.spec.target.require_ready_replicas}"
                )
                return ev
            ev.flow_executed.append("prepare_mesh")

            if self.resolve_endpoint is None or self.transport_for_pin is None:
                raise RuntimeError("endpoint/transport not configured")
            # Pin BEFORE baseline — Mesh-selected is unknown until inject; we choose
            # the pod now and force the NetworkChaos selector onto this pod.
            pinned = self.resolve_endpoint(self.spec)
            if not pinned.pod_uid or not pinned.pod_ip or not pinned.pod_name:
                ev.verdict = RunVerdict.INCONCLUSIVE
                ev.reasons.append("pin_incomplete_uid_ip_or_name")
                return ev
            ev.pinned = pinned
            ev.flow_executed.append("resolve_and_pin_pod")
            transport = self.transport_for_pin(self.spec, pinned)

            # --- measure_baseline (same pin / same run) ---
            ev.baseline = collect_window(
                name="baseline",
                transport=transport,
                probe=self.spec.probe,
                clock=self.clock,
                sleeper=self.sleeper,
                max_iterations=self.max_iterations_per_window,
            )
            ev.flow_executed.append("measure_baseline")
            if ev.baseline.abort_reason:
                ev.verdict = RunVerdict.FAIL
                ev.reasons.append(f"baseline:{ev.baseline.abort_reason}")
                return ev

            # HITL gates are external; mark flow positions for evidence.
            ev.flow_executed.extend(["hitl_arm", "hitl_approve"])

            # --- inject (manifest must target pre-baseline pin) ---
            if self.inject is None or self.await_injected is None:
                raise RuntimeError("inject/await_injected not configured")
            ev.inject_result = dict(self.inject(self.spec, pinned) or {})
            injected = True
            ev.flow_executed.append("inject")

            mesh = self.await_injected(self.spec, pinned)
            ev.mesh_at_during_start = mesh
            ev.flow_executed.append("await_injected_verify_pin")
            # --- START MODIFICATION ---
            # Gate: Selected≠injected. Refuse during until AllInjected confirmed.
            if mesh.selected and not mesh.injected:
                ev.verdict = RunVerdict.INCONCLUSIVE
                ev.reasons.append(
                    "selected_but_not_all_injected_at_during_start"
                )
                return ev
            if not mesh.injected or not mesh.selected_pods:
                ev.verdict = RunVerdict.INCONCLUSIVE
                ev.reasons.append("inject_not_confirmed_or_no_selected_pods")
                return ev
            # --- END MODIFICATION ---

            selected = mesh.selected_pods[0]
            if not endpoints_match(pinned, selected):
                ev.verdict = RunVerdict.INCONCLUSIVE
                ev.reasons.append(
                    "mesh_selected_pod_mismatch_pre_baseline_pin:"
                    f"{pinned.pod_uid}/{pinned.pod_ip}->"
                    f"{selected.pod_uid}/{selected.pod_ip}"
                )
                return ev

            remaining = mesh.fault_remaining_s
            need = self.spec.probe.min_fault_remaining_at_during_start_s
            if remaining is None or remaining < need:
                ev.verdict = RunVerdict.INCONCLUSIVE
                ev.reasons.append(
                    f"fault_remaining_s={remaining}<{need} at during start"
                )
                return ev
            if not mesh.fault_active:
                ev.verdict = RunVerdict.INCONCLUSIVE
                ev.reasons.append("fault_not_active_at_during_start")
                return ev

            # Mid-window fault liveness check (sampled via callback).
            fault_expired = {"hit": False}

            def guarded_transport(*, timeout_s: float):
                if self.fault_active is not None:
                    view = self.fault_active(self.spec, pinned)
                    if not view.fault_active:
                        fault_expired["hit"] = True
                        raise RuntimeError("fault_inactive_during_measure_window")
                    if view.selected_pods and not endpoints_match(
                        pinned, view.selected_pods[0]
                    ):
                        raise RuntimeError("pinned_endpoint_changed_during_window")
                return transport(timeout_s=timeout_s)

            try:
                ev.during = collect_window(
                    name="during",
                    transport=guarded_transport,
                    probe=self.spec.probe,
                    clock=self.clock,
                    sleeper=self.sleeper,
                    max_iterations=self.max_iterations_per_window,
                )
            except RuntimeError as exc:
                ev.phase_errors.append(str(exc))
                if "fault_inactive" in str(exc):
                    ev.verdict = RunVerdict.INCONCLUSIVE
                    ev.reasons.append("fault_expired_during_measure_window")
                elif "pinned_endpoint_changed" in str(exc):
                    ev.verdict = RunVerdict.INCONCLUSIVE
                    ev.reasons.append("pinned_endpoint_changed_during_window")
                else:
                    ev.verdict = RunVerdict.ABORT
                    ev.reasons.append(str(exc))
                return ev
            ev.flow_executed.append("measure_during")
            if fault_expired["hit"]:
                ev.verdict = RunVerdict.INCONCLUSIVE
                ev.reasons.append("fault_expired_during_measure_window")
                return ev
            if ev.during.abort_reason:
                ev.verdict = RunVerdict.FAIL
                ev.reasons.append(f"during:{ev.during.abort_reason}")
                return ev

        except Exception as exc:
            ev.phase_errors.append(f"{type(exc).__name__}: {exc}")
            ev.verdict = RunVerdict.ABORT
            ev.reasons.append(str(exc))
        finally:
            if injected:
                ev.cleanup_attempted = True
                if self.cleanup is None:
                    ev.cleanup = CleanupView(
                        verified=False, detail="cleanup callback not configured"
                    )
                    ev.reasons.append("cleanup_unverified")
                else:
                    try:
                        assert ev.pinned is not None
                        ev.cleanup = self.cleanup(self.spec, ev.pinned)
                    except Exception as cleanup_exc:
                        ev.cleanup = CleanupView(
                            verified=False, detail=str(cleanup_exc)
                        )
                        ev.phase_errors.append(f"cleanup:{cleanup_exc}")
                        ev.reasons.append("cleanup_unverified")
                ev.flow_executed.append("cleanup")
                if ev.cleanup and ev.cleanup.verified:
                    ev.flow_executed.append("await_cleanup_verified")

        # Recovery only after verified cleanup; same pin.
        if not (ev.cleanup and ev.cleanup.verified):
            if ev.verdict == RunVerdict.PASS:
                ev.verdict = RunVerdict.ABORT
            if "cleanup_unverified" not in ev.reasons:
                ev.reasons.append("cleanup_unverified_skip_recovery")
            # Keep partial evidence (baseline/during) for the operator.
            return ev

        if ev.pinned is None or self.transport_for_pin is None:
            ev.reasons.append("missing_pin_for_recovery")
            ev.verdict = RunVerdict.ABORT
            return ev

        # Confirm pin unchanged before recovery.
        if self.resolve_endpoint is not None:
            now = self.resolve_endpoint(self.spec)
            if not endpoints_match(ev.pinned, now):
                ev.verdict = RunVerdict.INCONCLUSIVE
                ev.reasons.append("pinned_endpoint_changed_before_recovery")
                return ev

        try:
            transport = self.transport_for_pin(self.spec, ev.pinned)
            ev.recovery = collect_window(
                name="recovery",
                transport=transport,
                probe=self.spec.probe,
                clock=self.clock,
                sleeper=self.sleeper,
                max_iterations=self.max_iterations_per_window,
            )
            ev.flow_executed.append("measure_recovery")
        except Exception as exc:
            ev.phase_errors.append(f"recovery:{exc}")
            ev.verdict = RunVerdict.ABORT
            ev.reasons.append(str(exc))
            return ev

        if ev.baseline is None or ev.during is None or ev.recovery is None:
            ev.verdict = RunVerdict.ABORT
            ev.reasons.append("missing_windows")
            return ev

        ev.evaluation = evaluate_windows(
            baseline=ev.baseline,
            during=ev.during,
            recovery=ev.recovery,
            probe=self.spec.probe,
        )
        ev.flow_executed.append("evaluate")
        if ev.evaluation.passed:
            ev.verdict = RunVerdict.PASS
            ev.reasons = []
        else:
            ev.verdict = RunVerdict.FAIL
            ev.reasons.extend(list(ev.evaluation.reasons))
        return ev
