"""PR5 CPU run orchestration (Option A) — mirrors PR4 gates.

baseline → inject → await AllInjected+pin+budget → during → cleanup(finally)
→ recovery_lag (fixed) → recovery → evaluate.

Writes raw CpuSample evidence per window. No silent fault extension.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Optional

from chaosgen.lab.pr4_orchestrator import (
    CleanupView,
    MeshFaultView,
    RunVerdict,
    condition_status,
    endpoints_match,
    remaining_s_from_client_monotonic,
)
from chaosgen.lab.pr4_scenario import PinnedEndpoint
from chaosgen.lab.pr5_cpu_probe import (
    CpuEvaluationResult,
    CpuSample,
    CpuThresholds,
    CpuTransport,
    CpuWindowResult,
    collect_cpu_window,
    counter_freshness_transport,
    evaluate_cpu_windows,
)
from chaosgen.lab.pr5_scenario import Pr5ScenarioSpec, default_pr5_scenario


def split_stress_container_record_id(
    record_id: str,
) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Parse StressChaos ``containerRecords[].id``.

    Live Mesh uses ``namespace/pod/container`` (e.g. ``default/pod/server``).
    Older fixtures may use ``namespace/pod`` only. Never invent container.
    """
    parts = [p for p in str(record_id or "").split("/") if p != ""]
    if len(parts) >= 3:
        return parts[0], parts[1], parts[2]
    if len(parts) == 2:
        return parts[0], parts[1], None
    return None, None, None


def parse_stresschaos_status(
    status: Optional[dict[str, Any]],
    *,
    pinned: Optional[PinnedEndpoint] = None,
    expected_container: Optional[str] = None,
    fault_remaining_s: Optional[float] = None,
    client_monotonic_s: Optional[float] = None,
    detail: str = "",
) -> MeshFaultView:
    """Map Chaos Mesh StressChaos.status → MeshFaultView.

    Conditions (Selected / AllInjected / AllRecovered) gate inject state.
    Selected pods come from ``experiment.containerRecords`` only — **not**
    ``status.instances`` (NetworkChaos fixture shape). Record ids are
    ``ns/pod[/container]``; when ``expected_container`` is set, a 3-part id
    must match that container.
    """
    selected_cond = condition_status(status, "Selected") == "True"
    all_injected = condition_status(status, "AllInjected") == "True"
    all_recovered = condition_status(status, "AllRecovered") == "True"

    selected_pods: list[PinnedEndpoint] = []
    detail_bits = [detail] if detail else []
    experiment = (status or {}).get("experiment") if status else None
    records = []
    if isinstance(experiment, dict):
        raw_records = experiment.get("containerRecords") or []
        if isinstance(raw_records, list):
            records = raw_records

    for rec in records:
        if not isinstance(rec, dict):
            continue
        _ns, pod_name, container = split_stress_container_record_id(
            str(rec.get("id") or "")
        )
        if not pod_name:
            continue
        if pinned is not None and pod_name != pinned.pod_name:
            continue
        if (
            expected_container
            and container is not None
            and container != expected_container
        ):
            detail_bits.append(
                f"container_mismatch:{container}!={expected_container}"
            )
            continue
        if pinned is not None:
            selected_pods.append(pinned)
            break

    # Pin-verified selection requires a matching container record, not instances.
    selected = bool(selected_cond and selected_pods)
    if selected_cond and not selected_pods:
        detail_bits.append("selected_without_matching_container_record")

    return MeshFaultView(
        injected=all_injected,
        selected=selected,
        selected_pods=selected_pods,
        fault_active=bool(all_injected and not all_recovered),
        fault_remaining_s=fault_remaining_s,
        detail=";".join(d for d in detail_bits if d),
        raw_status=dict(status) if status else None,
        client_monotonic_s=client_monotonic_s,
    )


ReadyReplicasFn = Callable[[Pr5ScenarioSpec], int]
ResolveEndpointFn = Callable[[Pr5ScenarioSpec], PinnedEndpoint]
InjectFn = Callable[[Pr5ScenarioSpec, PinnedEndpoint], dict[str, Any]]
AwaitInjectedFn = Callable[[Pr5ScenarioSpec, PinnedEndpoint], MeshFaultView]
FaultActiveFn = Callable[[Pr5ScenarioSpec, PinnedEndpoint], MeshFaultView]
CleanupFn = Callable[[Pr5ScenarioSpec, PinnedEndpoint], CleanupView]
TransportForPinFn = Callable[[Pr5ScenarioSpec, PinnedEndpoint], CpuTransport]


def cpu_sample_to_dict(s: CpuSample) -> dict[str, Any]:
    return {
        "ok": s.ok,
        "cpu_cores": s.cpu_cores,
        "counter_scrape_ts": s.counter_scrape_ts,
        "rate_eval_ts": s.rate_eval_ts,
        "series_id": s.series_id,
        "error_kind": s.error_kind,
        "detail": s.detail,
        "client_monotonic_s": s.client_monotonic_s,
    }


def cpu_window_to_dict(w: CpuWindowResult) -> dict[str, Any]:
    return {
        "name": w.name,
        "abort_reason": w.abort_reason,
        "mean_cpu_cores": w.mean_cpu_cores,
        "fresh_count": w.fresh_count,
        "stale_count": w.stale_count,
        "fail_count": w.fail_count,
        "timeout_count": w.timeout_count,
        "n_polls": len(w.samples),
        "samples": [cpu_sample_to_dict(s) for s in w.samples],
    }


def mesh_view_to_dict(view: Optional[MeshFaultView]) -> Optional[dict[str, Any]]:
    if view is None:
        return None
    return {
        "injected": view.injected,
        "selected": view.selected,
        "fault_active": view.fault_active,
        "fault_remaining_s": view.fault_remaining_s,
        "client_monotonic_s": view.client_monotonic_s,
        "detail": view.detail,
        "raw_status": view.raw_status,
        "selected_pods": [
            {
                "pod_name": p.pod_name,
                "pod_uid": p.pod_uid,
                "pod_ip": p.pod_ip,
                "port": p.port,
            }
            for p in (view.selected_pods or [])
        ],
    }


def cleanup_view_to_dict(c: Optional[CleanupView]) -> Optional[dict[str, Any]]:
    if c is None:
        return None
    return {
        "verified": c.verified,
        "cr_gone": c.cr_gone,
        "detail": c.detail,
        "cr_uid": c.cr_uid,
        "cr_name": c.cr_name,
        "cr_namespace": c.cr_namespace,
        "ownership": c.ownership,
        "post_delete_get": c.post_delete_get,
        "post_delete_list": c.post_delete_list,
        "worker_final": c.worker_final,
    }


def required_evidence_gaps(ev: "Pr5RunEvidence") -> list[str]:
    """Gaps that block PASS. Distinguishes missing collection (not serialize-only)."""
    gaps: list[str] = []
    for attr in (
        "mesh_at_during_start",
        "mesh_at_during_mid",
        "mesh_at_during_end",
    ):
        view = getattr(ev, attr, None)
        if view is None:
            gaps.append(f"{attr}_missing")
        elif not view.raw_status:
            gaps.append(f"{attr}.raw_status_missing")
    c = ev.cleanup
    if c is None:
        gaps.append("cleanup_missing")
        return gaps
    if not c.cr_uid:
        gaps.append("cleanup.cr_uid_missing")
    if not c.cr_name:
        gaps.append("cleanup.cr_name_missing")
    if c.ownership is None:
        gaps.append("cleanup.ownership_missing")
    if c.post_delete_get is None:
        gaps.append("cleanup.post_delete_get_missing")
    if c.worker_final is None:
        gaps.append("cleanup.worker_final_missing")
    else:
        if c.worker_final.get("alive"):
            gaps.append("worker_final_alive")
        if c.worker_final.get("error"):
            gaps.append("worker_final_error")
    return gaps


def thresholds_from_spec(spec: Pr5ScenarioSpec) -> CpuThresholds:
    p = spec.probe
    return CpuThresholds(
        impact_min_delta_cores=float(p.impact_min_delta_cores),
        recovery_max_delta_cores=float(p.recovery_max_delta_cores),
        min_samples_per_window=int(p.min_samples_per_window),
        min_fresh_samples=int(p.min_fresh_samples),
        max_error_poll_ratio=float(p.max_error_poll_ratio),
        rtt_impact_min_delta_ms=None,
    )


@dataclass
class Pr5RunEvidence:
    run_id: str
    scenario_id: str
    flow_executed: list[str] = field(default_factory=list)
    pinned: Optional[PinnedEndpoint] = None
    baseline: Optional[CpuWindowResult] = None
    during: Optional[CpuWindowResult] = None
    recovery: Optional[CpuWindowResult] = None
    evaluation: Optional[CpuEvaluationResult] = None
    inject_result: Optional[dict[str, Any]] = None
    inject_started_mono: Optional[float] = None
    mesh_at_during_start: Optional[MeshFaultView] = None
    mesh_at_during_mid: Optional[MeshFaultView] = None
    mesh_at_during_end: Optional[MeshFaultView] = None
    cleanup: Optional[CleanupView] = None
    cleanup_attempted: bool = False
    cleanup_verified_mono: Optional[float] = None
    recovery_lag_s: float = 150.0
    recovery_started_mono: Optional[float] = None
    thresholds: Optional[dict[str, Any]] = None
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
            "thresholds": self.thresholds,
            "inject_started_mono": self.inject_started_mono,
            "cleanup_verified_mono": self.cleanup_verified_mono,
            "recovery_lag_s": self.recovery_lag_s,
            "recovery_started_mono": self.recovery_started_mono,
            "baseline": None if self.baseline is None else cpu_window_to_dict(self.baseline),
            "during": None if self.during is None else cpu_window_to_dict(self.during),
            "recovery": None if self.recovery is None else cpu_window_to_dict(self.recovery),
            "evaluation": None
            if self.evaluation is None
            else {
                "verdict": self.evaluation.verdict,
                "reasons": list(self.evaluation.reasons),
                "impact_delta_cores": self.evaluation.impact_delta_cores,
                "recovery_delta_cores": self.evaluation.recovery_delta_cores,
                "baseline_mean_cores": self.evaluation.baseline_mean_cores,
                "during_mean_cores": self.evaluation.during_mean_cores,
                "recovery_mean_cores": self.evaluation.recovery_mean_cores,
            },
            "cleanup_attempted": self.cleanup_attempted,
            "cleanup_verified": bool(self.cleanup and self.cleanup.verified),
            "cleanup": cleanup_view_to_dict(self.cleanup),
            "inject_result": self.inject_result,
            "mesh_at_during_start": mesh_view_to_dict(self.mesh_at_during_start),
            "mesh_at_during_mid": mesh_view_to_dict(self.mesh_at_during_mid),
            "mesh_at_during_end": mesh_view_to_dict(self.mesh_at_during_end),
            "evidence_gaps": required_evidence_gaps(self),
        }

    def write_artifacts(self, out_dir: Path | str) -> None:
        root = Path(out_dir)
        root.mkdir(parents=True, exist_ok=True)
        payload = self.to_dict()
        (root / "verdict.json").write_text(
            json.dumps(payload, indent=2), encoding="utf-8"
        )
        for name, window in (
            ("measure-baseline.json", self.baseline),
            ("measure-during.json", self.during),
            ("measure-recovery.json", self.recovery),
        ):
            if window is not None:
                (root / name).write_text(
                    json.dumps(cpu_window_to_dict(window), indent=2),
                    encoding="utf-8",
                )
        # --- START MODIFICATION ---
        # Sidecar Mesh/cleanup evidence (same content as verdict; easy audit).
        for fname, key in (
            ("mesh-during-start.json", "mesh_at_during_start"),
            ("mesh-during-mid.json", "mesh_at_during_mid"),
            ("mesh-during-end.json", "mesh_at_during_end"),
        ):
            blob = payload.get(key)
            if blob is not None:
                (root / fname).write_text(
                    json.dumps(blob, indent=2), encoding="utf-8"
                )
        if payload.get("cleanup") is not None:
            (root / "cleanup-evidence.json").write_text(
                json.dumps(payload["cleanup"], indent=2), encoding="utf-8"
            )
        # --- END MODIFICATION ---


@dataclass
class Pr5RunOrchestrator:
    """Option A CPU orchestration with cleanup-in-finally after inject."""

    spec: Pr5ScenarioSpec = field(default_factory=default_pr5_scenario)
    ready_replicas: Optional[ReadyReplicasFn] = None
    resolve_endpoint: Optional[ResolveEndpointFn] = None
    inject: Optional[InjectFn] = None
    await_injected: Optional[AwaitInjectedFn] = None
    fault_active: Optional[FaultActiveFn] = None
    cleanup: Optional[CleanupFn] = None
    transport_for_pin: Optional[TransportForPinFn] = None
    clock: Callable[[], float] = time.monotonic
    sleeper: Callable[[float], None] = time.sleep
    out_dir: Optional[Path] = None

    def run(self, *, run_id: str = "pr5-offline") -> Pr5RunEvidence:
        ev = Pr5RunEvidence(
            run_id=run_id,
            scenario_id=self.spec.scenario_id,
            recovery_lag_s=float(self.spec.probe.recovery_lag_s),
            thresholds=asdict(thresholds_from_spec(self.spec)),
        )
        try:
            return self._run_body(ev)
        finally:
            if self.out_dir is not None:
                ev.write_artifacts(self.out_dir)

    def _run_body(self, ev: Pr5RunEvidence) -> Pr5RunEvidence:
        injected = False
        during_ok = False
        thr = thresholds_from_spec(self.spec)
        probe = self.spec.probe

        try:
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
            pinned = self.resolve_endpoint(self.spec)
            if not pinned.pod_uid or not pinned.pod_ip or not pinned.pod_name:
                ev.verdict = RunVerdict.INCONCLUSIVE
                ev.reasons.append("pin_incomplete_uid_ip_or_name")
                return ev
            ev.pinned = pinned
            ev.flow_executed.append("resolve_and_pin_pod")

            transport = counter_freshness_transport(
                self.transport_for_pin(self.spec, pinned)
            )

            ev.baseline = collect_cpu_window(
                transport,
                name="baseline",
                duration_s=float(probe.window_baseline_s),
                sample_interval_s=float(probe.sample_interval_s),
                request_timeout_s=float(probe.request_timeout_s),
                min_samples=int(probe.min_samples_per_window),
                min_fresh_samples=int(probe.min_fresh_samples),
                max_error_poll_ratio=float(probe.max_error_poll_ratio),
                sleep_fn=self.sleeper,
                monotonic_fn=self.clock,
            )
            ev.flow_executed.append("measure_baseline")
            if ev.baseline.abort_reason:
                ev.verdict = RunVerdict.INCONCLUSIVE
                ev.reasons.append(f"baseline:{ev.baseline.abort_reason}")
                return ev

            ev.flow_executed.extend(["hitl_arm", "hitl_approve"])

            if self.inject is None or self.await_injected is None:
                raise RuntimeError("inject/await_injected not configured")
            ev.inject_started_mono = float(self.clock())
            ev.inject_result = dict(self.inject(self.spec, pinned) or {})
            injected = True
            ev.flow_executed.append("inject")

            mesh = self.await_injected(self.spec, pinned)
            now_mono = float(self.clock())
            if mesh.fault_remaining_s is None and ev.inject_started_mono is not None:
                mesh = MeshFaultView(
                    injected=mesh.injected,
                    selected=mesh.selected,
                    selected_pods=list(mesh.selected_pods),
                    fault_active=mesh.fault_active,
                    fault_remaining_s=remaining_s_from_client_monotonic(
                        inject_started_mono=ev.inject_started_mono,
                        now_mono=now_mono,
                        duration_s=float(self.spec.fault.duration_s),
                    ),
                    detail=mesh.detail,
                    raw_status=mesh.raw_status,
                    client_monotonic_s=now_mono,
                )
            ev.mesh_at_during_start = mesh
            ev.flow_executed.append("await_injected_verify_pin")

            if mesh.selected and not mesh.injected:
                ev.verdict = RunVerdict.INCONCLUSIVE
                ev.reasons.append("selected_but_not_all_injected_at_during_start")
                return ev
            if not mesh.injected or not mesh.selected_pods:
                ev.verdict = RunVerdict.INCONCLUSIVE
                ev.reasons.append("inject_not_confirmed_or_no_selected_pods")
                return ev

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
            need = float(probe.min_fault_remaining_at_during_start_s)
            if remaining is None or remaining < need:
                ev.verdict = RunVerdict.INCONCLUSIVE
                ev.reasons.append(
                    f"fault_remaining_s={remaining}<{need} "
                    "(insufficient budget for during window; not extending fault)"
                )
                return ev
            if not mesh.fault_active:
                ev.verdict = RunVerdict.INCONCLUSIVE
                ev.reasons.append("fault_not_active_at_during_start")
                return ev

            fault_expired = {"hit": False}
            during_start_mono = float(self.clock())
            mid_half_s = float(probe.window_during_s) / 2.0
            mid_holder: dict[str, Optional[MeshFaultView]] = {"view": None}

            def guarded(*, timeout_s: float) -> CpuSample:
                if self.fault_active is not None:
                    view = self.fault_active(self.spec, pinned)
                    now = float(self.clock())
                    # Collect mid-during Mesh once we cross half the window.
                    if (
                        mid_holder["view"] is None
                        and (now - during_start_mono) >= mid_half_s
                    ):
                        mid_holder["view"] = view
                    if not view.fault_active:
                        fault_expired["hit"] = True
                        raise RuntimeError("fault_inactive_during_measure_window")
                    if view.selected_pods and not endpoints_match(
                        pinned, view.selected_pods[0]
                    ):
                        raise RuntimeError("pinned_endpoint_changed_during_window")
                return transport(timeout_s=timeout_s)

            try:
                ev.during = collect_cpu_window(
                    guarded,
                    name="during",
                    duration_s=float(probe.window_during_s),
                    sample_interval_s=float(probe.sample_interval_s),
                    request_timeout_s=float(probe.request_timeout_s),
                    min_samples=int(probe.min_samples_per_window),
                    min_fresh_samples=int(probe.min_fresh_samples),
                    max_error_poll_ratio=float(probe.max_error_poll_ratio),
                    sleep_fn=self.sleeper,
                    monotonic_fn=self.clock,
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

            ev.mesh_at_during_mid = mid_holder["view"]
            if self.fault_active is not None:
                ev.mesh_at_during_end = self.fault_active(self.spec, pinned)
            ev.flow_executed.append("measure_during")
            if fault_expired["hit"]:
                ev.verdict = RunVerdict.INCONCLUSIVE
                ev.reasons.append("fault_expired_during_measure_window")
                return ev
            if ev.during.abort_reason:
                ev.verdict = RunVerdict.FAIL
                ev.reasons.append(f"during:{ev.during.abort_reason}")
                return ev
            during_ok = True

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
                    ev.cleanup_verified_mono = float(self.clock())
                    ev.flow_executed.append("await_cleanup_verified")
                # Persist worker_final onto inject_result (distinct from inject-time snapshot).
                if ev.cleanup is not None and ev.cleanup.worker_final is not None:
                    ir = dict(ev.inject_result or {})
                    if "approve_thread_alive" in ir and "approve_thread_alive_at_inject" not in ir:
                        ir["approve_thread_alive_at_inject"] = ir.get("approve_thread_alive")
                    ir["worker_final"] = dict(ev.cleanup.worker_final)
                    ev.inject_result = ir

        if not injected:
            return ev

        if not (ev.cleanup and ev.cleanup.verified):
            if "cleanup_unverified" not in ev.reasons:
                ev.reasons.append("cleanup_unverified_skip_recovery")
            # --- START MODIFICATION ---
            # Surface cleanup failure mode (worker alive / worker error / ledger) in reasons.
            if ev.cleanup and ev.cleanup.detail:
                detail = str(ev.cleanup.detail)
                if any(
                    token in detail
                    for token in (
                        "worker_alive",
                        "worker_error",
                        "worker:",
                        "ledger_kept",
                        "late_apply",
                        "intent_unverified",
                    )
                ):
                    reason = f"cleanup:{detail}"
                    if reason not in ev.reasons:
                        ev.reasons.append(reason)
            if ev.verdict == RunVerdict.PASS:
                ev.verdict = RunVerdict.ABORT
            elif during_ok and ev.verdict == RunVerdict.ABORT:
                # During succeeded but cleanup inconclusive — do not leave default ABORT silence.
                ev.verdict = RunVerdict.INCONCLUSIVE
            # --- END MODIFICATION ---
            return ev

        if not during_ok:
            return ev

        if ev.pinned is None or self.transport_for_pin is None:
            ev.reasons.append("missing_pin_for_recovery")
            ev.verdict = RunVerdict.ABORT
            return ev

        lag = float(self.spec.probe.recovery_lag_s)
        start_mono = ev.cleanup_verified_mono
        if start_mono is None:
            start_mono = float(self.clock())
            ev.cleanup_verified_mono = start_mono
        deadline = start_mono + lag
        while float(self.clock()) < deadline:
            remaining_lag = deadline - float(self.clock())
            if remaining_lag <= 0:
                break
            self.sleeper(min(remaining_lag, 1.0))
        ev.recovery_started_mono = float(self.clock())
        ev.flow_executed.append("recovery_lag_wait")

        if self.resolve_endpoint is not None:
            now = self.resolve_endpoint(self.spec)
            if not endpoints_match(ev.pinned, now):
                ev.verdict = RunVerdict.INCONCLUSIVE
                ev.reasons.append("pinned_endpoint_changed_before_recovery")
                return ev

        try:
            transport = counter_freshness_transport(
                self.transport_for_pin(self.spec, ev.pinned)
            )
            ev.recovery = collect_cpu_window(
                transport,
                name="recovery",
                duration_s=float(probe.window_recovery_s),
                sample_interval_s=float(probe.sample_interval_s),
                request_timeout_s=float(probe.request_timeout_s),
                min_samples=int(probe.min_samples_per_window),
                min_fresh_samples=int(probe.min_fresh_samples),
                max_error_poll_ratio=float(probe.max_error_poll_ratio),
                sleep_fn=self.sleeper,
                monotonic_fn=self.clock,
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

        for w in (ev.baseline, ev.during, ev.recovery):
            if w.abort_reason:
                ev.verdict = RunVerdict.INCONCLUSIVE
                ev.reasons.append(f"{w.name}:{w.abort_reason}")
                return ev

        ev.evaluation = evaluate_cpu_windows(
            ev.baseline, ev.during, ev.recovery, thr
        )
        ev.flow_executed.append("evaluate")
        if ev.evaluation.verdict == "pass":
            ev.verdict = RunVerdict.PASS
            ev.reasons = []
        elif ev.evaluation.verdict == "fail":
            ev.verdict = RunVerdict.FAIL
            ev.reasons.extend(list(ev.evaluation.reasons))
        else:
            ev.verdict = RunVerdict.INCONCLUSIVE
            ev.reasons.extend(list(ev.evaluation.reasons))

        # --- START MODIFICATION ---
        # Metrics alone are insufficient: required Mesh/cleanup/worker evidence must
        # be on the evidence object (collected, not merely serializable).
        gaps = required_evidence_gaps(ev)
        if gaps and ev.verdict == RunVerdict.PASS:
            ev.verdict = RunVerdict.INCONCLUSIVE
            ev.reasons = [f"metrics_pass_but_evidence_incomplete:{','.join(gaps)}"]
        elif gaps and ev.verdict == RunVerdict.FAIL:
            for g in gaps:
                reason = f"evidence_gap:{g}"
                if reason not in ev.reasons:
                    ev.reasons.append(reason)
        # --- END MODIFICATION ---
        return ev
