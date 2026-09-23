"""PR5 live adapters — real Prometheus, Mesh status, Arm/Approve inject.

Live path must NOT use offline-sim callbacks or ad-hoc kubectl-apply outside
ChaosOrchestrator Arm/Approve. Cluster ops always bind kubeconfig + context.

Cleanup reuses PR1 ownership: expected run-id is pinned **before apply**;
GET must match that expected id (never trust CR-echoed run-id as source of
truth). Cleanup rights do **not** require AllInjected — created-but-failed
CRs owned by this run are still deleted. Unverified intent → INCONCLUSIVE,
not clean. Worker cancel (HALT request_cancellation) before declaring gone.
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from chaosgen.lab.pr4_orchestrator import CleanupView, MeshFaultView
from chaosgen.lab.pr4_scenario import PinnedEndpoint
from chaosgen.lab.pr5_cpu_probe import CpuTransport
from chaosgen.lab.pr5_orchestrator import Pr5RunOrchestrator, parse_stresschaos_status
from chaosgen.lab.pr5_prom_transport import make_prometheus_cpu_transport
from chaosgen.lab.pr5_scenario import Pr5ScenarioSpec
from chaosgen.modules.k8s_native import NativeK8sBackend

KubectlRunFn = Callable[[list[str]], subprocess.CompletedProcess[str]]
HitlInjectFn = Callable[[Pr5ScenarioSpec, PinnedEndpoint], dict[str, Any]]
PromFactoryFn = Callable[[str, str], CpuTransport]
CancelFn = Callable[[], dict[str, Any]]


@dataclass(frozen=True)
class LiveBinding:
    """Explicit cluster + metrics binding — no ambient current-context."""

    kubeconfig: str
    context: str
    profile_id: str
    prometheus_url: str
    expected_fingerprint: Optional[str] = None


@dataclass
class ManifestIntent:
    """Pre-apply resource identity (PR1-style intent ledger entry).

    ``name`` is the **metadata.name from ManifestWriter**, never scenario.fault.name
    and never a hand-built suffix. Bind before await/cleanup; attach UID after create.
    """

    kind: str
    name: str
    namespace: str
    expected_run_id: str
    tracked_uid: Optional[str] = None
    seen: bool = False
    identity_bound: bool = False
    ledger: list[str] = field(default_factory=list)

    def note(self, msg: str) -> None:
        self.ledger.append(msg)

    def bind_identity(
        self,
        *,
        name: str,
        namespace: str,
        uid: Optional[str] = None,
        source: str = "declared",
    ) -> bool:
        """Bind CR identity once. Refuse silent rename if already bound to another name."""
        name = str(name or "").strip()
        namespace = str(namespace or "").strip()
        if not name or not namespace:
            self.note(f"bind_refused_empty:{source}")
            return False
        if self.identity_bound and self.name and self.name != name:
            self.note(f"identity_name_conflict:{self.name}->{name};source={source}")
            return False
        if self.identity_bound and self.namespace and self.namespace != namespace:
            self.note(
                f"identity_namespace_conflict:{self.namespace}->{namespace};source={source}"
            )
            return False
        self.name = name
        self.namespace = namespace
        self.identity_bound = True
        self.note(f"bound_identity={namespace}/{name};source={source}")
        if uid:
            self.tracked_uid = str(uid)
            self.seen = True
            self.note(f"bound_uid={uid};source={source}")
        return True


def live_wiring_manifest(binding: LiveBinding) -> dict[str, Any]:
    """Documented code path for handoff (no cluster I/O)."""
    return {
        "entrypoint": "python -m chaosgen.lab.pr5_measure --run-live",
        "orchestrator": "chaosgen.lab.pr5_orchestrator.Pr5RunOrchestrator",
        "adapters": "chaosgen.lab.pr5_live.build_live_pr5_orchestrator",
        "prometheus": {
            "module": "chaosgen.lab.pr5_prom_transport.make_prometheus_cpu_transport",
            "url": binding.prometheus_url,
            "freshness": "counter_freshness_transport(timestamp(counter))",
        },
        "mesh_status": {
            "command": "kubectl --kubeconfig <KC> --context <CTX> -n <ns> get stresschaos <name> -o json",
            "parser": "chaosgen.lab.pr5_orchestrator.parse_stresschaos_status",
        },
        "inject": {
            "path": "ChaosOrchestrator.run_ai_experiment → approve_and_run(0) [background thread]",
            "api_equivalent": "POST /pending/{index}/approve",
            "run_id": "pinned on ChaosOrchestrator._lab_pinned_run_id before apply",
            "concurrency": (
                "approve_and_run runs in a worker thread so during can start "
                "while fault execution is still active"
            ),
            "forbidden": [
                "kubectl apply -f stresschaos.yaml (ad hoc)",
                "offline-sim inject callback",
                "blocking join of approve_and_run before during",
                "trusting run-id read back from CR as expected identity",
            ],
        },
        "cleanup": {
            "pre_delete": [
                "request_cancellation / cancel_fn (HALT) before declare gone",
                "GET StressChaos",
                "PR1 ownership_matches(owned-by=aio, expected_run_id from pre-apply)",
                "metadata.uid == tracked uid OR adopt uid when ownership+intent match",
            ],
            "all_injected_required": False,
            "command": "kubectl --kubeconfig <KC> --context <CTX> -n <ns> delete stresschaos <name>",
            "verify": "get NotFound + worker finished or cancelled; re-GET rejects late apply",
            "refuse_clean_on": [
                "foreign/missing ownership vs expected_run_id",
                "uid mismatch vs tracked",
                "intent never verified (no owned CR seen)",
                "worker still alive after cancel+join",
                "CR reappears after delete (late apply)",
            ],
        },
        "binding": {
            "kubeconfig": binding.kubeconfig,
            "context": binding.context,
            "profile_id": binding.profile_id,
            "expected_fingerprint": binding.expected_fingerprint,
        },
        "option_a": {
            "fault_duration_s": 120,
            "windows_s": 90,
            "recovery_lag_s": 150,
            "impact_min_delta_cores": 0.05,
            "recovery_max_delta_cores": 0.02,
        },
    }


def bound_kubectl_argv(binding: LiveBinding, *args: str) -> list[str]:
    if not binding.kubeconfig or not binding.context:
        raise ValueError("live kubectl requires explicit kubeconfig and context")
    return [
        "kubectl",
        "--kubeconfig",
        str(binding.kubeconfig),
        "--context",
        str(binding.context),
        *args,
    ]


def default_kubectl_run(argv: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv, capture_output=True, text=True, timeout=120, check=False
    )


def _json_from_kubectl(proc: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    if proc.returncode != 0:
        raise RuntimeError(
            f"kubectl failed rc={proc.returncode}: {(proc.stderr or proc.stdout or '')[:500]}"
        )
    raw = proc.stdout or "{}"
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise RuntimeError("kubectl JSON was not an object")
    return data


def ownership_matches_pr1(obj: dict[str, Any] | None, *, run_id: str | None) -> bool:
    """Reuse NativeK8sBackend PR1 ownership helper (aio + run-id)."""
    backend = NativeK8sBackend.__new__(NativeK8sBackend)
    return bool(backend.ownership_matches(obj, run_id=run_id))


def evaluate_cleanup_preconditions(
    doc: dict[str, Any] | None,
    *,
    expected_run_id: str,
    tracked_uid: Optional[str],
    intent_name: str,
    intent_namespace: str,
) -> tuple[bool, str, Optional[str]]:
    """Return (ok_to_delete, reason, adopted_uid).

    ``expected_run_id`` is the pre-apply run identity — never taken from the CR.
    AllInjected is irrelevant here.
    """
    if not expected_run_id:
        return False, "missing_expected_run_id_refuse_delete", None
    if doc is None:
        return False, "cr_missing_pre_delete", None
    meta = doc.get("metadata") or {}
    if str(meta.get("name") or "") != str(intent_name):
        return False, "intent_name_mismatch_refuse_delete", None
    if str(meta.get("namespace") or "") != str(intent_namespace):
        return False, "intent_namespace_mismatch_refuse_delete", None
    if not ownership_matches_pr1(doc, run_id=str(expected_run_id)):
        return False, "ownership_mismatch_refuse_delete", None
    actual_uid = meta.get("uid")
    if not actual_uid:
        return False, "cr_missing_metadata_uid_refuse_delete", None
    if tracked_uid:
        if str(actual_uid) != str(tracked_uid):
            return False, "uid_mismatch_refuse_delete", None
        return True, "owned_uid_match", str(actual_uid)
    # No prior UID track — ownership+intent match allows adopt-then-delete.
    return True, "owned_by_intent_uid_adopted", str(actual_uid)


def default_hitl_inject(
    spec: Pr5ScenarioSpec,
    pinned: PinnedEndpoint,
    *,
    binding: LiveBinding,
    expected_run_id: str,
) -> dict[str, Any]:
    """Sole live inject path: pin run-id, queue, Arm/Approve in background worker."""
    from chaosgen.config.connect_routing import sync_inject_from_connect
    from chaosgen.config.infra_id import resolve_infra_id_from_settings
    from chaosgen.config.paths import SETTINGS_FILE
    from chaosgen.config.settings import load_settings
    from chaosgen.orchestrator import ChaosOrchestrator
    from chaosgen.schemas.faults import (
        ChaosExperiment,
        FaultType,
        ResourceFaultSpec,
        TargetSpec,
        TargetType,
    )
    from chaosgen.schemas.scenarios import AdvisorReport

    settings = load_settings()
    settings.connect.kubernetes.kubeconfig = binding.kubeconfig
    settings.connect.kubernetes.context = binding.context
    settings.connect.active_kubernetes_profile_id = binding.profile_id
    settings.inject.kubeconfig = binding.kubeconfig
    settings.inject.chaos_backend = "chaosmesh"
    sync_inject_from_connect(settings)

    orch = ChaosOrchestrator(config_path=str(SETTINGS_FILE))
    orch._cg_settings = settings
    # --- START MODIFICATION ---
    # Pin run-id BEFORE apply so CR labels match cleanup expected_run_id.
    orch._lab_pinned_run_id = str(expected_run_id)
    # --- END MODIFICATION ---
    infra = resolve_infra_id_from_settings(settings)

    cpu_load = int(spec.fault.cpu_load if spec.fault.cpu_load is not None else 80)
    exp = ChaosExperiment(
        name=spec.fault.name,
        description=spec.title,
        target=TargetSpec(
            type=TargetType.SERVICE,
            name=spec.target.workload,
            namespace=spec.target.namespace,
            selector={
                **dict(spec.target.label_selectors),
                "pinned_pod": pinned.pod_name,
                "pod_uid": pinned.pod_uid,
                "pod_ip": pinned.pod_ip,
            },
        ),
        faults=[
            ResourceFaultSpec(
                fault_type=FaultType.RESOURCE_EXHAUSTION,
                duration=spec.fault.duration,
                cpu_percent=cpu_load,
            )
        ],
        rollback=True,
        pinned_infra_id=infra,
        readiness_state="ready",
    )
    orch.run_ai_experiment(AdvisorReport(anomalies_found=0, generated_experiments=[exp]))

    # --- START MODIFICATION ---
    # Pre-apply identity from production ManifestWriter (same rules as approve path).
    # Never invent suffix; never use scenario.fault.name as metadata.name.
    import yaml as _yaml

    from chaosgen.advisor.manifest_writer import ManifestWriter

    inject_cfg = settings.inject
    writer = ManifestWriter()
    fault0 = exp.faults[0]
    rendered = writer.write_chaosmesh_fault(
        exp,
        fault0,
        run_id=str(expected_run_id),
        label_key=(inject_cfg.label_key if inject_cfg else "app"),
        managed_by=(inject_cfg.managed_by_label if inject_cfg else "chaosgen"),
        ephemeral=(inject_cfg.ephemeral_label if inject_cfg else "true"),
        prefer_self_expiring=(
            inject_cfg.prefer_self_expiring_chaos if inject_cfg else True
        ),
        suffix="0",  # matches ChaosOrchestrator fault_index for first fault
    )
    rendered_doc = _yaml.safe_load(rendered.read_text(encoding="utf-8")) or {}
    rendered_meta = rendered_doc.get("metadata") or {}
    declared_manifest = {
        "kind": str(rendered_doc.get("kind") or "StressChaos"),
        "name": str(rendered_meta.get("name") or ""),
        "namespace": str(
            rendered_meta.get("namespace") or spec.target.namespace or "default"
        ),
        "path": str(rendered),
        "source": "manifest_writer_pre_apply",
    }
    if not declared_manifest["name"]:
        raise RuntimeError("ManifestWriter produced empty metadata.name")
    # --- END MODIFICATION ---

    holder: dict[str, Any] = {}
    started = threading.Event()

    def _approve() -> None:
        started.set()
        try:
            holder["result"] = orch.approve_and_run(0)
            holder["run_id"] = getattr(orch, "_run_id", None)
        except Exception as exc:  # noqa: BLE001 — surface at final harvest
            holder["error"] = f"{type(exc).__name__}: {exc}"

    thread = threading.Thread(target=_approve, name="pr5-approve-and-run", daemon=True)
    thread.start()
    started.wait(timeout=30.0)

    def cancel_fn() -> dict[str, Any]:
        # Reuse HALT cancel accept — do not require mutating_lock.
        return orch.request_cancellation(actor="pr5_live_cleanup")

    return {
        "path": "chaos_orchestrator_approve_and_run",
        "approve_thread_started": True,
        "approve_thread": thread,
        "approve_started_event": started,
        "holder": holder,
        "cancel_fn": cancel_fn,
        "chaos_orchestrator": orch,
        "expected_run_id": str(expected_run_id),
        "declared_manifest": declared_manifest,
        "experiment_name": exp.name,
        "fault_kind": "StressChaos",
        "duration": spec.fault.duration,
        "cpu_load": cpu_load,
        "cpu_workers": int(spec.fault.cpu_workers or 1),
    }


def build_live_pr5_orchestrator(
    spec: Pr5ScenarioSpec,
    *,
    binding: LiveBinding,
    pin: PinnedEndpoint,
    run_id: Optional[str] = None,
    out_dir: Optional[Path] = None,
    kubectl_run: Optional[KubectlRunFn] = None,
    hitl_inject: Optional[HitlInjectFn] = None,
    prom_factory: Optional[PromFactoryFn] = None,
    clock: Callable[[], float] = time.monotonic,
    sleeper: Callable[[float], None] = time.sleep,
    await_timeout_s: float = 90.0,
    await_poll_s: float = 0.5,
    approve_join_timeout_s: float = 5.0,
    final_worker_join_timeout_s: float = 30.0,
) -> Pr5RunOrchestrator:
    """Wire Pr5RunOrchestrator to live Prom + Mesh + HITL (injectable for mocks)."""
    krun = kubectl_run or default_kubectl_run
    pfactory = prom_factory or (
        lambda url, pod: make_prometheus_cpu_transport(prom_url=url, pod=pod)
    )
    expected_run_id = str(run_id or uuid.uuid4())
    # Name unbound until ManifestWriter / declared_manifest / run-id discovery.
    intent = ManifestIntent(
        kind="StressChaos",
        name="",
        namespace=spec.target.namespace,
        expected_run_id=expected_run_id,
        identity_bound=False,
    )
    # Dedicated worker state — never overwritten by partial inject_meta updates.
    worker_state: dict[str, Any] = {
        "thread": None,
        "holder": {},
        "cancel_fn": None,
        "chaos_orchestrator": None,
    }
    inject_meta: dict[str, Any] = {"intent": intent, "expected_run_id": expected_run_id}
    # StressChaos live records use container id ns/pod/server (cartservice).
    expected_container = "server"

    def ready_replicas(_s: Pr5ScenarioSpec) -> int:
        argv = bound_kubectl_argv(
            binding,
            "-n",
            spec.target.namespace,
            "get",
            "deploy",
            spec.target.workload,
            "-o",
            "jsonpath={.status.readyReplicas}",
        )
        proc = krun(argv)
        if proc.returncode != 0:
            raise RuntimeError(f"ready_replicas kubectl failed: {proc.stderr}")
        text = (proc.stdout or "").strip()
        return int(text) if text else 0

    def resolve_endpoint(_s: Pr5ScenarioSpec) -> PinnedEndpoint:
        argv = bound_kubectl_argv(
            binding,
            "-n",
            spec.target.namespace,
            "get",
            "pod",
            pin.pod_name,
            "-o",
            "jsonpath={.metadata.uid} {.status.podIP} {.status.phase}",
        )
        proc = krun(argv)
        if proc.returncode != 0:
            raise RuntimeError(f"pin verify failed: {proc.stderr}")
        parts = (proc.stdout or "").split()
        if len(parts) < 3:
            raise RuntimeError(f"pin verify incomplete: {proc.stdout!r}")
        uid, ip, phase = parts[0], parts[1], parts[2]
        if uid != pin.pod_uid or ip != pin.pod_ip or phase != "Running":
            raise RuntimeError(
                f"pin drift: live={uid}/{ip}/{phase} expected="
                f"{pin.pod_uid}/{pin.pod_ip}/Running"
            )
        return pin

    def transport_for_pin(_s: Pr5ScenarioSpec, pinned: PinnedEndpoint) -> CpuTransport:
        return pfactory(binding.prometheus_url, pinned.pod_name)

    def inject(s: Pr5ScenarioSpec, p: PinnedEndpoint) -> dict[str, Any]:
        intent.note(f"inject_start expected_run_id={expected_run_id}")
        if hitl_inject is not None:
            result = dict(hitl_inject(s, p) or {})
            # Mocks must honor pre-apply expected_run_id.
            result.setdefault("expected_run_id", expected_run_id)
        else:
            result = dict(
                default_hitl_inject(
                    s, p, binding=binding, expected_run_id=expected_run_id
                )
                or {}
            )
        if str(result.get("expected_run_id") or "") != expected_run_id:
            raise RuntimeError(
                "hitl expected_run_id drift vs pre-apply pin: "
                f"{result.get('expected_run_id')!r}!={expected_run_id!r}"
            )
        inject_meta.update(result)
        worker_state["thread"] = result.get("approve_thread")
        worker_state["holder"] = result.get("holder") if isinstance(result.get("holder"), dict) else {}
        worker_state["cancel_fn"] = result.get("cancel_fn")
        worker_state["chaos_orchestrator"] = result.get("chaos_orchestrator")
        # Bind CR identity from ManifestWriter declaration before await/cleanup.
        declared = result.get("declared_manifest")
        if isinstance(declared, dict):
            intent.bind_identity(
                name=str(declared.get("name") or ""),
                namespace=str(declared.get("namespace") or spec.target.namespace),
                uid=(str(declared["uid"]) if declared.get("uid") else None),
                source=str(declared.get("source") or "declared_manifest"),
            )
        _sync_identity_from_orchestrator()
        if hitl_inject is None and result.get("path") != "chaos_orchestrator_approve_and_run":
            raise RuntimeError("live inject must use ChaosOrchestrator approve_and_run")
        started = result.get("approve_started_event")
        if started is not None and hasattr(started, "is_set") and not started.is_set():
            raise RuntimeError("approve_worker_never_started")
        thread = result.get("approve_thread")
        public = {
            k: v
            for k, v in result.items()
            if k
            not in (
                "approve_thread",
                "approve_started_event",
                "holder",
                "cancel_fn",
                "chaos_orchestrator",
            )
        }
        public["approve_thread_alive"] = bool(
            getattr(thread, "is_alive", lambda: False)()
        )
        public["holder_error"] = (result.get("holder") or {}).get("error")
        public["expected_run_id"] = expected_run_id
        public["intent"] = {
            "kind": intent.kind,
            "name": intent.name,
            "namespace": intent.namespace,
            "expected_run_id": intent.expected_run_id,
            "identity_bound": intent.identity_bound,
            "tracked_uid": intent.tracked_uid,
        }
        return public

    def _sync_identity_from_orchestrator() -> None:
        orch = worker_state.get("chaos_orchestrator")
        if orch is None:
            return
        for declared in list(getattr(orch, "manifest_intents", None) or []):
            if not isinstance(declared, dict):
                continue
            if str(declared.get("run_id") or "") != expected_run_id:
                continue
            kind = str(declared.get("kind") or "")
            if kind and kind.lower() not in ("stresschaos", "stress"):
                continue
            name = str(declared.get("name") or "")
            ns = str(declared.get("namespace") or spec.target.namespace)
            uid = declared.get("uid") or declared.get("tracked_uid")
            intent.bind_identity(
                name=name,
                namespace=ns,
                uid=str(uid) if uid else None,
                source="chaos_orchestrator.manifest_intents",
            )

    def _cr_matches_pin_target(doc: dict[str, Any], p: PinnedEndpoint) -> bool:
        meta = doc.get("metadata") or {}
        labels = meta.get("labels") or {}
        annotations = meta.get("annotations") or {}
        if str(labels.get("chaosgen.io/pinned-pod-uid") or "") == p.pod_uid:
            return True
        if str(annotations.get("chaosgen.io/pinned-pod-name") or "") == p.pod_name:
            return True
        selector = (doc.get("spec") or {}).get("selector") or {}
        pods_map = selector.get("pods") or {}
        for _ns, names in pods_map.items():
            if isinstance(names, list) and p.pod_name in names:
                return True
        return False

    def _discover_identity_by_run_id(p: PinnedEndpoint) -> None:
        """List StressChaos in target namespace by run-id; require exactly one match."""
        if intent.identity_bound:
            return
        argv = bound_kubectl_argv(
            binding,
            "-n",
            spec.target.namespace,
            "get",
            "stresschaos",
            "-l",
            f"chaosgen.io/owned-by=aio,chaosgen.io/run-id={expected_run_id}",
            "-o",
            "json",
        )
        proc = krun(argv)
        if proc.returncode != 0:
            err = (proc.stderr or "").lower()
            if "notfound" in err or "not found" in err:
                return
            intent.note(f"discover_list_failed:{(proc.stderr or '')[:200]}")
            return
        try:
            payload = json.loads(proc.stdout or "{}")
        except json.JSONDecodeError:
            intent.note("discover_list_invalid_json")
            return
        items = payload.get("items") if isinstance(payload, dict) else None
        if not isinstance(items, list):
            return
        owned: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            if not ownership_matches_pr1(item, run_id=expected_run_id):
                continue
            if not _cr_matches_pin_target(item, p):
                intent.note("discover_skip_target_mismatch")
                continue
            owned.append(item)
        if len(owned) == 0:
            return
        if len(owned) > 1:
            names = [str((o.get("metadata") or {}).get("name") or "") for o in owned]
            intent.note(f"discover_ambiguous_refuse:{','.join(names)}")
            return
        meta = owned[0].get("metadata") or {}
        intent.bind_identity(
            name=str(meta.get("name") or ""),
            namespace=str(meta.get("namespace") or spec.target.namespace),
            uid=str(meta["uid"]) if meta.get("uid") else None,
            source="run_id_label_discovery",
        )

    def _resolve_identity(p: PinnedEndpoint) -> bool:
        if intent.identity_bound and intent.name:
            return True
        _sync_identity_from_orchestrator()
        if intent.identity_bound and intent.name:
            return True
        _discover_identity_by_run_id(p)
        return bool(intent.identity_bound and intent.name)

    def _get_stresschaos_doc(p: Optional[PinnedEndpoint] = None) -> Optional[dict[str, Any]]:
        pin_for_discover = p or pin
        _resolve_identity(pin_for_discover)
        if not intent.identity_bound or not intent.name:
            return None
        argv = bound_kubectl_argv(
            binding,
            "-n",
            intent.namespace or spec.target.namespace,
            "get",
            "stresschaos",
            intent.name,
            "-o",
            "json",
        )
        proc = krun(argv)
        if proc.returncode != 0:
            err = (proc.stderr or "").lower()
            if "notfound" in err or "not found" in err:
                return None
            raise RuntimeError(f"get stresschaos failed: {proc.stderr}")
        return _json_from_kubectl(proc)

    def _track_cr_if_owned(doc: dict[str, Any]) -> None:
        """Record UID only when ownership matches **expected** pre-apply run-id."""
        if not ownership_matches_pr1(doc, run_id=expected_run_id):
            intent.note("seen_foreign_or_mismatched_run_id")
            return
        meta = doc.get("metadata") or {}
        # Adopt writer name if we only have run-id discovery pending.
        if not intent.identity_bound:
            intent.bind_identity(
                name=str(meta.get("name") or ""),
                namespace=str(meta.get("namespace") or intent.namespace),
                uid=str(meta["uid"]) if meta.get("uid") else None,
                source="track_adopt",
            )
        if str(meta.get("name") or "") != intent.name:
            return
        if str(meta.get("namespace") or "") != intent.namespace:
            return
        uid = meta.get("uid")
        if not uid:
            return
        intent.seen = True
        if intent.tracked_uid is None:
            intent.tracked_uid = str(uid)
            intent.note(f"tracked_uid={uid}")
        elif str(intent.tracked_uid) != str(uid):
            intent.note(f"uid_changed:{intent.tracked_uid}->{uid}")

    def await_injected(s: Pr5ScenarioSpec, p: PinnedEndpoint) -> MeshFaultView:
        deadline = float(clock()) + float(await_timeout_s)
        last: Optional[MeshFaultView] = None
        while float(clock()) < deadline:
            doc = _get_stresschaos_doc(p)
            status = None
            if doc is not None:
                # Track owned CR even if AllInjected is still False.
                _track_cr_if_owned(doc)
                status = doc.get("status") if isinstance(doc.get("status"), dict) else {}
            now = float(clock())
            last = parse_stresschaos_status(
                status,
                pinned=p,
                expected_container=expected_container,
                fault_remaining_s=None,
                client_monotonic_s=now,
                detail="live_mesh_poll",
            )
            if last.injected and last.selected and last.fault_active:
                return last
            sleeper(min(await_poll_s, max(0.0, deadline - float(clock()))))
        # Timeout: still return last view (may be Selected-only). Cleanup uses intent.
        if last is None:
            last = MeshFaultView(
                injected=False,
                selected=False,
                selected_pods=[],
                fault_active=False,
                detail="await_injected_timeout",
                client_monotonic_s=float(clock()),
            )
        else:
            last = MeshFaultView(
                injected=last.injected,
                selected=last.selected,
                selected_pods=list(last.selected_pods),
                fault_active=last.fault_active,
                fault_remaining_s=last.fault_remaining_s,
                detail="await_injected_timeout",
                raw_status=last.raw_status,
                client_monotonic_s=float(clock()),
            )
        intent.note("await_injected_timeout")
        return last

    def fault_active(s: Pr5ScenarioSpec, p: PinnedEndpoint) -> MeshFaultView:
        doc = _get_stresschaos_doc(p)
        status = None
        if doc is not None:
            _track_cr_if_owned(doc)
            status = doc.get("status") if isinstance(doc.get("status"), dict) else {}
        now = float(clock())
        return parse_stresschaos_status(
            status,
            pinned=p,
            expected_container=expected_container,
            fault_remaining_s=None,
            client_monotonic_s=now,
            detail="live_fault_active_poll",
        )

    def _cancel_worker() -> dict[str, Any]:
        cancel = worker_state.get("cancel_fn")
        if callable(cancel):
            try:
                return dict(cancel() or {})
            except Exception as exc:  # noqa: BLE001
                return {"cancel_requested": False, "error": str(exc)}
        orch = worker_state.get("chaos_orchestrator")
        if orch is not None and hasattr(orch, "request_cancellation"):
            return dict(orch.request_cancellation(actor="pr5_live_cleanup") or {})
        return {"cancel_requested": False, "skipped": True}

    def _final_harvest_worker() -> tuple[Optional[str], bool]:
        """Join until dead or timeout. Short join alone is never 'finished' proof."""
        thread = worker_state.get("thread")
        holder = worker_state.get("holder")
        if holder is None:
            holder = {}
        alive = False
        if thread is not None:
            # MODIFIED: always join with final timeout; never treat short join as done.
            thread.join(timeout=float(final_worker_join_timeout_s))
            alive = bool(thread.is_alive())
            if not alive:
                time.sleep(0)
            else:
                thread.join(timeout=0.05)
                alive = bool(thread.is_alive())
        inject_meta["approve_still_running_after_cleanup"] = alive
        err = holder.get("error")
        return (str(err) if err else None), alive

    def _worker_final_dict(
        err: Optional[str], alive: bool
    ) -> dict[str, Any]:
        holder = worker_state.get("holder")
        if holder is None:
            holder = {}
        result = holder.get("result")
        summary: Any = None
        if isinstance(result, dict):
            summary = {
                k: result.get(k)
                for k in ("ran", "outcome", "reason", "experiment")
                if k in result
            }
        elif result is not None:
            summary = str(result)[:240]
        return {
            "alive": bool(alive),
            "error": err,
            "result_summary": summary,
            "harvested_at": "cleanup",
        }

    def _ownership_dict(doc: Optional[dict[str, Any]]) -> dict[str, Any]:
        if doc is None:
            return {
                "owned_by": None,
                "run_id": None,
                "expected_run_id": expected_run_id,
                "matched": False,
            }
        labels = (doc.get("metadata") or {}).get("labels") or {}
        return {
            "owned_by": labels.get("chaosgen.io/owned-by"),
            "run_id": labels.get("chaosgen.io/run-id"),
            "expected_run_id": expected_run_id,
            "matched": ownership_matches_pr1(doc, run_id=expected_run_id),
        }

    def _list_owned_after_delete() -> dict[str, Any]:
        argv = bound_kubectl_argv(
            binding,
            "-n",
            intent.namespace or spec.target.namespace,
            "get",
            "stresschaos",
            "-l",
            f"chaosgen.io/owned-by=aio,chaosgen.io/run-id={expected_run_id}",
            "-o",
            "json",
        )
        proc = krun(argv)
        items: list[Any] = []
        if proc.returncode == 0:
            try:
                payload = json.loads(proc.stdout or "{}")
                raw_items = payload.get("items") if isinstance(payload, dict) else None
                if isinstance(raw_items, list):
                    items = raw_items
            except json.JSONDecodeError:
                items = []
        return {
            "returncode": proc.returncode,
            "stderr": (proc.stderr or "")[:500],
            "count": len(items),
            "names": [
                str((it.get("metadata") or {}).get("name") or "")
                for it in items
                if isinstance(it, dict)
            ],
        }

    def _mk_cleanup(
        *,
        verified: bool,
        cr_gone: bool,
        detail: str,
        worker_err: Optional[str],
        alive: bool,
        doc: Optional[dict[str, Any]] = None,
        post_delete_get: Optional[dict[str, Any]] = None,
        post_delete_list: Optional[dict[str, Any]] = None,
    ) -> CleanupView:
        meta = (doc or {}).get("metadata") or {}
        uid = intent.tracked_uid or meta.get("uid")
        return CleanupView(
            verified=verified,
            cr_gone=cr_gone,
            detail=detail,
            cr_uid=str(uid) if uid else None,
            cr_name=intent.name or None,
            cr_namespace=intent.namespace or None,
            ownership=_ownership_dict(doc)
            if doc is not None
            else {
                "owned_by": "aio" if intent.identity_bound else None,
                "run_id": expected_run_id if intent.identity_bound else None,
                "expected_run_id": expected_run_id,
                "matched": bool(intent.identity_bound and intent.seen),
            },
            post_delete_get=post_delete_get,
            post_delete_list=post_delete_list,
            worker_final=_worker_final_dict(worker_err, alive),
        )

    def cleanup(s: Pr5ScenarioSpec, p: PinnedEndpoint) -> CleanupView:
        # --- START MODIFICATION ---
        # Cancel → resolve identity → delete owned CR → persist evidence pack.
        cancel_out = _cancel_worker()
        intent.note(f"cancel={cancel_out}")
        sleeper(min(0.05, float(approve_join_timeout_s)))

        _resolve_identity(p)
        if not intent.identity_bound or not intent.name:
            worker_err, alive = _final_harvest_worker()
            detail = "intent_identity_unbound_refuse_delete;ledger_kept"
            if worker_err:
                detail = f"{detail};worker:{worker_err}"
            if alive:
                detail = f"{detail};worker_alive"
            return _mk_cleanup(
                verified=False,
                cr_gone=False,
                detail=detail,
                worker_err=worker_err,
                alive=alive,
            )

        doc = _get_stresschaos_doc(p)
        if doc is not None:
            _track_cr_if_owned(doc)

        if doc is None:
            worker_err, alive = _final_harvest_worker()
            late = _get_stresschaos_doc(p)
            if late is not None:
                _track_cr_if_owned(late)
                intent.note("late_apply_after_empty_get")
                return _mk_cleanup(
                    verified=False,
                    cr_gone=False,
                    detail="late_apply_after_cleanup_get;ledger_kept",
                    worker_err=worker_err,
                    alive=alive,
                    doc=late,
                )
            gone_get = {
                "returncode": 1,
                "stdout": "",
                "stderr": "NotFound",
                "gone": True,
            }
            gone_list = _list_owned_after_delete()
            if alive:
                return _mk_cleanup(
                    verified=False,
                    cr_gone=True,
                    detail="worker_alive_after_cancel_inconclusive;ledger_kept",
                    worker_err=worker_err,
                    alive=alive,
                    post_delete_get=gone_get,
                    post_delete_list=gone_list,
                )
            if not intent.seen and intent.tracked_uid is None:
                detail = "intent_unverified_inconclusive;ledger_kept"
                if worker_err:
                    detail = f"{detail};worker:{worker_err}"
                return _mk_cleanup(
                    verified=False,
                    cr_gone=True,
                    detail=detail,
                    worker_err=worker_err,
                    alive=alive,
                    post_delete_get=gone_get,
                    post_delete_list=gone_list,
                )
            if worker_err:
                return _mk_cleanup(
                    verified=False,
                    cr_gone=True,
                    detail=f"already_gone_but_worker_error;ledger_kept;worker:{worker_err}",
                    worker_err=worker_err,
                    alive=alive,
                    post_delete_get=gone_get,
                    post_delete_list=gone_list,
                )
            return _mk_cleanup(
                verified=True,
                cr_gone=True,
                detail="already_gone",
                worker_err=worker_err,
                alive=alive,
                post_delete_get=gone_get,
                post_delete_list=gone_list,
            )

        ok, reason, adopted = evaluate_cleanup_preconditions(
            doc,
            expected_run_id=expected_run_id,
            tracked_uid=intent.tracked_uid,
            intent_name=intent.name,
            intent_namespace=intent.namespace,
        )
        if adopted and intent.tracked_uid is None:
            intent.tracked_uid = adopted
            intent.seen = True
            intent.note(f"adopted_uid_at_cleanup={adopted}")
        if not ok:
            worker_err, alive = _final_harvest_worker()
            detail = f"{reason};ledger_kept"
            if worker_err:
                detail = f"{detail};worker:{worker_err}"
            return _mk_cleanup(
                verified=False,
                cr_gone=False,
                detail=detail,
                worker_err=worker_err,
                alive=alive,
                doc=doc,
            )

        pre_delete_doc = doc
        argv = bound_kubectl_argv(
            binding,
            "-n",
            intent.namespace,
            "delete",
            "stresschaos",
            intent.name,
            "--ignore-not-found=true",
            "--wait=true",
            "--timeout=60s",
        )
        proc = krun(argv)
        if proc.returncode != 0:
            worker_err, alive = _final_harvest_worker()
            detail = f"delete failed: {proc.stderr or proc.stdout};ledger_kept"
            if worker_err:
                detail = f"{detail};worker:{worker_err}"
            return _mk_cleanup(
                verified=False,
                cr_gone=False,
                detail=detail,
                worker_err=worker_err,
                alive=alive,
                doc=pre_delete_doc,
            )

        check = bound_kubectl_argv(
            binding,
            "-n",
            intent.namespace,
            "get",
            "stresschaos",
            intent.name,
            "-o",
            "name",
        )
        gone_proc = krun(check)
        gone = gone_proc.returncode != 0 or not (gone_proc.stdout or "").strip()
        post_delete_get = {
            "returncode": gone_proc.returncode,
            "stdout": (gone_proc.stdout or "")[:500],
            "stderr": (gone_proc.stderr or "")[:500],
            "gone": gone,
        }
        post_delete_list = _list_owned_after_delete()

        thread = worker_state.get("thread")
        if thread is not None:
            thread.join(timeout=float(approve_join_timeout_s))

        worker_err, alive = _final_harvest_worker()

        late = _get_stresschaos_doc(p)
        if late is not None:
            intent.note("late_apply_after_delete")
            detail = "late_apply_after_delete;ledger_kept"
            if worker_err:
                detail = f"{detail};worker:{worker_err}"
            return _mk_cleanup(
                verified=False,
                cr_gone=False,
                detail=detail,
                worker_err=worker_err,
                alive=alive,
                doc=late,
                post_delete_get=post_delete_get,
                post_delete_list=post_delete_list,
            )

        if not gone:
            detail = "cr_still_present;ledger_kept"
            if worker_err:
                detail = f"{detail};worker:{worker_err}"
            return _mk_cleanup(
                verified=False,
                cr_gone=False,
                detail=detail,
                worker_err=worker_err,
                alive=alive,
                doc=pre_delete_doc,
                post_delete_get=post_delete_get,
                post_delete_list=post_delete_list,
            )

        if alive:
            detail = "deleted_but_worker_alive_inconclusive;ledger_kept"
            if worker_err:
                detail = f"{detail};worker:{worker_err}"
            return _mk_cleanup(
                verified=False,
                cr_gone=True,
                detail=detail,
                worker_err=worker_err,
                alive=alive,
                doc=pre_delete_doc,
                post_delete_get=post_delete_get,
                post_delete_list=post_delete_list,
            )

        if worker_err:
            return _mk_cleanup(
                verified=False,
                cr_gone=True,
                detail=f"worker_error_after_cleanup;ledger_kept;worker:{worker_err}",
                worker_err=worker_err,
                alive=alive,
                doc=pre_delete_doc,
                post_delete_get=post_delete_get,
                post_delete_list=post_delete_list,
            )
        return _mk_cleanup(
            verified=True,
            cr_gone=True,
            detail="live_cleanup_verified",
            worker_err=worker_err,
            alive=alive,
            doc=pre_delete_doc,
            post_delete_get=post_delete_get,
            post_delete_list=post_delete_list,
        )
        # --- END MODIFICATION ---


    orch = Pr5RunOrchestrator(
        spec=spec,
        ready_replicas=ready_replicas,
        resolve_endpoint=resolve_endpoint,
        inject=inject,
        await_injected=await_injected,
        fault_active=fault_active,
        cleanup=cleanup,
        transport_for_pin=transport_for_pin,
        clock=clock,
        sleeper=sleeper,
        out_dir=out_dir,
    )
    # Test/diagnostics hook — not part of public live contract.
    orch._pr5_worker_state = worker_state  # type: ignore[attr-defined]
    orch._pr5_intent = intent  # type: ignore[attr-defined]
    return orch
