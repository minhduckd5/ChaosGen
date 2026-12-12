from contextlib import ExitStack, contextmanager
from typing import Dict, Any, Iterator, List, Optional, Sequence
import json
import os
import threading
import re
import time
from concurrent.futures import ThreadPoolExecutor
import logging
import uuid
from pathlib import Path

from transitions import Machine

from .modules.base import BaseChaosModule
from .modules.chaos_toolkit import ChaosToolkitModule
from .modules.kube_monkey import KubeMonkeyModule
from .modules.pumba import PumbaModule
from .modules.chaos_monkey import ChaosMonkeyModule
from .modules.toxiproxy import ToxiproxyModule
from .modules.muxy import MuxyModule
from .modules.kubectl_chaos import KubectlChaosModule
from .config.loader import ConfigLoader
from .ucal.translator import ChaosTranslator, ExecutionEnvironment
from .ucal.validation import SteadyStateValidator
from .safety.monitor import DeadMansSwitch
from .safety.governance import BlastRadiusController, SafetyPolicy
from .schemas.faults import ChaosExperiment, FaultType
from .schemas.scenarios import AdvisorReport
from .evaluation.batch_verdict import worst as _worst  # a parallel stage is only as good as its worst step


def _target(exp: "ChaosExperiment") -> str:
    return f"{exp.target.namespace or 'default'}/{exp.target.name}"


def _inconclusive_reasons(effect: Optional[Dict[str, Any]], peers: List[Dict[str, Any]],
                          cleanup: Optional[str], recovery: Optional[str]) -> List[str]:
    """What kept a run from a verdict, most specific first. Each reason names the step it belongs to."""
    reasons = []
    if cleanup not in (None, "pass", "deferred"):
        reasons.append(f"cleanup was {cleanup}")
    if recovery not in (None, "pass", "deferred"):
        reasons.append(f"recovery was {recovery}")
    if effect and effect.get("status") != "observed":
        reasons.append(f"the fault had no visible effect ({effect.get('detail')})")
    for row in peers:
        if row.get("outcome") != "PASS":
            detail = (row.get("effect") or {}).get("detail")
            reasons.append(f"parallel step {row['name']} on {row['target']} was {row.get('outcome')}"
                           + (f" ({detail})" if detail else ""))
    return reasons or ["telemetry could not verify the claim"]


def _parse_duration_seconds_safe(value: Optional[str]) -> Optional[int]:
    if not value:
        return None
    from chaosgen.advisor.manifest_writer import _parse_duration_seconds

    return _parse_duration_seconds(value)


def _clip(text: str, limit: int = 400) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _failure_text(result: Dict[str, Any]) -> str:
    """The most specific reason a tool gave for failing, kept short enough for one audit note.

    A Kubernetes API error carries headers before its body; the body's Status message (for
    example an admission webhook's reason) is the part that says what to fix, so it leads."""
    for key in ("error", "stderr", "message", "reason"):
        value = result.get(key)
        if not value:
            continue
        text = str(value)
        found = re.search(r'"message"\s*:\s*"((?:[^"\\]|\\.)*)"', text)
        if found:
            status = re.match(r"\s*\((\d{3})\)\s*Reason:\s*(\w+)", text)
            message = found.group(1).replace('\\"', '"').replace("\\\\", "\\")
            return _clip(f"{status.group(1)} {status.group(2)}: {message}" if status else message)
        return _clip(text)
    return "no error text returned by the tool"


class ChaosOrchestrator:
    """
    Main orchestrator for managing all chaos tools.
    Implements the Event-Driven State Machine with HITL approval gate
    for AI-generated experiments.
    """
    # replaced, never mutated in place; the default covers instances built without __init__
    _parallel_peers: Sequence[Any] = ()


    # --- START MODIFICATION ---
    # Real K8s inject via kubectl-chaos + Chaos Mesh manifests
    # --- END MODIFICATION ---
    MODULE_REGISTRY = {
        "chaos-toolkit": ChaosToolkitModule,
        "kube-monkey": KubeMonkeyModule,
        "pumba": PumbaModule,
        "chaos-monkey": ChaosMonkeyModule,
        "toxiproxy": ToxiproxyModule,
        "muxy": MuxyModule,
        "kubectl-chaos": KubectlChaosModule,
    }

    states = ["idle", "pending_approval", "steady_state_check", "injecting", "verifying", "rollback"]

    def __init__(self, config_path: Optional[str] = None, history_store=None):
        self.config_loader = ConfigLoader(config_path) if config_path else ConfigLoader()
        self.modules: Dict[str, BaseChaosModule] = {}
        self._cg_settings = None
        # Set only while a run is bound to a non-active profile (run_target): the operator's own settings.
        self._cg_settings_base = None
        self._run_mesh_session = None
        # Held by every run and batch Check/queue: a target switch never overlaps another run or Check.
        self._target_lock = threading.RLock()
        # MODIFIED: remember settings path so SS/reload do not silently use APPDATA
        self._settings_path = config_path
        self._run_id: Optional[str] = None
        # MODIFIED: Stage 2c — wall clock for Dashboard active_run.elapsed_seconds
        self._active_run_started_at: Optional[float] = None
        self.active_manifests: List[Dict[str, Any]] = []
        # Lab Mesh PR1b: declared intents retained for recovery even when not cleaned.
        self.manifest_intents: List[Dict[str, Any]] = []
        self.suite_manifests: List[Dict[str, Any]] = []
        self.active_plans = []
        self.last_rollback_status: Optional[str] = None
        self.last_outcome: Optional[str] = None
        self._suite_mode: bool = False
        self._suite_abort: bool = False
        # Other steps of a parallel batch stage. They share the primary's run, cleanup and HALT.
        self._parallel_peers: List[ChaosExperiment] = []
        self.suite_results: List[Dict[str, Any]] = []
        # --- START MODIFICATION ---
        self._ctk_run_active: bool = False
        # --- START MODIFICATION ---
        # MS-Q2: last CTK stdio/journal for active-run log pane (G2=A single run).
        self._last_run_verbose: Optional[Dict[str, Any]] = None
        # --- END MODIFICATION ---
        # --- END MODIFICATION ---

        from chaosgen.config.settings import load_settings
        from chaosgen.safety.governance import SafetyPolicy

        try:
            self._cg_settings = load_settings(config_path)
            safety_policy = SafetyPolicy.from_settings(self._cg_settings.safety)
        except Exception:
            self._cg_settings = None
            safety_policy = None

        self._initialize_modules()
        inject = getattr(self._cg_settings, "inject", None) if self._cg_settings else None
        hints_env = None
        if self._cg_settings and self._cg_settings.hints:
            env = self._cg_settings.hints.environment
            hints_env = env.value if hasattr(env, "value") else str(env) if env else None
        self.translator = ChaosTranslator(
            inject_settings=inject,
            hints_environment=hints_env,
        )
        self.validator = SteadyStateValidator()
        self.blast_radius_controller = BlastRadiusController(safety_policy)
        self.dead_mans_switch: Optional[DeadMansSwitch] = None
        self.logger = logging.getLogger("ChaosOrchestrator")
        from chaosgen.config.connect_routing import apply_connect_profile_to_orchestrator

        apply_connect_profile_to_orchestrator(self)
        self.history_store = history_store
        self._current_experiment_db_id: Optional[int] = None
        self._experiment_db_ids: Dict[str, int] = {}
        self.last_verdict_report = None
        # MODIFIED: Keep the measured hypothesis separate from the overall run.
        self.last_hypothesis_outcome: Optional[str] = None
        self.last_recovery_status: Optional[str] = None
        self.current_experiment: Optional[ChaosExperiment] = None

        self.pending_experiments: List[ChaosExperiment] = []
        self.pending_report: Optional[AdvisorReport] = None
        self._queue_lock = threading.RLock()
        self._queue_path: Optional[Path] = None  # only the API process saves its queue

        # --- START MODIFICATION ---
        # P1 audit trail: emit-only hooks. Audit failures must never change
        # chaos flow, so every emit is best-effort (see _audit_emit).
        self.audit_store = None
        self._audit_actor: Optional[str] = None
        self._audit_path: str = "operator_direct"
        self._audit_path_override: Optional[str] = None
        self._audit_warned: bool = False
        self._injecting: bool = False
        # --- END MODIFICATION ---

        # --- START MODIFICATION ---
        # G2: cancel signal independent of mutating_lock; claim_api_run serializes starts
        self._cancel_requested = threading.Event()
        self._run_in_progress = False
        self._halt_actor: Optional[str] = None
        # --- END MODIFICATION ---

        # --- START MODIFICATION ---
        # Anti-reapprove: same AI queue must not inject the same experiment name twice.
        # Discarded on pre-inject abort (_abort_steady_state); cleared on new queue/reject.
        self._consumed_approvals: set[str] = set()
        # --- END MODIFICATION ---

        # --- START MODIFICATION ---
        # Form-first inject: operator environment overrides hint/auto-detect
        # --- END MODIFICATION ---

        self.machine = Machine(model=self, states=ChaosOrchestrator.states, initial="idle")
        self.machine.add_transition(
            trigger="start_experiment",
            source="idle",
            dest="steady_state_check",
            after="_run_steady_state_check",
        )
        self.machine.add_transition(
            trigger="check_passed",
            source="steady_state_check",
            dest="injecting",
            after="_execute_injection",
        )
        self.machine.add_transition(
            trigger="check_failed",
            source="steady_state_check",
            dest="idle",
            after="_requeue_pending_after_run",
        )
        self.machine.add_transition(
            trigger="injection_complete",
            source="injecting",
            dest="verifying",
            after="_run_verification",
        )
        self.machine.add_transition(
            trigger="verification_complete",
            source="verifying",
            dest="idle",
            after="_cleanup_and_requeue_pending",
        )
        self.machine.add_transition(
            trigger="trigger_rollback",
            source="*",
            dest="rollback",
            after="_execute_rollback",
        )
        self.machine.add_transition(
            trigger="rollback_complete",
            source="rollback",
            dest="idle",
            after="_cleanup_and_requeue_pending",
        )
        self.machine.add_transition(
            trigger="submit_for_approval", source="idle", dest="pending_approval"
        )
        self.machine.add_transition(
            trigger="approve_experiment",
            source="pending_approval",
            dest="steady_state_check",
            after="_run_steady_state_check",
        )
        self.machine.add_transition(
            trigger="reject_experiment",
            source="pending_approval",
            dest="idle",
            after="_clear_pending",
        )

    def reload_cg_settings(self, config_path: Optional[str] = None) -> None:
        """
        Re-read settings.yaml mid-session (GUI Settings Save).

        Without this, Approve/inject keeps the kubeconfig and operator_name
        snapshot from process start while Advisor/Experiments forms update.
        """
        # --- START MODIFICATION ---
        from chaosgen.config.connect_routing import apply_connect_profile_to_orchestrator
        from chaosgen.config.settings import load_settings
        from chaosgen.safety.governance import SafetyPolicy

        path = config_path if config_path is not None else getattr(self, "_settings_path", None)
        if config_path is not None:
            self._settings_path = config_path
        try:
            self._cg_settings = load_settings(path)
            safety_policy = SafetyPolicy.from_settings(self._cg_settings.safety)
        except Exception as exc:
            self.logger.warning("reload_cg_settings failed: %s", exc)
            return

        self.blast_radius_controller = BlastRadiusController(safety_policy)
        inject = getattr(self._cg_settings, "inject", None)
        hints_env = None
        if self._cg_settings.hints:
            env = self._cg_settings.hints.environment
            hints_env = env.value if hasattr(env, "value") else str(env) if env else None
        self.translator = ChaosTranslator(
            inject_settings=inject,
            hints_environment=hints_env,
        )
        self._initialize_modules()
        apply_connect_profile_to_orchestrator(self)
        self.logger.info("Reloaded ChaosGen settings from disk")
        # --- END MODIFICATION ---

    def _initialize_modules(self) -> None:
        module_configs = self.config_loader.get_all_modules()
        inject_cfg: Dict[str, Any] = {}
        ctk_cfg: Dict[str, Any] = {}
        connect_cfgs: Dict[str, Dict[str, Any]] = {}
        if self._cg_settings:
            from chaosgen.config.connect_routing import module_connect_configs, sync_inject_from_connect

            sync_inject_from_connect(self._cg_settings)
            connect_cfgs = module_connect_configs(self._cg_settings)
            inj = self._cg_settings.inject
        else:
            inj = None
        if inj:
            # --- START MODIFICATION ---
            # Phase C: native client + optional SSH bastion config
            bastion = inj.ssh_bastion
            inject_cfg = {
                "kubeconfig": inj.kubeconfig,
                "context": inj.context,
                "default_namespace": inj.default_namespace,
                "dry_run": inj.dry_run,
                "client": inj.client,
                "kubectl_timeout_s": inj.kubectl_timeout_s,
                "delete_force_on_timeout": inj.delete_force_on_timeout,
                "managed_by_label": inj.managed_by_label,
                "ephemeral_label": inj.ephemeral_label,
                "ssh_bastion": bastion.model_dump() if bastion else {},
            }
            ctk_cfg = {
                "dry_run": inj.dry_run,
                "timeout_s": max(120, int(inj.kubectl_timeout_s) * 4),
            }
            # --- END MODIFICATION ---
        for module_name, module_class in self.MODULE_REGISTRY.items():
            config = module_configs.get(module_name, {})
            if module_name == "kubectl-chaos":
                config = {**inject_cfg, **connect_cfgs.get("kubectl-chaos", {}), **config}
            if module_name == "pumba":
                config = {**connect_cfgs.get("pumba", {}), **config}
            if module_name == "toxiproxy":
                config = {**connect_cfgs.get("toxiproxy", {}), **config}
            if module_name == "chaos-toolkit" and self._cg_settings and self._cg_settings.inject:
                config = {**ctk_cfg, **config}
            self.modules[module_name] = module_class(config)
    
    def get_module(self, module_name: str) -> Optional[BaseChaosModule]:
        """
        Get a specific chaos module.
        
        Args:
            module_name: Name of the module
            
        Returns:
            BaseChaosModule instance or None
        """
        return self.modules.get(module_name)

    # --- START MODIFICATION ---
    # Form-first: operator environment + inject fields override hints/auto-detect
    def set_execution_environment(self, environment: str) -> None:
        """Lock UCAL tool mapping to an operator-selected environment."""
        from chaosgen.ucal.translator import ExecutionEnvironment

        key = (environment or "").strip().lower()
        mapping = {
            "kubernetes": ExecutionEnvironment.KUBERNETES,
            "k8s": ExecutionEnvironment.KUBERNETES,
            "k3s": ExecutionEnvironment.KUBERNETES,
            "docker": ExecutionEnvironment.DOCKER,
            "docker_compose": ExecutionEnvironment.DOCKER,
            "compose": ExecutionEnvironment.DOCKER,
            "systemd": ExecutionEnvironment.SYSTEMD,
        }
        env = mapping.get(key)
        if env is None:
            raise ValueError(
                f"Unsupported execution environment: {environment!r} "
                "(expected kubernetes|docker|systemd)"
            )
        self.translator.set_environment(env)
        self.logger.info("Execution environment locked to %s (form)", env.value)

    def configure_inject_from_form(
        self,
        *,
        environment: str,
        kubeconfig: Optional[str] = None,
        context: Optional[str] = None,
        dry_run: Optional[bool] = None,
        default_namespace: Optional[str] = None,
        label_key: Optional[str] = None,
    ) -> None:
        """Apply Experiments form fields before translate/inject."""
        self.set_execution_environment(environment)
        inj = getattr(self._cg_settings, "inject", None) if self._cg_settings else None
        if inj is not None:
            if kubeconfig is not None:
                inj.kubeconfig = kubeconfig or None
            if context is not None:
                inj.context = context or None
            if dry_run is not None:
                inj.dry_run = bool(dry_run)
            if default_namespace is not None:
                inj.default_namespace = default_namespace or "default"
            if label_key is not None:
                inj.label_key = label_key or "app"
            inj.enabled = True
            self.translator.inject = inj
        if self._cg_settings is not None:
            from chaosgen.config.connect_routing import apply_connect_profile_to_orchestrator

            apply_connect_profile_to_orchestrator(self)
    # --- END MODIFICATION ---

    def run_ctk_experiment(
        self,
        *,
        title: str,
        description: str = "",
        targets: Optional[List[Dict[str, Any]]] = None,
        faults: Optional[List[Dict[str, Any]]] = None,
        dry_run: Optional[bool] = None,
        prom_url: Optional[str] = None,
        label_key: str = "app",
        kube_context: Optional[str] = None,
        include_steady_state: bool = False,
        action_pause_seconds: float = 0,
        auto_rollback: bool = True,
    ) -> Dict[str, Any]:
        """
        Build a CTK experiment from intents and execute via ``chaos run``.

        Prefer ``faults`` (fault-centric with nested targets). Legacy ``targets`` flat list still supported.
        """
        import json
        from datetime import datetime, timezone

        from chaosgen.schemas.chaos_intent import (
            CtkExperimentIntent,
            CtkFaultIntent,
            CtkTargetRef,
        )
        from chaosgen.ucal.ctk_builder import build_experiment_from_intent

        inj = getattr(self._cg_settings, "inject", None) if self._cg_settings else None
        live = not (inj.dry_run if dry_run is None and inj else bool(dry_run))
        if live and (faults or targets):
            # This path has no role, readiness or success-check gate. Dry-run (chaos validate) still works.
            reason = "live Chaos Toolkit runs are disabled; use Experiments in the web UI, or tick Dry-run"
            self._run_id = str(uuid.uuid4())
            self._audit_path = "operator_direct"
            self._audit_emit("inject_finished", path_used="operator_direct", experiment_name=title,
                             outcome="blocked", notes=f"blocked before injection: {reason}")
            self.last_outcome = "BLOCKED"
            return {"ran": False, "success": False, "outcome": "BLOCKED", "reason": reason}
        max_n = 3
        blocked = ["kube-system", "monitoring"]
        if self._cg_settings and self._cg_settings.safety:
            max_n = int(self._cg_settings.safety.max_services_per_suite)
            blocked = list(self._cg_settings.safety.blocked_namespaces or blocked)

        ctx = kube_context or (inj.context if inj else None)

        if faults:
            fault_models = []
            for f in faults:
                refs = [
                    CtkTargetRef(
                        service=str(t["service"]),
                        namespace=str(t.get("namespace") or "default"),
                        label_key=str(t.get("label_key") or label_key),
                    )
                    for t in f.get("targets") or []
                ]
                if not refs:
                    raise ValueError("each fault requires at least one target")
                fault_models.append(
                    CtkFaultIntent(
                        fault_type=str(f.get("fault_type") or "process_kill"),
                        duration=str(f.get("duration") or "30s"),
                        latency=str(f.get("latency") or "100ms"),
                        loss_percentage=float(f.get("loss_percentage") or 10.0),
                        signal=str(f.get("signal") or "SIGKILL"),
                        targets=refs,
                    )
                )
            experiment_intent = CtkExperimentIntent(
                title=title,
                description=description or title,
                faults=fault_models,
                max_actions=max_n,
                blocked_namespaces=blocked,
                prom_url=prom_url,
                include_steady_state=include_steady_state,
                kube_context=ctx,
                action_pause_seconds=float(action_pause_seconds or 0),
                auto_rollback=bool(auto_rollback),
            )
        elif targets:
            from chaosgen.ucal.ctk_builder import CtkBuildIntent, CtkTargetIntent, build_experiment

            intent_targets = [
                CtkTargetIntent(
                    service=str(t["service"]),
                    namespace=str(t.get("namespace") or "default"),
                    label_key=str(t.get("label_key") or label_key),
                    fault_type=str(t.get("fault_type") or "process_kill"),
                    duration=str(t.get("duration") or "30s"),
                    latency=str(t.get("latency") or "100ms"),
                    loss_percentage=float(t.get("loss_percentage") or 10.0),
                    signal=str(t.get("signal") or "SIGKILL"),
                )
                for t in (targets or [])
            ]
            experiment = build_experiment(
                CtkBuildIntent(
                    title=title,
                    description=description or title,
                    targets=intent_targets,
                    max_actions=max_n,
                    blocked_namespaces=blocked,
                    prom_url=prom_url,
                    include_steady_state=include_steady_state,
                    kube_context=ctx,
                    action_pause_seconds=float(action_pause_seconds or 0),
                    auto_rollback=bool(auto_rollback),
                )
            )
        else:
            raise ValueError("CTK experiment requires faults[] or targets[]")

        if faults:
            experiment = build_experiment_from_intent(experiment_intent)

        out_dir = Path("scratch") / "ctk"
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        exp_path = out_dir / f"experiment-{stamp}.json"
        exp_path.write_text(
            json.dumps(experiment.to_ctk_dict(), indent=2),
            encoding="utf-8",
        )
        self.logger.info("Wrote CTK experiment: %s", exp_path)

        mod = self.get_module("chaos-toolkit")
        if not mod:
            return {"success": False, "error": "chaos-toolkit module not loaded", "path": str(exp_path)}

        use_dry = inj.dry_run if dry_run is None and inj else bool(dry_run)
        if dry_run is not None:
            use_dry = bool(dry_run)
        # Sync module dry-run
        if hasattr(mod, "dry_run"):
            mod.dry_run = use_dry

        # Ensure kubeconfig visible to chaosk8s
        if inj and inj.kubeconfig:
            os.environ.setdefault("KUBECONFIG", str(Path(inj.kubeconfig).expanduser()))
        if ctx:
            os.environ.setdefault("KUBERNETES_CONTEXT", ctx)

        # A2: CTK is the canonical runtime for operator-driven runs — same
        # hatch_used -> inject_started -> inject_finished trio as run_experiment.
        from chaosgen.storage.audit import TargetClusterContext

        ctk_context = TargetClusterContext(
            kube_context=ctx,
            kube_namespace=(inj.default_namespace if inj else None),
            environment_hint="kubernetes",
        )
        self._audit_path = "operator_direct"
        self._run_id = str(uuid.uuid4())
        self._active_run_started_at = time.time()
        self._audit_emit(
            "hatch_used", path_used="operator_direct", experiment_name=title
        )
        self._audit_emit(
            "inject_started",
            path_used="operator_direct",
            experiment_name=title,
            target_cluster_context=ctk_context,
        )

        self._ctk_run_active = True
        self._injecting = True
        try:
            result = mod.execute(
                "run_experiment",
                {"experiment_file": str(exp_path), "dry_run": use_dry},
            )
        finally:
            self._ctk_run_active = False
            self._injecting = False

        # --- START MODIFICATION ---
        # MS-Q2: capture CTK verbose for /v1/runs/active/log
        self._record_run_verbose(result if isinstance(result, dict) else {})
        # --- END MODIFICATION ---

        self._audit_emit(
            "inject_finished",
            path_used="operator_direct",
            experiment_name=title,
            target_cluster_context=ctk_context,
            outcome=self._outcome_from_result({**result, "dry_run": use_dry}),
        )

        result["experiment_path"] = str(exp_path)
        result["ctk_title"] = title
        try:
            report = self._evaluate_ctk_run(
                result,
                title=title,
                description=description or title,
            )
            self.last_verdict_report = report
            result["verdict"] = report.verdict.value
            self.last_outcome = report.verdict.value.upper()
        except Exception as exc:
            self.logger.warning("CTK verdict evaluation failed: %s", exc)
            if result.get("aborted"):
                self.last_outcome = "ABORTED"
            elif result.get("success"):
                self.last_outcome = "PASS" if not result.get("deviated") else "FAIL"
            else:
                self.last_outcome = "FAIL"
        self.logger.info(
            "CTK run finished success=%s aborted=%s status=%s journal=%s verdict=%s",
            result.get("success"),
            result.get("aborted"),
            result.get("journal_status"),
            result.get("journal_path"),
            result.get("verdict"),
        )
        return result

    def _evaluate_ctk_run(
        self,
        result: Dict[str, Any],
        *,
        title: str,
        description: str,
        acceptance_criteria: Optional[Dict[str, Any]] = None,
    ):
        """Parse CTK journal and build ExpectationVerdictReport (+ optional Prom merge)."""
        from chaosgen.evaluation.ctk_verdict import build_verdict_from_ctk_run
        from chaosgen.advisor.report_store import save_verdict_report
        from chaosgen.config.telemetry_endpoints import resolve_prometheus_url

        prom_url: Optional[str] = None
        try:
            prom_url = resolve_prometheus_url()
        except Exception:
            pass

        # --- START MODIFICATION ---
        # Lab-aware fallback: evaluation.fallback_criteria_path or Prom URL
        # markers (e.g. 10.50.1.220) → lab-boutique; else production demo SLA.
        criteria = acceptance_criteria
        if criteria is None:
            try:
                from chaosgen.evaluation.fallback_criteria import (
                    load_fallback_acceptance_criteria,
                )

                criteria = load_fallback_acceptance_criteria()
            except Exception as exc:
                self.logger.warning("CTK fallback criteria load failed: %s", exc)
                criteria = None
        # --- END MODIFICATION ---

        report = build_verdict_from_ctk_run(
            result,
            experiment_name=title,
            description=description,
            acceptance_criteria=criteria,
            prometheus_url=prom_url,
            poll_telemetry=not bool(result.get("dry_run")),
        )
        save_verdict_report(report)
        return report

    def claim_api_run(self) -> bool:
        """Under mutating_lock: claim exclusive execution slot (non-blocking)."""
        if self._run_in_progress:
            return False
        self._run_in_progress = True
        # the queue can be edited during a run, so the run keeps the operator who armed it
        self._run_audit = (self._audit_actor, self._audit_path_override)
        self._cancel_requested.clear()
        self._halt_actor = None
        return True

    def release_api_run(self) -> None:
        """Under mutating_lock: release exclusive execution slot."""
        self._run_audit = None
        self._run_in_progress = False

    def request_cancellation(self, actor: Optional[str] = None) -> Dict[str, Any]:
        """
        Thread-safe cancel accept — must not require mutating_lock.

        Sets cancel flag and aborts in-flight CTK subprocess if present.
        """
        if actor:
            self._halt_actor = actor
        self._cancel_requested.set()
        self._suite_abort = True
        outcome: Dict[str, Any] = {
            "cancel_requested": True,
            "ctk_aborted": False,
            "halt_actor": self._halt_actor,
        }
        mod = self.get_module("chaos-toolkit")
        if mod and (self._ctk_run_active or getattr(mod, "is_run_active", lambda: False)()):
            if hasattr(mod, "abort_run"):
                outcome["ctk_aborted"] = bool(mod.abort_run())
                self.logger.warning("HALT: CTK subprocess abort requested (pre-lock)")
        return outcome

    def cancellation_requested(self) -> bool:
        # MODIFIED: Test doubles and recovered legacy instances may be created
        # without __init__; absence of the flag means no cancellation request.
        flag = getattr(self, "_cancel_requested", None)
        return bool(flag is not None and flag.is_set())

    def halt_active_experiment(self) -> Dict[str, Any]:
        """
        HALT / ABORT: stop in-flight CTK ``chaos run`` then legacy rollback + inject-gc.

        Phase 1 — kill orchestrator subprocess (Popen tree).
        Phase 2 — state-machine rollback (manifests + inject-gc).

        Prefer request_cancellation() before acquiring mutating_lock so HALT is
        accepted while a long approve/run holds no lock during injection.
        """
        running = bool(getattr(self, "_run_in_progress", False)) or self.state != "idle"
        outcome = self.request_cancellation(actor=self._halt_actor)
        outcome["ctk_aborted"] = bool(outcome.get("ctk_aborted"))
        if not running:
            # nothing to stop: do not roll back or mark the last, finished run as halted
            outcome["stopped"] = False
            if self._halt_actor:
                self._audit_emit("halt", path_used="api_halt", run_id=None, outcome="aborted",
                                 notes=f"halt_actor={self._halt_actor}; nothing was running, so nothing was stopped")
            return outcome
        outcome["stopped"] = True

        self.last_outcome = "ABORTED"
        # MODIFIED: Stage 2c — clear Dashboard elapsed clock on HALT (do not wait for next run_id)
        self._active_run_started_at = None
        try:
            self.trigger_rollback()
        except Exception as exc:
            self.logger.warning("HALT rollback transition failed: %s", exc)

        if self._halt_actor:
            self._audit_emit(
                "halt",
                path_used="api_halt",
                notes=f"halt_actor={self._halt_actor}; cancel accepted",
                outcome="aborted",
            )
        return outcome

    def list_modules(self) -> List[str]:
        """
        List all available chaos modules.
        
        Returns:
            List of module names
        """
        return list(self.modules.keys())

    # --- START MODIFICATION ---
    # P1 audit trail (docs/audit-log-schema-proposal.md)
    # --- END MODIFICATION ---

    def set_audit_context(
        self,
        *,
        actor: Optional[str] = None,
        path_used: Optional[str] = None,
        audit_store=None,
    ) -> None:
        """
        Bind operator identity and entry path for audit emission.

        ``path_used`` set here overrides the path inferred from the entry point
        (used by ``chaosgen run --approve-all --force``, A4).
        """
        if actor is not None:
            self._audit_actor = actor.strip() or None
        if path_used is not None:
            self._audit_path_override = path_used or None
        if audit_store is not None:
            self.audit_store = audit_store

    def _get_audit_store(self):
        if self.audit_store is None:
            from chaosgen.storage.audit import AuditStore

            self.audit_store = AuditStore(history_store=self.history_store)
        return self.audit_store

    def _resolve_audit_actor(self) -> Optional[str]:
        """Configured operator only — never prompt or fabricate here (A8)."""
        if self._audit_actor:
            return self._audit_actor
        from chaosgen.storage.audit import AuditActorRequired, resolve_actor

        try:
            self._audit_actor = resolve_actor(settings=self._cg_settings)
        except AuditActorRequired:
            return None
        return self._audit_actor

    def _audit_emit(self, event_type: str, **fields: Any) -> None:
        """Best-effort audit emit; a broken audit path never blocks chaos flow."""
        run_audit = None
        if event_type in ("approved", "inject_started", "inject_finished", "rollback", "verdict"):
            run_audit = getattr(self, "_run_audit", None)
        actor = (run_audit and run_audit[0]) or self._resolve_audit_actor()
        if not actor:
            if not self._audit_warned:
                self._audit_warned = True
                self.logger.warning(
                    "Audit event %s not recorded: no operator_name configured "
                    "(set it via `chaosgen config set-operator <name>`)",
                    event_type,
                )
            return

        fields.setdefault("path_used", (run_audit and run_audit[1]) or self._audit_path_override or self._audit_path)
        fields.setdefault("run_id", self._run_id)
        if "experiment_name" not in fields and self.current_experiment is not None:
            fields["experiment_name"] = self.current_experiment.name
        try:
            self._get_audit_store().emit(
                event_type=event_type, actor=actor, **fields
            )
        except Exception as exc:
            self.logger.warning("Audit emit failed for %s: %s", event_type, exc)

    def _audit_target_context(self):
        """Resolve where an inject is aimed — evidence for A5."""
        from chaosgen.config.infra_id import resolve_infra_id_from_settings
        from chaosgen.storage.audit import TargetClusterContext

        inject = getattr(self._cg_settings, "inject", None) if self._cg_settings else None
        connect = getattr(self._cg_settings, "connect", None) if self._cg_settings else None
        hints = getattr(self._cg_settings, "hints", None) if self._cg_settings else None

        kube_context = (inject.context if inject else None) or (
            connect.kubernetes.context if connect else None
        )
        namespace = None
        if self.current_experiment is not None and self.current_experiment.target:
            namespace = self.current_experiment.target.namespace
        if not namespace and inject:
            namespace = inject.default_namespace
        docker_host = connect.docker.host if connect else None
        environment = getattr(hints, "environment", None) if hints else None
        environment_hint = (
            environment.value if hasattr(environment, "value") else environment
        )
        return TargetClusterContext(
            kube_context=kube_context,
            kube_namespace=namespace,
            docker_host=docker_host,
            environment_hint=environment_hint,
            infra_id=resolve_infra_id_from_settings(self._cg_settings),
        )

    def _audit_blast_radius_ref(self, *, validation_ok: bool):
        from chaosgen.storage.audit import BlastRadiusRef

        policy = getattr(self.blast_radius_controller, "policy", None)
        namespaces: List[str] = []
        if self.current_experiment is not None and self.current_experiment.target:
            ns = self.current_experiment.target.namespace
            if ns:
                namespaces.append(ns)
        return BlastRadiusRef(
            namespaces=namespaces,
            blocked_namespaces=list(getattr(policy, "blocked_namespaces", []) or []),
            validation_ok=validation_ok,
        )

    def execute_action(self, module_name: str, action: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """Direct execution of a module action (Legacy/Direct Mode)."""
        module = self.get_module(module_name)
        if not module:
            return {'success': False, 'error': f'Module not found: {module_name}'}

        # A7: direct module calls are the highest-risk hatch. Calls made from
        # inside _execute_injection already belong to the FSM inject chain.
        external = not self._injecting
        label = f"{module_name}.{action}"
        action_run_id = f"act-{uuid.uuid4().hex[:8]}" if external else None
        if external:
            self._audit_emit(
                "hatch_used",
                path_used="module_direct",
                notes=label,
                experiment_name=label,
                run_id=action_run_id,
            )
            self._audit_emit(
                "inject_started",
                path_used="module_direct",
                notes=label,
                experiment_name=label,
                run_id=action_run_id,
                target_cluster_context=self._audit_target_context(),
            )
        try:
            result = module.execute(action, params)
        except Exception as e:
            result = {'success': False, 'error': str(e)}
        if external:
            self._audit_emit(
                "inject_finished",
                path_used="module_direct",
                notes=label,
                experiment_name=label,
                run_id=action_run_id,
                outcome=self._outcome_from_result(result),
            )
        return result

    @staticmethod
    def _outcome_from_result(result: Dict[str, Any]) -> str:
        if result.get("aborted") or result.get("timeout"):
            return "aborted"
        if result.get("dry_run"):
            return "dry_run"
        return "success" if result.get("success") else "failure"

    # --- State Machine Callbacks ---

    def run_experiment(self, experiment: ChaosExperiment) -> Dict[str, Any]:
        """Entry point to run a full chaos experiment, on the system it is pinned to (see run_target)."""
        from chaosgen.config.run_target import RunTargetError

        pin = getattr(experiment, "pinned_infra_id", None)
        if getattr(self, "_suite_mode", False) or not pin:
            return self._run_experiment(experiment)
        try:
            with self.run_target(pin):
                return self._run_experiment(experiment)
        except RunTargetError as exc:
            return self._blocked_target(pin, exc, experiment.name)

    def _run_experiment(self, experiment: ChaosExperiment) -> Dict[str, Any]:
        self.current_experiment = experiment
        if not self._suite_mode:
            self.active_manifests = []
            self.suite_manifests = []
            self._run_id = str(uuid.uuid4())
            self._active_run_started_at = time.time()
            self.last_rollback_status = None
            self.last_outcome = None
            self.last_hypothesis_outcome = None
            self.last_recovery_status = None
        else:
            self.active_manifests = []
            self.last_outcome = None
        if not self._run_id:
            self._run_id = str(uuid.uuid4())
            self._active_run_started_at = time.time()
        self.logger.info("Starting experiment: %s (run_id=%s)", experiment.name, self._run_id)
        # A2: direct run is an intentional operator hatch (no AI HITL gate).
        self._audit_path = "operator_direct"
        self._audit_emit("hatch_used", path_used="operator_direct")
        # --- START MODIFICATION ---
        # A HALT can land between claiming the run slot and starting the state machine. The
        # machine is then in rollback (or the cancel flag is set) and start_experiment would raise
        # MachineError, which surfaced as an HTTP 500. Nothing was injected yet, so stop here.
        blocked = None
        if not self.cancellation_requested() and self.state == "idle":
            blocked = self._direct_run_block_reason(experiment)
        # checked after the gate: its cluster probes take seconds, and a HALT can land meanwhile
        if self.cancellation_requested() or self.state != "idle":
            self.last_outcome = "ABORTED"
            self._active_run_started_at = None
            self._audit_emit("inject_finished", path_used="operator_direct", outcome="aborted",
                             notes="halted before injection started")
            return {"ran": False, "outcome": "ABORTED", "experiment": experiment.name,
                    "halted_before_start": True}
        # --- END MODIFICATION ---
        claimed = False
        if blocked is None:
            claimed, blocked = self._claim_mesh_run()
        if blocked:
            self.last_outcome = "BLOCKED"
            self._active_run_started_at = None
            self.logger.warning("Direct run blocked: %s", blocked)
            self._audit_emit("inject_finished", path_used="operator_direct", outcome="blocked",
                             notes=f"blocked before injection: {blocked}")
            return {"ran": False, "outcome": "BLOCKED", "experiment": experiment.name, "reason": blocked}
        try:
            self.start_experiment()
        finally:
            if claimed:
                self._mesh_gate().release_run_claim()
        return {
            "ran": True,
            "outcome": self.last_outcome,
            "experiment": experiment.name,
            "reason": getattr(self, "_refusal_reason", None),
        }

    def _direct_run_block_reason(self, experiment: ChaosExperiment) -> Optional[str]:
        """The approval gates, plus a selector check because a direct caller writes the whole payload."""
        from chaosgen.config.infra_id import resolve_infra_id_from_settings
        from chaosgen.evaluation.target_contract import target_verification_problem
        from chaosgen.ucal.capability import annotate_experiments_readiness
        from chaosgen.ucal.workload_selector import is_workload_selector

        settings = self._cg_settings
        inject = getattr(settings, "inject", None)
        target = experiment.target
        # An empty namespace resolves differently in the gate, translator and manifest. Fix it before checking.
        target.namespace = target.namespace or getattr(inject, "default_namespace", None) or "default"

        label_key = getattr(inject, "label_key", None) or "app"
        if (target.selector and target.selector != {label_key: target.name}
                and not is_workload_selector(settings, target)):
            return (f"selector must be empty, exactly {label_key}={target.name}, "
                    f"or the live selector of workload {target.name!r}")

        if experiment.pinned_infra_id:
            active = resolve_infra_id_from_settings(settings)
            if experiment.pinned_infra_id != active:
                return f"infra_id pin mismatch: pinned to {experiment.pinned_infra_id!r}, active is {active!r}"

        if not experiment.steady_state_check and settings is not None:
            experiment.steady_state_check = settings.evaluation.criteria_for(
                namespace=target.namespace, name=target.name
            )
        annotate_experiments_readiness([experiment], settings=settings)
        if experiment.readiness_state != "ready":
            reasons = "; ".join(experiment.readiness_reasons) or "readiness not verified"
            return f"readiness_state={experiment.readiness_state!r}. {reasons}"
        problem = target_verification_problem(experiment.steady_state_check, target.name)
        if problem:
            return f"success check cannot verify the target: {problem}"
        return None

    def _mesh_gate(self) -> Any:
        """Lab Mesh session a run claims: the run target's cluster while one is bound, else the active lab's."""
        return getattr(self, "_run_mesh_session", None) or getattr(self, "_mesh_lab_session", None)

    @contextmanager
    def run_target(self, infra_id: Optional[str], *, wait_s: float = 5.0) -> Iterator[None]:
        """Run on the pinned system's cluster when it is not the active Connect profile.

        For the length of the block: settings view with that profile active (gate, probes, translator, inject
        module, steady state), its tunnel held open and its Kubernetes API routed through it, and its cluster's
        Lab Mesh session as the run claim. Restored afterwards, also on error. A pin equal to the active
        profile changes nothing. Raises RunTargetError when the target cannot be bound.
        """
        from chaosgen.config.run_target import RunTargetError

        lock = self.__dict__.setdefault("_target_lock", threading.RLock())  # objects built without __init__
        if not lock.acquire(timeout=wait_s):
            raise RunTargetError("another run or Check is using the run target; try again when it ends")
        try:
            with self._bound_target(infra_id):
                yield
        finally:
            lock.release()

    @contextmanager
    def _bound_target(self, infra_id: Optional[str]) -> Iterator[None]:
        from chaosgen.config.connect_routing import apply_connect_profile_to_orchestrator
        from chaosgen.config.infra_id import resolve_infra_id_from_settings
        from chaosgen.config.run_target import RunTargetError, settings_for_target, target_profile

        settings = getattr(self, "_cg_settings", None)
        if getattr(self, "_cg_settings_base", None) is not None:
            if resolve_infra_id_from_settings(settings) != infra_id:
                raise RunTargetError("another run target is bound; one run at a time")
            yield
            return
        if not infra_id or settings is None or resolve_infra_id_from_settings(settings) == infra_id:
            yield
            return
        if getattr(self, "_suite_mode", False):
            raise RunTargetError("a suite runs on the active Connect profile only")
        if self.state not in ("idle", "pending_approval"):
            raise RunTargetError(f"cannot switch the run target while the orchestrator is {self.state!r}")
        view = settings_for_target(settings, infra_id)
        profile = target_profile(view, infra_id)

        from chaosgen.lab.live_bind import profile_mesh_session

        session, assessment = profile_mesh_session(self, profile.profile_id)
        if session is None:
            raise RunTargetError("Lab Mesh of the target cluster is unavailable: "
                                 + "; ".join(assessment.reasons or ["binding incomplete"]))
        with ExitStack() as stack:
            route = None
            if profile.tunnel.enabled:
                from chaosgen.modules.profile_tunnel import TUNNELS, config_from_profile, kubeconfig_tls_name

                config = config_from_profile(profile.model_dump(mode="json"))
                stack.enter_context(TUNNELS.lease(config))  # no idle close in the middle of a run
                route = (config, TUNNELS.api_route(config, kubeconfig_tls_name(config.kubeconfig, config.context)))
            self._cg_settings_base = settings
            self._cg_settings = view
            self._run_mesh_session = session
            try:
                apply_connect_profile_to_orchestrator(self)
                if route is not None:
                    from chaosgen.modules.k8s_native import set_api_route

                    set_api_route(route[0].kubeconfig, route[0].context, route[1])  # this profile's tunnel, not a twin's
                self.logger.info("run target bound: %s", infra_id)
                yield
            finally:
                self._cg_settings = settings
                self._cg_settings_base = None
                self._run_mesh_session = None
                apply_connect_profile_to_orchestrator(self)
                self.logger.info("run target released: %s", infra_id)

    def _blocked_target(self, infra_id: Optional[str], exc: Exception, name: Optional[str]) -> Dict[str, Any]:
        reason = f"Run target {infra_id!r} unavailable: {exc}"
        self.logger.warning(reason)
        self._audit_emit("inject_finished", path_used=self._audit_path_override or "ai_hitl", outcome="blocked",
                         experiment_name=name, notes=reason)
        return {"ran": False, "outcome": "BLOCKED", "reason": reason}

    def _claim_mesh_run(self) -> tuple[bool, Optional[str]]:
        """Run claim against Prepare/End-lab, shared by approval and direct run: (claimed, block reason)."""
        mesh_gate = self._mesh_gate()
        try:
            from chaosgen.lab.mesh_session import MeshSessionStore, default_ledger_path

            if mesh_gate is None and default_ledger_path().is_file():
                rec = MeshSessionStore(default_ledger_path()).load()
                if rec is not None and rec.state in ("preparing", "tearing_down"):
                    return False, (
                        f"lab Mesh session state={rec.state!r}; wait for Prepare/End-lab to finish"
                    )
            elif mesh_gate is not None:
                if not mesh_gate.try_claim_run():
                    return False, (
                        "lab Mesh session refused run claim (preparing/tearing_down or active claim)"
                    )
                return True, None
        except Exception as exc:
            self.logger.debug("mesh session gate skipped: %s", exc)
        return False, None

    def run_experiment_suite(
        self,
        experiments: List[ChaosExperiment],
        *,
        delay_seconds: float = 0.0,
    ) -> Dict[str, Any]:
        """
        Phase B — cascading multi-service blast.

        Runs experiments sequentially under one run_id. Defers CR cleanup until
        suite end (or HALT). Caps length via safety.max_services_per_suite.
        """
        if not experiments:
            raise ValueError("experiment suite is empty")

        max_n = 3
        if self._cg_settings and self._cg_settings.safety:
            max_n = int(self._cg_settings.safety.max_services_per_suite)
        if len(experiments) > max_n:
            raise ValueError(
                f"suite size {len(experiments)} exceeds max_services_per_suite={max_n}"
            )

        self._suite_mode = True
        self._suite_abort = False
        self.suite_manifests = []
        self.suite_results = []
        self.active_manifests = []
        self._run_id = str(uuid.uuid4())
        self._active_run_started_at = time.time()
        self.last_rollback_status = None
        self.last_outcome = None
        self.last_hypothesis_outcome = None
        self.last_recovery_status = None

        self.logger.info(
            "Starting experiment suite: %d target(s), run_id=%s, delay=%ss",
            len(experiments),
            self._run_id,
            delay_seconds,
        )
        self._audit_path = "operator_direct"
        self._audit_emit(
            "hatch_used",
            path_used="operator_direct",
            experiment_name=experiments[0].name,
            notes=f"suite entry: {len(experiments)} target(s)",
        )

        try:
            for i, exp in enumerate(experiments):
                if self._suite_abort:
                    self.logger.warning("Suite aborted before remaining targets")
                    self.last_outcome = "ABORTED"
                    break
                if i > 0 and delay_seconds > 0:
                    # MODIFIED: interruptible suite pause (HALT sets _suite_abort / cancel)
                    deadline = time.time() + float(delay_seconds)
                    while time.time() < deadline:
                        if self._suite_abort or self.cancellation_requested():
                            break
                        time.sleep(min(0.2, max(0.0, deadline - time.time())))
                if self._suite_abort or self.cancellation_requested():
                    self.logger.warning("Suite aborted before remaining targets")
                    self.last_outcome = "ABORTED"
                    break
                try:
                    self.run_experiment(exp)
                    self.suite_results.append(
                        {
                            "name": exp.name,
                            "target": exp.target.name,
                            "outcome": self.last_outcome or "PASS",
                        }
                    )
                    if self.last_outcome in ("INCONCLUSIVE", "ABANDONED", "BLOCKED"):
                        self._suite_abort = True
                        break
                    if self.state not in ("idle",):
                        # Unexpected stuck state — abort suite
                        self._suite_abort = True
                        self.last_outcome = "ERROR"
                        break
                except Exception as exc:
                    self.logger.error("Suite member failed: %s", exc)
                    self.suite_results.append(
                        {
                            "name": exp.name,
                            "target": exp.target.name,
                            "outcome": "ERROR",
                            "error": str(exc),
                        }
                    )
                    self._suite_abort = True
                    self.last_outcome = "ERROR"
                    break
        finally:
            # Shared rollback for all suite CRs
            self.active_manifests = list(self.suite_manifests) + list(self.active_manifests)
            self.suite_manifests = []
            self._suite_mode = False
            if self.active_manifests:
                status = self._rollback_manifests(best_effort=False)
                if status != "pass" and self.last_outcome not in (
                    "INCONCLUSIVE",
                    "ABANDONED",
                    "FAIL",
                ):
                    # MODIFIED: suite cleanup uncertainty cannot yield success.
                    self.last_outcome = "INCONCLUSIVE"
            self._suite_abort = False

        return {
            "run_id": self._run_id,
            "outcome": self.last_outcome or "PASS",
            "rollback": self.last_rollback_status,
            "results": list(self.suite_results),
        }

    def _default_steady_state(self) -> Dict[str, Any]:
        """Prom-based default when form does not hardcode localhost health."""
        from chaosgen.config.settings import load_settings
        from chaosgen.config.telemetry_endpoints import resolve_prometheus_url

        # --- START MODIFICATION ---
        # Prefer the orchestrator-bound settings (_cg_settings), refreshed by
        # reload_cg_settings after Settings Save. Do NOT call bare load_settings()
        # first — that reads APPDATA and ignores config_path / mid-session reload.
        settings = self._cg_settings
        if settings is None:
            try:
                settings = load_settings(getattr(self, "_settings_path", None))
            except Exception:
                settings = None
        try:
            prom_url = resolve_prometheus_url(settings)
        except Exception:
            prom_url = None
        # --- END MODIFICATION ---
        if not prom_url:
            return {}
        return {
            "prometheus": {
                "url": prom_url.rstrip("/"),
                "query": 'up{job=~".+"}',
            }
        }

    def _run_prometheus(self) -> tuple:
        """(URL, session or None) of the Prometheus that judges this run: the run profile's, with its login and CA."""
        from chaosgen.ingestion.profile_session import execution_prometheus

        return execution_prometheus(self._cg_settings)

    def _abort_read(self) -> Dict[str, Any]:
        """AbortGuard reader through the run profile's login and CA; none (the default reader) when it needs none.

        A login that is not saved reads no data, which the guard counts as breached.
        """
        from chaosgen.evaluation.expectation_verdict import ExpectationVerdictEngine

        try:
            _, session = self._run_prometheus()
        except ValueError:
            return {"read": lambda url, query: None}
        return {"read": ExpectationVerdictEngine(session=session)._query_prometheus_scalar} if session else {}

    def _abort_steady_state(self) -> None:
        """Refused before inject (nothing injected): release anti-reapprove token so HITL re-review works."""
        # --- START MODIFICATION ---
        if self.current_experiment is not None:
            self._consumed_approvals.discard(self.current_experiment.name)
        self.check_failed()
        # --- END MODIFICATION ---

    def _run_steady_state_check(self):
        """Verify system health before starting."""
        # --- START MODIFICATION ---
        # entered_inject: unexpected exceptions before check_passed must not stick
        # a name in _consumed_approvals forever (residual gap closed in Phase 1 plan).
        entered_inject = False
        self._abort_reason = None
        self._refusal_reason = None
        self._inject_started_at = None
        try:
            self.logger.info("Running steady-state check...")
            success = True
            check = self.current_experiment.steady_state_check
            if check is None:
                check = self._default_steady_state()
                self.current_experiment.steady_state_check = check or None

            try:
                # MODIFIED: inject-time blast-radius gate (G2) — also re-checked in _execute_injection
                self.blast_radius_controller.validate_experiment(self.current_experiment)
            except ValueError as e:
                self.logger.error("Safety Policy Violation: %s", e)
                self.last_outcome = "BLOCKED"
                self._refusal_reason = f"blast radius refused, nothing injected: {e}"
                self._abort_steady_state()
                return

            # Pod count vs blast radius (when kubectl-chaos available)
            kube = self.get_module("kubectl-chaos")
            if kube and self.current_experiment.target:
                label_key = "app"
                if self._cg_settings and self._cg_settings.inject:
                    label_key = self._cg_settings.inject.label_key
                selector = self.current_experiment.target.selector or {
                    label_key: self.current_experiment.target.name
                }
                counted = kube.execute(
                    "count_pods_for_selector",
                    {
                        "namespace": self.current_experiment.target.namespace
                        or (self._cg_settings.inject.default_namespace if self._cg_settings else "default"),
                        "label_selector": selector,
                    },
                )
                if counted.get("success") and self._cg_settings:
                    count = int(counted.get("count") or 0)
                    # Soft guard: absolute pod count vs max_affected_nodes * 5 heuristic
                    max_pods = max(1, self._cg_settings.safety.max_affected_nodes * 5)
                    if count > max_pods:
                        self.logger.error(
                            "Blast radius: %d pods match selector (cap ~%d)", count, max_pods
                        )
                        self.last_outcome = "BLOCKED"
                        self._refusal_reason = (f"blast radius refused, nothing injected: {count} pods match the "
                                                f"selector (cap {max_pods})")
                        self._abort_steady_state()
                        return

            if check:
                success = self.validator.validate(check)
                # validator.validate only knows http_health and prometheus, and passes anything else
                if success and check.get("expectations"):
                    success = self._baseline_expectations_hold(check)
                if success and check.get("abort_if") is not None:
                    success = self._abort_condition_is_clear(check["abort_if"])

            if success and self._parallel_peers:
                success = self._peers_ready()

            if self._run_aborted():
                # HALT landed during the baseline. Nothing was injected.
                self.last_outcome = "ABORTED"
                if self.state == "steady_state_check":
                    self._abort_steady_state()
                return

            # G3: always arm Dead Man's Switch before inject when steady-state path succeeds
            if success:
                self._start_dead_mans_switch()
                self.logger.info("Steady-state check passed.")
                entered_inject = True
                self.check_passed()
            else:
                self.logger.error("Steady-state check failed. Aborting.")
                self.last_outcome = "INCONCLUSIVE"  # nothing was injected, so the claim was not tested
                self._refusal_reason = getattr(self, "_refusal_reason", None) or \
                    "the steady state did not hold before injection, so nothing was injected"
                self._abort_steady_state()
        except Exception:
            if not entered_inject and self.current_experiment is not None:
                self._consumed_approvals.discard(self.current_experiment.name)
                self._save_queue()
            raise
        # --- END MODIFICATION ---

    def _peers_ready(self) -> bool:
        """The baseline of every parallel step must hold before anything is injected."""
        for peer in self._parallel_peers:
            try:
                self.blast_radius_controller.validate_experiment(peer)
            except ValueError as e:
                self.logger.error("Safety Policy Violation (parallel step %s): %s", peer.name, e)
                return False
            check = peer.steady_state_check or {}
            if not check or not self.validator.validate(check):
                self.logger.error("Parallel step %s: steady state does not hold", peer.name)
                return False
            if check.get("expectations") and not self._baseline_expectations_hold(check):
                return False
            if check.get("abort_if") is not None and not self._abort_condition_is_clear(check["abort_if"]):
                return False
        return True

    def _abort_condition_is_clear(self, spec: Any) -> bool:
        from chaosgen.safety.abort_guard import AbortGuard, abort_if_errors

        errors = abort_if_errors(spec)
        if errors:
            self.logger.error("Invalid abort_if, nothing injected: %s", "; ".join(errors))
            self._refusal_reason = f"invalid abort rule, nothing injected: {'; '.join(errors)}"
            return False
        guard = AbortGuard(spec, **self._abort_read())
        if guard.breached():
            self.logger.error("Abort condition already met, nothing injected: %s", guard.reason)
            self._refusal_reason = f"the abort rule was already met before injection, nothing injected: {guard.reason}"
            return False
        return True

    def _automatic_abort(self, reason: str) -> None:
        if self.state not in ("steady_state_check", "injecting", "verifying"):
            return
        self._abort_reason = reason
        self.last_outcome = "ABORTED"
        self._audit_emit("halt", outcome="aborted", notes=f"automatic abort: {reason}")
        self.trigger_rollback()

    def _baseline_expectations_hold(self, check: Dict[str, Any]) -> bool:
        from chaosgen.advisor.catalog_promoter import evaluate_acceptance_detailed
        try:
            url, session = self._run_prometheus()
        except ValueError as exc:
            self.logger.error("Baseline cannot be measured, nothing injected: %s", exc)
            self._refusal_reason = f"the steady state could not be measured before injection, nothing injected: {exc}"
            return False
        report = evaluate_acceptance_detailed(check, poll=False, prometheus_url=url, session=session)
        if report.verdict.value == "fail":
            self.logger.error("Baseline does not hold, nothing injected: %s", report.rationale)
            self._refusal_reason = f"the steady state did not hold before injection, nothing injected: {report.rationale}"
            return False
        if report.verdict.value == "inconclusive":
            self.logger.error("Baseline cannot be measured, nothing injected: %s", report.rationale)
            self._refusal_reason = ("the steady state could not be measured before injection, nothing injected: "
                                    f"{report.rationale}")
            return False
        return True

    def _start_dead_mans_switch(self):
        # --- START MODIFICATION ---
        # G3: fall back to default Prom check when experiment has none
        if not self.current_experiment:
            return
        check = self.current_experiment.steady_state_check
        if not check:
            check = self._default_steady_state()
            if check:
                self.current_experiment.steady_state_check = check
        if not check:
            self.logger.warning(
                "Dead man's switch not started: no steady-state check available"
            )
            return
        from chaosgen.safety.abort_guard import AbortGuard, excluding_stage_targets

        watched = [(None, check)] + [(peer.name, peer.steady_state_check or {}) for peer in self._parallel_peers]
        stage = [step.target.name for step in [self.current_experiment, *self._parallel_peers]]
        guards = [(name, spec, AbortGuard(excluding_stage_targets(spec["abort_if"], stage), **self._abort_read())
                   if spec.get("abort_if") is not None else None)
                  for name, spec in watched]
        reason = ["safety check failed"]

        def healthy() -> bool:
            for name, spec, guard in guards:
                if not self.validator.validate(spec):
                    reason[0] = f"safety check failed{f' for {name}' if name else ''}"
                    return False
                if guard is not None and guard.tripped():
                    reason[0] = guard.reason + (f" ({name})" if name else "")
                    return False
            return True

        self.dead_mans_switch = DeadMansSwitch(
            check_fn=healthy,
            trigger_fn=lambda: self._automatic_abort(reason[0]),
            interval=5,
        )
        self.dead_mans_switch.start()
        # --- END MODIFICATION ---

    def _record_run_verbose(self, result: Dict[str, Any]) -> None:
        """MS-Q2: stash CTK stdio/journal for the active-run log pane."""
        if not isinstance(result, dict):
            return
        self._last_run_verbose = {
            "run_id": self._run_id,
            "journal_path": result.get("journal_path"),
            "stdout": (result.get("stdout") or "")[-12000:],
            "stderr": (result.get("stderr") or "")[-8000:],
        }

    def _cleanup_safety(self):
        if self.dead_mans_switch:
            self.dead_mans_switch.stop()
            self.dead_mans_switch = None

    def _requeue_pending_after_run(self) -> None:
        """
        HITL queue may still hold unapproved scenarios after one run ends in idle.

        Without this, a second Approve raises MachineError:
        can't trigger event approve_experiment from state idle.
        """
        # MODIFIED: Stage 2c — idle entry clears Dashboard elapsed clock
        self._active_run_started_at = None
        # --- START MODIFICATION ---
        with self._queue_lock:
            waiting = self._awaiting_approval()
            if self.pending_experiments and not waiting:
                # cleared only when all have run, so a stale index can never select a different experiment
                self.pending_experiments = []
                self._experiment_db_ids = {}
            self._save_queue()
        if waiting and self.state == "idle":
            remaining = len(waiting)
            self.logger.info(
                "Returning to pending_approval (%d experiment(s) still queued).",
                remaining,
            )
            # A1: re-enter queue must leave an audit `queued` row so multi-Approve
            # in one session is not a silent FSM hop without evidence.
            self._audit_path = "ai_hitl"
            self._audit_emit(
                "queued",
                path_used=self._audit_path_override or "ai_hitl",
                experiment_name=waiting[0].name,
                notes=(
                    f"requeue after prior run; {remaining} experiment(s) "
                    "still awaiting approval"
                ),
                run_id=None,
            )
            self.submit_for_approval()
        # --- END MODIFICATION ---

    def _cleanup_and_requeue_pending(self) -> None:
        self._cleanup_safety()
        # MODIFIED: Stage 2c — clear elapsed clock when run fully ends (idle path)
        self._active_run_started_at = None
        self._requeue_pending_after_run()

    # --- START MODIFICATION ---
    # CR creation is only intent; report success after Chaos Mesh confirms effect.
    def _await_chaos_injected(self, item: Dict[str, Any], *, timeout_s: float = 15.0) -> Dict[str, Any]:
        kube = self.get_module("kubectl-chaos")
        if kube is None:
            return {"success": False, "error": "kubectl-chaos module unavailable"}
        try:
            native = getattr(kube, "_native", None) or kube._native_backend()
        except Exception as exc:
            return {"success": False, "error": f"Chaos Mesh status probe unavailable: {exc}"}
        deadline = time.monotonic() + timeout_s
        last_error = "Chaos Mesh did not confirm AllInjected"
        while time.monotonic() < deadline:
            try:
                obj = native.get_chaos_object(
                    str(item["kind"]), str(item["name"]), str(item["namespace"])
                )
            except Exception as exc:
                return {"success": False, "error": f"Chaos Mesh status GET failed: {exc}"}
            if obj is None:
                return {"success": False, "error": "Chaos Mesh CR disappeared before injection"}
            meta = obj.get("metadata") or {}
            if str(meta.get("uid") or "") != str(item.get("uid") or ""):
                return {"success": False, "error": "Chaos Mesh CR UID changed during injection"}
            if not native.ownership_matches(obj, run_id=item.get("run_id")):
                return {"success": False, "error": "Chaos Mesh CR ownership changed during injection"}
            status = obj.get("status") or {}
            conditions = {c.get("type"): c.get("status") for c in status.get("conditions") or []}
            records = (status.get("experiment") or {}).get("containerRecords") or []
            if conditions.get("AllInjected") == "True" and records and all(
                int(rec.get("injectedCount") or 0) > 0 for rec in records
            ):
                pods = sorted({"/".join(str(rec.get("id") or "").split("/")[:2]) for rec in records} - {""})
                return {"success": True, "injected_records": len(records), "injected_pods": pods}
            for rec in records:
                for event in rec.get("events") or []:
                    if event.get("operation") == "Apply" and event.get("type") == "Failed":
                        last_error = str(event.get("message") or "Chaos Mesh Apply failed")
            if meta.get("deletionTimestamp") or (status.get("experiment") or {}).get("desiredPhase") == "Stop":
                return {"success": False, "error": last_error}
            time.sleep(min(0.5, max(0.0, deadline - time.monotonic())))
        return {"success": False, "timeout": True, "error": last_error}
    # --- END MODIFICATION ---

    def _execute_injection(self):
        """Translate faults → ActionPlans → kubectl apply / delete_pod."""
        self.logger.info("Injecting faults...")
        # --- START MODIFICATION ---
        # G2: honor cancel accepted outside mutating_lock before more inject work
        if self.cancellation_requested():
            self.logger.warning("Injection skipped: cancellation already requested")
            self.last_outcome = "ABORTED"
            self.trigger_rollback()
            return
        # --- END MODIFICATION ---
        # --- START MODIFICATION ---
        # G2: defense-in-depth — re-validate blast radius immediately before inject
        try:
            if self.current_experiment is not None:
                self.blast_radius_controller.validate_experiment(self.current_experiment)
            for peer in self._parallel_peers:
                self.blast_radius_controller.validate_experiment(peer)
        except ValueError as e:
            self.logger.error("Safety Policy Violation at inject: %s", e)
            self.last_outcome = "BLOCKED"
            self._refusal_reason = f"blast radius refused at inject, nothing injected: {e}"
            self._audit_emit(
                "inject_started",
                outcome="blocked",
                blast_radius_ref=self._audit_blast_radius_ref(validation_ok=False),
                notes=f"blocked: blast radius violation ({e})",
            )
            self.trigger_rollback()
            return
        # --- END MODIFICATION ---

        # --- START MODIFICATION ---
        # A5: an inject we cannot attribute to a target scope is rejected —
        # "not prod" must be provable, not assumed.
        context = self._audit_target_context()
        if not context.is_resolvable():
            self.logger.error(
                "Inject rejected: target cluster context unresolvable "
                "(no kube context/namespace, docker host, or environment hint)"
            )
            self.last_outcome = "BLOCKED"
            self._refusal_reason = "the target cluster context could not be resolved, nothing injected"
            self._audit_emit(
                "inject_started",
                outcome="blocked",
                target_cluster_context=context,
                notes="blocked: unresolvable target_cluster_context (A5)",
            )
            self.trigger_rollback()
            return
        # --- END MODIFICATION ---

        # --- START MODIFICATION ---
        # Soft Settings Save may leave kubeconfig empty/missing — fail loudly
        # here (not silent ambient kubectl / opaque exception).
        kube = self.get_module("kubectl-chaos")
        if kube is not None:
            kube_path = getattr(kube, "kubeconfig", None)
            if kube_path and not Path(kube_path).is_file():
                msg = (
                    f"Cannot inject: kubeconfig not found at {kube_path}. "
                    "Set Connect → Kubernetes kubeconfig in Settings and Save."
                )
                self.logger.error(msg)
                self.last_outcome = "BLOCKED"
                self._refusal_reason = msg
                self._audit_emit(
                    "inject_started",
                    outcome="blocked",
                    notes=f"blocked: {msg}",
                )
                self.trigger_rollback()
                return
            if not kube_path:
                default_kube = Path.home() / ".kube" / "config"
                env_kube = os.environ.get("KUBECONFIG")
                has_default = bool(env_kube) or default_kube.is_file()
                if not has_default:
                    msg = (
                        "Cannot inject: no kubeconfig configured and no default "
                        "~/.kube/config (or KUBECONFIG) on this machine. "
                        "Set Connect → Kubernetes kubeconfig in Settings and Save."
                    )
                    self.logger.error(msg)
                    self.last_outcome = "BLOCKED"
                    self._refusal_reason = msg
                    self._audit_emit(
                        "inject_started",
                        outcome="blocked",
                        notes=f"blocked: {msg}",
                    )
                    self.trigger_rollback()
                    return
        # --- END MODIFICATION ---

        inject = self._cg_settings.inject if self._cg_settings else None
        self._audit_emit(
            "inject_started",
            target_cluster_context=context,
            blast_radius_ref=self._audit_blast_radius_ref(validation_ok=True),
            notes=(f"parallel with {', '.join(p.name for p in self._parallel_peers)}" if self._parallel_peers else None),
        )
        self._injecting = True
        self._inject_started_at = time.time()
        finished_emitted = False
        planning = True  # every step is planned before the first action: a planning error injected nothing
        self._confirmed_pods: Dict[str, List[str]] = {}  # per step: the pods Chaos Mesh confirmed it injected
        self._containers_before: Dict[str, Dict[str, Any]] = {}  # per step: those pods' containers at injection
        self._inject_failure: Optional[Dict[str, str]] = None  # which step failed to inject, and why
        try:
            steps = [self.current_experiment] + list(self._parallel_peers)
            self._run_steps = list(steps)  # kept after the run, so its log still names every parallel step
            planned = [(exp, plan) for exp in steps for plan in self.translator.translate(exp)]
            planning = False
            self.active_plans = [plan for _, plan in planned]
            writer = None

            writer_box: List[Any] = []
            for exp, plan in planned:
                if self._run_aborted():
                    self._finish_aborted(context)
                    return
                result, declared = self._apply_plan(exp, plan, inject, writer_box,
                                                    suffix=str(int(plan.params.get("fault_index", 0))))
                if self._run_aborted():
                    self._finish_aborted(context)
                    return
                if not result.get("success", False):
                    self._fail_injection(exp, plan, result, declared, context)
                    return

            # Honor longest fault duration (self-expiring CRs also tick on cluster)
            max_wait = 0
            for fault in [f for exp in steps for f in exp.faults]:
                from chaosgen.advisor.manifest_writer import _parse_duration_seconds

                max_wait = max(max_wait, _parse_duration_seconds(fault.duration or "30s"))
            # Cap sleep for responsiveness; CR duration still applies in-cluster
            wait_s = min(max_wait, 120)
            # A kill is one-shot in Chaos Mesh. With repeat_every, ChaosGen applies a fresh one-shot kill
            # every N seconds of the window itself: if ChaosGen stops, the kills stop (fail-safe), unlike a
            # Chaos Mesh Schedule, which has no end time and keeps killing until something deletes it.
            repeats = [{"exp": exp, "plan": plan, "every": _parse_duration_seconds_safe(fault.repeat_every), "n": 1}
                       for exp, plan in planned
                       for fault in [exp.faults[int(plan.params.get("fault_index", 0))]]
                       # the same limits as Check, for runs that never went through it (direct, Advanced JSON)
                       if getattr(fault, "repeat_every", None)
                       and fault.fault_type in (FaultType.PROCESS_KILL, FaultType.CONTAINER_KILL)
                       and (_parse_duration_seconds_safe(fault.repeat_every) or 0) >= 5]
            self._kill_counts = {row["exp"].name: 1 for row in repeats}
            if wait_s > 0 and not (inject and inject.dry_run):
                self.logger.info("Waiting %ss for chaos window...", wait_s)
                begun = time.monotonic()
                deadline = begun + wait_s
                while not self._run_aborted():
                    now = time.monotonic()
                    remaining = deadline - now
                    if remaining <= 0:
                        break
                    for row in repeats:
                        if row["every"] and now - begun >= row["n"] * row["every"] and remaining > 1:
                            result, declared = self._apply_plan(row["exp"], row["plan"], inject, writer_box,
                                                                suffix=f"{int(row['plan'].params.get('fault_index', 0))}r{row['n']}")
                            if self._run_aborted():
                                break
                            if not result.get("success", False):
                                self._fail_injection(row["exp"], row["plan"], result, declared, context,
                                                     repeat=row["n"] + 1)
                                return
                            row["n"] += 1
                            self._kill_counts[row["exp"].name] = row["n"]
                    time.sleep(min(0.2, max(0.0, deadline - time.monotonic())))
            if self._run_aborted():
                self._finish_aborted(context)
                return

            self._injecting = False
            self._audit_emit(
                "inject_finished",
                target_cluster_context=context,
                outcome="dry_run" if (inject and inject.dry_run) else "success",
                notes=("; ".join(f"{name}: {count} kill(s)" for name, count in self._kill_counts.items())
                       if self._kill_counts else None),
            )
            finished_emitted = True
            self.injection_complete()

        except Exception as e:
            self.logger.error("Injection error: %s", e)
            self.last_outcome = "BLOCKED" if planning else "ERROR"
            if not planning:
                self._inject_failure = {"run_id": self._run_id, "step": "", "error": _clip(str(e))}
            self._injecting = False
            # Verification runs inside injection_complete(); do not emit a
            # second terminal row if the inject itself already finished.
            if not finished_emitted:
                self._audit_emit(
                    "inject_finished",
                    target_cluster_context=context,
                    outcome="failure",
                    notes=f"{'nothing injected, planning refused' if planning else 'injection error'}: {e}",
                )
            self.trigger_rollback()
        finally:
            self._injecting = False

    def _apply_plan(self, exp: ChaosExperiment, plan: Any, inject: Any, writer_box: List[Any],
                    *, suffix: str) -> tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
        """Apply one planned action: write and declare the manifest, apply it, track it only once its
        ownership is verified, and wait for Chaos Mesh to confirm the injection on a container."""
        params = dict(plan.params)
        if plan.tool_name == "kubectl-chaos" and plan.action == "apply_manifest":
            from chaosgen.advisor.manifest_writer import ManifestWriter

            if not writer_box:
                writer_box.append(ManifestWriter())
            writer = writer_box[0]
            fault = exp.faults[int(params.get("fault_index", 0))]
            path = writer.write_chaosmesh_fault(
                exp,
                fault,
                run_id=self._run_id,
                label_key=(inject.label_key if inject else "app"),
                managed_by=(inject.managed_by_label if inject else "chaosgen"),
                ephemeral=(inject.ephemeral_label if inject else "true"),
                prefer_self_expiring=(inject.prefer_self_expiring_chaos if inject else True),
                suffix=suffix,
            )
            import yaml as _yaml

            from chaosgen.modules.k8s_native import normalize_chaos_kind

            doc = _yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            meta = doc.get("metadata") or {}
            # Lab Mesh PR1: pre-declare identity; track only after apply+ownership.
            raw_kind = str(doc.get("kind") or writer.chaos_kind_for(fault))
            kind = normalize_chaos_kind(raw_kind) or raw_kind
            declared = {
                "path": str(path),
                "api_version": str(doc.get("apiVersion") or "chaos-mesh.org/v1alpha1"),
                "kind": kind,
                "name": meta.get("name") or path.stem,
                "namespace": meta.get("namespace") or params.get("namespace") or "default",
                "fault_type": fault.fault_type.value,
                "run_id": self._run_id,
                "ownership": "declared",
            }
            params["manifest_path"] = str(path)
            params["run_id"] = self._run_id
            params["_declared_manifest"] = declared
            self.manifest_intents.append(dict(declared))

        self.logger.info("Executing: %s -> %s", plan.tool_name, plan.action)
        result = self.execute_action(plan.tool_name, plan.action, params)
        # MS-Q2: keep CTK verbose when inject path uses chaos-toolkit.
        if plan.tool_name == "chaos-toolkit" and isinstance(result, dict):
            self._record_run_verbose(result)
        # Lab Mesh PR1b: register owned CR only after ownership verified.
        declared = params.get("_declared_manifest")
        if declared and plan.tool_name == "kubectl-chaos" and plan.action == "apply_manifest":
            tracked = self._resolve_manifest_tracking(declared, result)
            self._update_manifest_intent(declared, tracked, result)
            if tracked and tracked.get("ownership") in ("apply_verified", "probe_owned"):
                self.active_manifests.append(tracked)
                # A successful API apply cannot stand in for a confirmed Chaos Mesh fault on the selected container.
                if result.get("success") and not (inject and inject.dry_run):
                    result = self._await_chaos_injected(tracked)
                    if result.get("success"):
                        self._confirmed_pods.setdefault(exp.name, []).extend(result.get("injected_pods") or [])
                        self._snapshot_containers(exp)
            elif result.get("success") and not (inject and inject.dry_run):
                result = {"success": False, "error": "Chaos Mesh CR ownership or UID could not be verified"}
        return result, declared

    def _fail_injection(self, exp: ChaosExperiment, plan: Any, result: Dict[str, Any],
                        declared: Optional[Dict[str, Any]], context: Any, *, repeat: Optional[int] = None) -> None:
        """A step that did not take effect: record why, audit it and roll everything back."""
        self.logger.error("Injection failed: %s", result)
        # P0: zero-pod / missing target is a false resilience claim if collapsed into PASS.
        err = str(result.get("error") or "").lower()
        if result.get("no_target") or "nothing injected" in err:
            self.last_outcome = "NO_TARGET"
        elif result.get("timeout") or "timeout" in err:
            self.last_outcome = "INCONCLUSIVE"
        else:
            # the fault never took effect, so nothing about the claim was measured
            self.last_outcome = "ERROR"
        reason = _failure_text(result)
        if repeat:
            reason = f"repeat kill {repeat} failed: {reason}"
        self._inject_failure = {"run_id": self._run_id, "step": exp.name, "error": reason}
        self._injecting = False
        self._audit_emit(
            "inject_finished",
            target_cluster_context=context,
            outcome="aborted" if self.last_outcome == "INCONCLUSIVE" else "failure",
            notes=(f"{exp.name}: {plan.tool_name}.{plan.action} failed"
                   + (f"; tracking={declared.get('ownership')}" if declared else "")
                   + f"; error: {reason}"),
        )
        self.trigger_rollback()

    def _run_verification(self):
        """Verify expectations after chaos — operational verdict (P0-B)."""
        self.logger.info("Verifying system against expectations...")

        criteria = self.current_experiment.steady_state_check or {}
        report = None
        # --- START MODIFICATION ---
        # An empty check or the global operator liveness probe is not evidence
        # for a target-specific resilience claim. Keep hypothesis and cleanup
        # outcomes separate until both have been evaluated.
        prom_query = str((criteria.get("prometheus") or {}).get("query") or "")
        weak_default = (
            prom_query.replace(" ", "") == 'up{job=~".+"}'
            and not criteria.get("expectations")
            and not criteria.get("http_health")
        )
        meaningful_criteria = bool(criteria) and not weak_default
        self.last_hypothesis_outcome = None
        self.last_recovery_status = None
        injected_at = getattr(self, "_inject_started_at", None)
        timing = {"since": injected_at} if injected_at is not None else {}
        timing["should_stop"] = self._run_aborted  # rollback's own recovery check is never stopped
        # Each check waits for a Prometheus sample newer than its own start (30 s scrapes), so a parallel
        # stage measures its steps at the same time instead of one after another.
        pool = ThreadPoolExecutor(max_workers=len(self._parallel_peers),
                                  thread_name_prefix="peer-verify") if self._parallel_peers else None
        judging = [pool.submit(self._judge_peer, peer, timing) for peer in self._parallel_peers] if pool else []

        if meaningful_criteria:
            from chaosgen.advisor.catalog_promoter import evaluate_acceptance_detailed
            try:
                prom_url, prom_session = self._run_prometheus()
            except Exception as exc:
                self.logger.error("Run Prometheus unavailable for verification: %s", exc)
                prom_url, prom_session = None, None

            try:
                report = evaluate_acceptance_detailed(
                    criteria,
                    experiment_name=self.current_experiment.name,
                    poll=True,
                    prometheus_url=prom_url,
                    session=prom_session,
                    **timing,
                )
                if self._run_aborted():
                    self._finish_aborted(self._audit_target_context(), during="verification")
                    return
                self.last_verdict_report = report
                self.last_hypothesis_outcome = report.verdict.value.upper()
                self.last_outcome = self.last_hypothesis_outcome
                if report.verdict.value == "pass":
                    self.logger.info("Verification PASS: %s", report.rationale)
                elif report.verdict.value == "inconclusive":
                    self.logger.warning("Verification INCONCLUSIVE: %s", report.rationale)
                else:
                    self.logger.warning("Verification FAIL: %s", report.rationale)
            except Exception as exc:
                self.logger.error(
                    "Verification inconclusive (telemetry unreachable): %s", exc
                )
                self.last_outcome = "INCONCLUSIVE"
                self.last_verdict_report = None

        else:
            self.last_verdict_report = None
            self.last_outcome = "INCONCLUSIVE"
            self.logger.warning("Target-specific verification criteria unavailable; outcome INCONCLUSIVE")

        if self._run_aborted():
            self._finish_aborted(self._audit_target_context(), during="verification")
            return
        peers = [future.result() for future in judging]
        if self._run_aborted():
            self._finish_aborted(self._audit_target_context(), during="verification")
            return
        # Cleanup is part of the run result. A successful measurement cannot
        # override an unverified or failed cleanup.
        cleanup = "deferred"
        if self._suite_mode:
            # Defer delete until suite end so cascading faults stay active
            self.suite_manifests.extend(self.active_manifests)
            self.active_manifests = []
            self.last_recovery_status = "deferred"
        else:
            cleanup = self._rollback_manifests(best_effort=True)
        # each step's own recovery and effect, measured while the main step's recovery is measured
        finishing = ([pool.submit(self._finish_peer, row, injected_at, timing, cleanup) for row in peers]
                     if pool and injected_at is not None and not self._run_aborted() else [])
        if not self._suite_mode:
            if cleanup != "pass":
                self.last_recovery_status = "inconclusive"
                self.last_outcome = "INCONCLUSIVE"
            elif meaningful_criteria and report is not None:
                try:
                    recovery = evaluate_acceptance_detailed(
                        criteria,
                        experiment_name=self.current_experiment.name,
                        poll=True,
                        prometheus_url=prom_url,
                        session=prom_session,
                        **timing,
                    )
                    self.last_recovery_status = recovery.verdict.value
                    if recovery.verdict.value != "pass":
                        self.last_outcome = "FAIL" if recovery.verdict.value == "fail" else "INCONCLUSIVE"
                except Exception as exc:
                    self.logger.error("Recovery verification inconclusive: %s", exc)
                    self.last_recovery_status = "inconclusive"
                    self.last_outcome = "INCONCLUSIVE"
            else:
                self.last_recovery_status = "inconclusive"

        # MODIFIED: persist the overall run only after cleanup/recovery, with
        # the measured hypothesis retained separately for diagnosis.
        from chaosgen.schemas.scenarios import ExperimentVerdict

        if report is None:
            from chaosgen.evaluation.expectation_verdict import ExpectationVerdictReport

            report = ExpectationVerdictReport(
                claim=self.current_experiment.description or self.current_experiment.name,
                verdict=ExperimentVerdict.INCONCLUSIVE,
                rationale="Target-specific verification unavailable or inconclusive",
                experiment_name=self.current_experiment.name,
            )
        effect = None
        main_outcome = None
        if injected_at is not None and not self._run_aborted():
            effect = self._observed_effect(injected_at)
            if effect["status"] != "observed" and self.last_outcome == "PASS":
                # a fault with no visible effect has not tested the claim
                self.last_outcome = "INCONCLUSIVE"
            for future in finishing:
                future.result()
            main_outcome = self.last_outcome  # this step alone; the run is only as good as its worst step
            self.last_outcome = _worst([self.last_outcome] + [row["outcome"] for row in peers])
        if pool:
            pool.shutdown(wait=False)  # an abort above left any unfinished check to stop on should_stop
        if self._run_aborted():
            self._finish_aborted(self._audit_target_context(), during="verification")
            return
        if hasattr(report, "metadata"):
            report.metadata.update(
                {
                    "run_id": getattr(self, "_run_id", None),
                    "effect": effect,
                    "run_outcome": self.last_outcome,
                    **({"main_outcome": main_outcome} if peers and main_outcome else {}),
                    "hypothesis_outcome": self.last_hypothesis_outcome,
                    "cleanup_status": self.last_rollback_status,
                    "recovery_status": self.last_recovery_status,
                    **({"peers": [{k: v for k, v in row.items() if k != "criteria"} for row in peers]} if peers else {}),
                }
            )
        if self.last_outcome == "INCONCLUSIVE":
            reasons = _inconclusive_reasons(effect, peers, self.last_rollback_status, self.last_recovery_status)
            if hasattr(report, "metadata"):
                report.metadata["inconclusive_reasons"] = reasons
            report.verdict = ExperimentVerdict.INCONCLUSIVE
            report.rationale = f"{report.rationale}; run inconclusive: {'; '.join(reasons)}"
        elif self.last_outcome == "FAIL":
            report.verdict = ExperimentVerdict.FAIL
        judged = str(self.last_outcome or "").lower()
        if judged not in ("pass", "fail") or (judged == "pass" and not getattr(report, "checks", None)):
            judged = "inconclusive"  # History may say PASS only for checks that were measured
        inject = getattr(self._cg_settings, "inject", None) if self._cg_settings else None
        if not getattr(inject, "dry_run", False):  # a dry run injected nothing, so it judges nothing
            self._audit_emit("verdict", outcome=judged, notes=f"run verdict: {judged}")
        self.last_verdict_report = report
        try:
            from chaosgen.advisor.report_store import save_verdict_report

            save_verdict_report(report)
        except Exception as exc:
            self.logger.debug("Could not persist verdict report: %s", exc)

        if self.history_store and self._current_experiment_db_id is not None and report is not None:
            from datetime import datetime, timezone

            verdict = report.verdict
            try:
                self.history_store.update_verdict(
                    self._current_experiment_db_id,
                    verdict,
                    datetime.now(timezone.utc),
                    rationale=f"{report.rationale}; cleanup={self.last_rollback_status}; recovery={self.last_recovery_status}",
                )
            except Exception as exc:
                self.logger.warning("History update_verdict failed: %s", exc)
        # --- END MODIFICATION ---

        if self._run_aborted() and self.state != "verifying":
            return  # the rollback already closed the run
        self.verification_complete()

    def _run_aborted(self) -> bool:
        return bool(getattr(self, "_abort_reason", None)) or self.cancellation_requested()

    def _finish_aborted(self, context: Any, during: str = "injection") -> None:
        """An aborted run is recorded as aborted, and replaces the previous run's verdict."""
        phase = "injecting" if during == "injection" else "verifying"
        self._injecting = False
        reason = getattr(self, "_abort_reason", None) or f"HALT by {self._halt_actor or 'operator'}"
        # whoever aborted owns the rollback; only take over if that transition never happens
        deadline = time.monotonic() + 2
        while self.state == phase and time.monotonic() < deadline:
            time.sleep(0.05)
        # injection already wrote its own finish when the abort lands during verification
        event = "inject_finished" if during == "injection" else "verdict"
        self._audit_emit(event, target_cluster_context=context, outcome="aborted",
                         notes=f"aborted during {during}: {reason}")
        if self.state == phase:
            self.last_outcome = "ABORTED"
            self.trigger_rollback()
        deadline = time.monotonic() + 150
        while self.state == "rollback" and time.monotonic() < deadline:
            time.sleep(0.1)
        if self.active_manifests and self.state != "rollback":
            self._rollback_manifests(best_effort=True)  # applied while the rollback was already sweeping
        if self.last_outcome != "FAIL":
            self.last_outcome = "ABORTED"

        from chaosgen.advisor.report_store import save_verdict_report
        from chaosgen.evaluation.expectation_verdict import ExpectationVerdictReport
        from chaosgen.schemas.scenarios import ExperimentVerdict

        exp = self.current_experiment
        if exp is None:
            return
        report = ExpectationVerdictReport(
            claim=(exp.steady_state_check or {}).get("claim") or exp.description or exp.name,
            verdict=ExperimentVerdict.INCONCLUSIVE,
            rationale=f"Run aborted ({reason}). The resilience claim was not tested.",
            experiment_name=exp.name,
            metadata={"run_id": self._run_id, "run_outcome": "ABORTED", "cleanup_status": self.last_rollback_status,
                      "recovery_status": self.last_recovery_status},
        )
        self.last_verdict_report = report
        try:
            save_verdict_report(report)
        except Exception as exc:
            self.logger.warning("Could not persist the aborted verdict: %s", exc)

    def _judge_peer(self, peer: ChaosExperiment, timing: Dict[str, Any]) -> Dict[str, Any]:
        """Measure one parallel step's success check while its fault is still applied."""
        from chaosgen.advisor.catalog_promoter import evaluate_acceptance_detailed

        criteria = peer.steady_state_check or {}
        row = {"name": peer.name, "target": f"{peer.target.namespace or 'default'}/{peer.target.name}",
               "criteria": criteria, "hypothesis": "INCONCLUSIVE", "outcome": "INCONCLUSIVE"}
        try:
            url, session = self._run_prometheus()
            report = evaluate_acceptance_detailed(criteria, experiment_name=peer.name, poll=True,
                                                  prometheus_url=url, session=session, **timing)
            row["hypothesis"] = report.verdict.value.upper()
            row["rationale"] = report.rationale
        except Exception as exc:
            self.logger.error("Parallel step %s verification inconclusive: %s", peer.name, exc)
        row["outcome"] = row["hypothesis"]
        return row

    def _finish_peer(self, row: Dict[str, Any], injected_at: float, timing: Dict[str, Any], cleanup: str) -> None:
        """After the shared cleanup: the step's own recovery and observed effect."""
        from chaosgen.advisor.catalog_promoter import evaluate_acceptance_detailed

        peer = next(p for p in self._parallel_peers if p.name == row["name"])
        if cleanup != "pass":
            row["recovery"], row["outcome"] = "inconclusive", "INCONCLUSIVE"
        else:
            try:
                url, session = self._run_prometheus()
                recovery = evaluate_acceptance_detailed(row["criteria"], experiment_name=peer.name, poll=True,
                                                        prometheus_url=url, session=session, **timing)
                row["recovery"] = recovery.verdict.value
                if recovery.verdict.value != "pass":
                    row["outcome"] = "FAIL" if recovery.verdict.value == "fail" else "INCONCLUSIVE"
            except Exception as exc:
                self.logger.error("Parallel step %s recovery inconclusive: %s", peer.name, exc)
                row["recovery"], row["outcome"] = "inconclusive", "INCONCLUSIVE"
        row["effect"] = self._observed_effect(injected_at, peer)
        if row["effect"]["status"] != "observed" and row["outcome"] == "PASS":
            row["outcome"] = "INCONCLUSIVE"

    def _container_states(self, exp: ChaosExperiment) -> Optional[Dict[str, Any]]:
        """The step's injected pods and their containers, read from the Kubernetes API; None when unreadable."""
        pods = sorted(set(getattr(self, "_confirmed_pods", {}).get(exp.name) or []))
        namespace = exp.target.namespace or "default"
        names = [pod.split("/", 1)[1] for pod in pods if pod.startswith(f"{namespace}/")]
        kube = self.get_module("kubectl-chaos")
        if not names or kube is None:
            return None
        try:
            native = getattr(kube, "_native", None) or kube._native_backend()
            return native.container_states(namespace, names)
        except Exception as exc:
            self.logger.warning("Container status read failed for %s: %s", exp.name, exc)
            return None

    def _snapshot_containers(self, exp: ChaosExperiment) -> None:
        from chaosgen.evaluation.batch_verdict import RESTARTING_FAULTS

        if not {fault.fault_type.value for fault in exp.faults} & RESTARTING_FAULTS:
            states = self._container_states(exp)
            if states is not None:
                self._containers_before[exp.name] = states

    def _crash_effect(self, exp: ChaosExperiment, effect: Dict[str, Any]) -> Dict[str, Any]:
        """A target container that restarted during a fault that does not restart it crashed: that is an effect,
        listed first, whatever Prometheus saw."""
        before = getattr(self, "_containers_before", {}).get(exp.name)
        after = self._container_states(exp) if before is not None else None
        if after is None:
            return effect
        from chaosgen.evaluation.observed_effect import container_restarts

        crash = container_restarts(before, after)
        if crash is None:
            return effect
        rest = effect.get("detail") if effect.get("status") == "observed" else None
        return {**crash, "measured": crash["measured"] + list(effect.get("measured") or []),
                "detail": crash["detail"] + (f"; {rest}" if rest else "")}

    def _observed_effect(self, since: float, exp: Optional[ChaosExperiment] = None) -> Dict[str, Any]:
        settings = self._cg_settings
        inject = getattr(settings, "inject", None)
        if inject is not None and inject.dry_run:
            return {"status": "not_measured", "detail": "dry run, nothing was injected"}
        try:
            from functools import partial

            from chaosgen.evaluation.observed_effect import (_read_range, measure_effect, measure_peer_failures,
                                                             partition_confirmed)

            exp = exp or self.current_experiment
            namespace, faults = exp.target.namespace or "default", [fault.fault_type.value for fault in exp.faults]
            url, session = self._run_prometheus()
            until, read = time.time(), partial(_read_range, session=session)
            effect = self._crash_effect(exp, measure_effect(url, namespace, exp.target.name, faults, since, until,
                                                            read=read))
            far = [f.partition_target for f in exp.faults if getattr(f, "partition_target", None)]
            if far and effect.get("status") != "observed":
                # a partition cuts both sides: the far side's traffic can show it when the target's does not
                other = measure_effect(url, namespace, far[0], faults, since, until, read=read)
                if other.get("status") == "observed":
                    return {**other, "detail": f"{far[0]}: {other['detail']}"}
                # neither total moved: the link itself may be a sliver of both pods' traffic
                peer = measure_peer_failures(url, exp.target.name, far[0], since, until, read=read)
                if peer:
                    return peer
                confirmed = partition_confirmed(namespace, exp.target.name, far[0],
                                                getattr(self, "_confirmed_pods", {}).get(exp.name) or [])
                if confirmed:
                    return confirmed
            killed = sorted(set(getattr(self, "_confirmed_pods", {}).get(exp.name) or []))
            if killed and set(faults) & {"process_kill", "container_kill", "pod_failure"}:
                count = getattr(self, "_kill_counts", {}).get(exp.name, 1)
                containers = sorted({name for f in exp.faults for name in (getattr(f, "container_names", None) or [])})
                if "pod_failure" in faults:
                    what = "made unavailable"
                elif "container_kill" in faults and containers:
                    # only that container restarts; the pod itself stays
                    what = f"killed container {', '.join(containers)} in"
                else:
                    what = "killed"
                times = f" ({count} times)" if count > 1 else ""
                effect = {**effect, "detail": f"Chaos Mesh {what} {', '.join(killed)}{times}; {effect.get('detail', '')}"
                          .rstrip("; ")}
            return effect
        except Exception as exc:
            self.logger.warning("Effect measurement failed: %s", exc)
            return {"status": "not_measured", "detail": "effect measurement failed"}

    def _orphan_path(self) -> Path:
        return Path(".chaosgen") / "orphan_resources.json"

    # --- START MODIFICATION ---
    # Lab Mesh PR1b: decide whether a declared CR is ours to clean up.
    def _update_manifest_intent(
        self,
        declared: Dict[str, Any],
        tracked: Optional[Dict[str, Any]],
        apply_result: Dict[str, Any],
    ) -> None:
        """Keep intent ledger in sync for recovery (even when not in active_manifests)."""
        key = (
            declared.get("kind"),
            declared.get("name"),
            declared.get("namespace"),
            declared.get("run_id"),
        )
        status = (tracked or {}).get("ownership") or apply_result.get("error_class") or "unknown"
        record = {
            **declared,
            "ownership": status,
            "uid": (tracked or {}).get("uid") or apply_result.get("uid"),
            "error_class": apply_result.get("error_class"),
            "apply_success": bool(apply_result.get("success")),
        }
        updated = False
        for i, intent in enumerate(self.manifest_intents):
            ik = (
                intent.get("kind"),
                intent.get("name"),
                intent.get("namespace"),
                intent.get("run_id"),
            )
            if ik == key:
                self.manifest_intents[i] = {**intent, **record}
                updated = True
                break
        if not updated:
            self.manifest_intents.append(record)
        # Persist non-clean intents for recovery when not actively tracked.
        if status in (
            "inconclusive",
            "ownership_mismatch",
            "uid_mismatch",
            "api_resource_missing",
            "timeout",
            "declared",
            "nothing_created",
        ):
            self._persist_orphans([{**record, "recovery": "manifest_intent"}])

    def _resolve_manifest_tracking(
        self, declared: Dict[str, Any], apply_result: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        """
        After apply: track only AIO-owned objects with verified UID.
        Success path MUST GET+ownership — never trust apply_acked alone.
        """
        tracked = dict(declared)
        success = bool(apply_result.get("success"))
        error_class = str(apply_result.get("error_class") or "")
        err = str(apply_result.get("error") or "")
        err_l = err.lower()

        def _native():
            kube = self.get_module("kubectl-chaos")
            native = getattr(kube, "_native", None) if kube else None
            if native is None and kube is not None:
                try:
                    native = kube._native_backend()  # noqa: SLF001
                except Exception:
                    native = None
            return native

        # Explicit API/CRD missing — intent retained separately; nothing to delete.
        if error_class == "api_resource_missing" or any(
            s in err_l
            for s in (
                "404 page not found",
                "the server could not find the requested resource",
                "no matches for kind",
            )
        ):
            tracked["ownership"] = "api_resource_missing"
            self.logger.info(
                "Apply failed: API/CRD missing for %s/%s — not in active_manifests",
                declared.get("kind"),
                declared.get("name"),
            )
            return tracked

        if error_class == "ownership_conflict" or ("ownership" in err_l and "mismatch" in err_l):
            tracked["ownership"] = "ownership_mismatch"
            return tracked

        native = _native()

        # Success: require GET verification + run-id ownership + UID.
        if success:
            if native is None or not hasattr(native, "get_chaos_object"):
                tracked["ownership"] = "inconclusive"
                self.logger.warning(
                    "Apply reported success but cannot GET-verify ownership; inconclusive"
                )
                return tracked
            try:
                obj = native.get_chaos_object(
                    str(declared.get("kind")),
                    str(declared.get("name")),
                    str(declared.get("namespace") or "default"),
                )
            except Exception as exc:
                self.logger.warning("POST-success ownership GET failed: %s", exc)
                tracked["ownership"] = "inconclusive"
                tracked["probe_error"] = str(exc)
                return tracked
            if obj is None:
                # Apply claimed success but object absent — ambiguous.
                tracked["ownership"] = "inconclusive"
                return tracked
            if not native.ownership_matches(obj, run_id=declared.get("run_id")):
                tracked["ownership"] = "ownership_mismatch"
                self.logger.error(
                    "Success-path ownership mismatch for %s/%s",
                    declared.get("kind"),
                    declared.get("name"),
                )
                return tracked
            meta = obj.get("metadata") or {}
            uid = meta.get("uid")
            reported = apply_result.get("uid")
            if reported and uid and str(reported) != str(uid):
                tracked["ownership"] = "uid_mismatch"
                tracked["uid"] = uid
                tracked["uid_reported"] = reported
                return tracked
            tracked["uid"] = uid
            tracked["ownership"] = "apply_verified"
            return tracked

        if error_class == "timeout" or "timeout" in err_l:
            if native is not None and hasattr(native, "get_chaos_object"):
                try:
                    obj = native.get_chaos_object(
                        str(declared.get("kind")),
                        str(declared.get("name")),
                        str(declared.get("namespace") or "default"),
                    )
                except Exception as exc:
                    tracked["ownership"] = "inconclusive"
                    tracked["probe_error"] = str(exc)
                    return tracked
                if obj is None:
                    # Timeout with confirmed absence — still ambiguous for create races.
                    tracked["ownership"] = "inconclusive"
                    tracked["error_class"] = "timeout"
                    return tracked
                if native.ownership_matches(obj, run_id=declared.get("run_id")):
                    tracked["uid"] = (obj.get("metadata") or {}).get("uid")
                    tracked["ownership"] = "probe_owned"
                    return tracked
                tracked["ownership"] = "ownership_mismatch"
                return tracked
            tracked["ownership"] = "inconclusive"
            return tracked

        # Other failures: probe if possible (object 404 ≠ API resource missing).
        if native is not None and hasattr(native, "get_chaos_object"):
            try:
                obj = native.get_chaos_object(
                    str(declared.get("kind")),
                    str(declared.get("name")),
                    str(declared.get("namespace") or "default"),
                )
            except Exception as exc:
                tracked["ownership"] = "inconclusive"
                tracked["probe_error"] = str(exc)
                return tracked
            if obj is None:
                tracked["ownership"] = "nothing_created"
                tracked["error_class"] = "object_not_found"
                return tracked
            if native.ownership_matches(obj, run_id=declared.get("run_id")):
                tracked["uid"] = (obj.get("metadata") or {}).get("uid")
                tracked["ownership"] = "probe_owned"
                return tracked
            tracked["ownership"] = "ownership_mismatch"
            return tracked

        tracked["ownership"] = "inconclusive"
        return tracked
    # --- END MODIFICATION ---

    def _persist_orphans(self, entries: List[Dict[str, Any]]) -> None:
        path = self._orphan_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        existing: List[Dict[str, Any]] = []
        if path.is_file():
            try:
                existing = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                existing = []
        existing.extend(entries)
        path.write_text(json.dumps(existing, indent=2), encoding="utf-8")
        self.logger.critical("Orphan resources recorded at %s", path)

    def _close_intent(self, item: Dict[str, Any]) -> None:
        """The object is confirmed absent. Keep its identity, stop counting it as outstanding."""
        key = ("kind", "name", "namespace", "run_id")
        for intent in self.manifest_intents:
            if all(intent.get(k) == item.get(k) for k in key):
                intent["ownership"] = "cleaned"

    def _rollback_manifests(self, *, best_effort: bool = False) -> str:
        """Delete tracked manifests; return pass|partial|fail|inconclusive."""
        # --- START MODIFICATION ---
        # Lab Mesh PR1b: never claim pass when intents are inconclusive / unverified.
        pending_intents = [
            i
            for i in self.manifest_intents
            if i.get("ownership")
            in (
                "inconclusive",
                "uid_mismatch",
                "timeout",
                "declared",
                "ambiguous_apply",
            )
        ]
        # Terminal non-owned outcomes may leave the ledger but do not block pass.
        clean_unowned = {
            "cleaned",
            "api_resource_missing",
            "nothing_created",
            "ownership_mismatch",
        }
        if not self.active_manifests:
            if pending_intents:
                self.last_rollback_status = "inconclusive"
                self._persist_orphans(
                    [{**i, "recovery": "rollback_no_active"} for i in pending_intents]
                )
                return "inconclusive"
            # Only intents that are explicitly nothing/api_missing/foreign → honest empty cleanup.
            unresolved = [
                i
                for i in self.manifest_intents
                if i.get("ownership") not in clean_unowned
                and i.get("ownership") is not None
            ]
            if unresolved:
                self.last_rollback_status = "inconclusive"
                self._persist_orphans(
                    [{**i, "recovery": "rollback_unresolved"} for i in unresolved]
                )
                return "inconclusive"
            self.last_rollback_status = "pass"
            return "pass"

        kube = self.get_module("kubectl-chaos")
        if not kube:
            self.last_rollback_status = "fail"
            return "fail"

        native = getattr(kube, "_native", None)
        if native is None:
            try:
                native = kube._native_backend()  # noqa: SLF001
            except Exception:
                native = None

        failures: List[Dict[str, Any]] = []
        for item in list(self.active_manifests):
            # Verify ownership + UID before delete when possible.
            if native is not None and hasattr(native, "get_chaos_object"):
                try:
                    obj = native.get_chaos_object(
                        str(item.get("kind")),
                        str(item.get("name")),
                        str(item.get("namespace") or "default"),
                    )
                except Exception as exc:
                    failures.append({**item, "error": f"pre-delete GET failed: {exc}"})
                    continue
                if obj is None:
                    # Already gone — treat as cleaned for this item.
                    self._close_intent(item)
                    continue
                if not native.ownership_matches(obj, run_id=item.get("run_id")):
                    failures.append({**item, "error": "pre-delete ownership mismatch"})
                    continue
                expected_uid = item.get("uid")
                live_uid = (obj.get("metadata") or {}).get("uid")
                if expected_uid and live_uid and str(expected_uid) != str(live_uid):
                    failures.append(
                        {
                            **item,
                            "error": f"pre-delete uid mismatch expected={expected_uid} live={live_uid}",
                        }
                    )
                    continue

            result = kube.execute(
                "delete_manifest",
                {
                    "manifest_path": item.get("path"),
                    "kind": item.get("kind"),
                    "name": item.get("name"),
                    "namespace": item.get("namespace"),
                },
            )
            if not result.get("success"):
                failures.append({**item, "error": result.get("error") or result.get("message")})
                continue

            # POST-delete GET confirmation when native available.
            if native is not None and hasattr(native, "get_chaos_object"):
                try:
                    gone = native.get_chaos_object(
                        str(item.get("kind")),
                        str(item.get("name")),
                        str(item.get("namespace") or "default"),
                    )
                except Exception as exc:
                    failures.append({**item, "error": f"post-delete GET failed: {exc}"})
                    continue
                if gone is not None:
                    failures.append({**item, "error": "post-delete object still present"})
                else:
                    self._close_intent(item)

        if failures or pending_intents:
            self._persist_orphans(
                failures
                + [{**i, "recovery": "rollback_pending_intent"} for i in pending_intents]
            )
            if kube:
                kube.execute("gc_ephemeral", {})
            status = "inconclusive" if pending_intents and not failures else "partial"
            if failures and not best_effort and not pending_intents:
                status = "partial"
        else:
            status = "pass"
            self.active_manifests = []

        self.last_rollback_status = status
        return status
        # --- END MODIFICATION ---

    def _execute_rollback(self):
        """Rollback injected faults with timeout/force/orphan path."""
        self.logger.info("Rolling back...")
        if self.dead_mans_switch:
            self.dead_mans_switch.stop()
            self.dead_mans_switch = None

        if self._suite_mode:
            self._suite_abort = True
            self.active_manifests = list(self.suite_manifests) + list(self.active_manifests)
            self.suite_manifests = []

        # --- START MODIFICATION ---
        # HALT / CTK: sweep ephemeral Chaos Mesh CRs after abort
        # --- END MODIFICATION ---
        try:
            self.inject_gc()
        except Exception as exc:
            self.logger.warning("inject_gc during rollback: %s", exc)

        status = self._rollback_manifests(best_effort=False)
        # MODIFIED: a failed cleanup invalidates any apparent run success.
        self.last_recovery_status = "inconclusive"
        if status != "pass" and self.last_outcome in (None, "PASS"):
            self.last_outcome = "INCONCLUSIVE"
        elif status == "pass" and self.current_experiment is not None:
            criteria = self.current_experiment.steady_state_check or {}
            prom_query = str((criteria.get("prometheus") or {}).get("query") or "")
            weak_default = (
                prom_query.replace(" ", "") == 'up{job=~".+"}'
                and not criteria.get("expectations")
                and not criteria.get("http_health")
            )
            if criteria and not weak_default:
                try:
                    from chaosgen.advisor.catalog_promoter import evaluate_acceptance_detailed

                    url, session = self._run_prometheus()
                    report = evaluate_acceptance_detailed(
                        criteria,
                        experiment_name=self.current_experiment.name,
                        poll=True,
                        prometheus_url=url,
                        session=session,
                    )
                    self.last_recovery_status = report.verdict.value
                    if report.verdict.value == "fail":
                        self.last_outcome = "FAIL"
                    elif report.verdict.value != "pass" and self.last_outcome == "PASS":
                        self.last_outcome = "INCONCLUSIVE"
                except Exception as exc:
                    self.logger.error("Rollback recovery verification inconclusive: %s", exc)
                    if self.last_outcome == "PASS":
                        self.last_outcome = "INCONCLUSIVE"
        self._audit_emit(
            "rollback",
            outcome="success" if status == "pass" else "failure",
            notes=f"rollback status={status}",
        )
        self.rollback_complete()

    def inject_gc(self) -> Dict[str, Any]:
        """API-label sweep of ephemeral ChaosGen CRs (no local state required)."""
        kube = self.get_module("kubectl-chaos")
        if not kube:
            return {"success": False, "error": "kubectl-chaos module not loaded"}
        return kube.execute("gc_ephemeral", {})

    def get_module_status(self, module_name: str) -> Dict[str, Any]:
        module = self.get_module(module_name)
        if not module:
            return {'success': False, 'error': f'Module not found: {module_name}'}
        return module.get_status()
    
    def get_all_status(self) -> Dict[str, Any]:
        return {name: module.get_status() for name, module in self.modules.items()}

    def get_module_actions(self, module_name: str) -> List[str]:
        module = self.get_module(module_name)
        return module.get_available_actions() if module else []

    def get_all_actions(self) -> Dict[str, List[str]]:
        return {name: module.get_available_actions() for name, module in self.modules.items()}

    # --- HITL Approval Gate ---

    def run_ai_experiment(
        self,
        report: AdvisorReport,
        *,
        review_drafts: bool = False,
        approved: bool = False,
        origin: Optional[str] = None,
        replace: bool = False,
    ) -> List[str]:
        """
        Append scripts. AI scripts wait for approval; operator-authored ones
        (``approved=True``) go to the pending queue. Neither is injected here.
        ``replace`` is for the desktop GUI, which selects by the row of its latest report.
        """
        if not report.generated_experiments:
            self.logger.warning("AdvisorReport contains no generated experiments.")
            return []

        self.pending_report = report
        # --- START MODIFICATION ---
        # MS-Q0: pin Active Connect infra_id at enqueue (not at list/approve time).
        pinned = None
        try:
            from chaosgen.config.infra_id import resolve_infra_id_from_settings

            pinned = resolve_infra_id_from_settings(self._cg_settings)
        except Exception:
            pinned = None
        stamped: List[ChaosExperiment] = []
        for exp in report.generated_experiments:
            # MODIFIED: reports loaded from disk get the same target contract as
            # freshly generated scenarios before the HITL readiness probe.
            if not review_drafts and not exp.steady_state_check and self._cg_settings is not None:
                exp.steady_state_check = self._cg_settings.evaluation.criteria_for(
                    namespace=exp.target.namespace or self._cg_settings.inject.default_namespace,
                    name=exp.target.name,
                )
            if getattr(exp, "pinned_infra_id", None):
                stamped.append(exp)
            else:
                stamped.append(exp.model_copy(update={"pinned_infra_id": pinned}))
        # Lab Mesh PR2: ensure readiness tags before HITL list/Arm.
        from chaosgen.ucal.capability import annotate_experiments_readiness

        if review_drafts:
            for draft in stamped:
                draft.steady_state_check = None
                draft.readiness_state = "requires_setup"
                draft.readiness_reasons = ["Frozen Review draft; target and readiness require separate verification."]
        else:
            annotate_experiments_readiness(stamped, settings=self._cg_settings)
        # --- END MODIFICATION ---
        db_ids = dict(getattr(report, "experiment_db_ids", {}) or {})
        names = self._enqueue(stamped, report, approved=approved and not review_drafts, origin=origin,
                              replace=replace, db_ids=db_ids)
        for submitted, name in zip(report.generated_experiments, names):
            submitted.name = name  # a review links to the script by its identity in the queue
        self.logger.info("Submitted %d experiment(s); approved=%s.", len(names), approved)
        # A1: AI-generated experiments only ever enter the queue here.
        self._audit_path = "ai_hitl"
        self._audit_emit(
            "queued",
            path_used=self._audit_path_override or "ai_hitl",
            experiment_name=names[0],
            run_id=None,
            notes=(f"{len(names)} experiment(s) in the pending queue, operator-authored" if approved
                   else f"{len(names)} experiment(s) awaiting approval"),
        )
        # Only transition idle -> pending_approval; appending preserves the state without MachineError.
        if self.state == "idle":
            self.submit_for_approval()
        return names

    def _enqueue(self, stamped: List[ChaosExperiment], report: AdvisorReport, *, approved: bool,
                 origin: Optional[str], db_ids: Dict[str, Any], replace: bool = False) -> List[str]:
        """Append. The same script staged again refreshes its entry instead of duplicating it."""
        from chaosgen.schemas.faults import scenario_content_id
        from chaosgen.storage.run_queue import QUEUED, merge_key, queue_info, queue_stage, unique_name

        scores = getattr(report, "sci_scores", None) or []
        hypotheses = getattr(report, "hypotheses", None) or []
        found = getattr(report, "anomalies_found", 0)
        names = []
        with self._queue_lock:
            items = [] if replace else list(self.pending_experiments)
            self._consumed_approvals &= {item.name for item in items}

            def may_refresh(item, incoming) -> bool:
                # a generated script can never edit or displace a script that was approved
                return approved or queue_stage(item) != QUEUED or scenario_content_id(item) == scenario_content_id(
                    incoming.model_copy(update={"name": item.name}))

            for position, incoming in enumerate(stamped):
                base = incoming.name
                key = merge_key(incoming, base)
                slot = None if replace else next((
                    i for i, item in enumerate(items)
                    if item.name not in self._consumed_approvals
                    and merge_key(item, queue_info(item).get("base_name") or item.name) == key
                    and may_refresh(item, incoming)
                ), None)
                name = items[slot].name if slot is not None else unique_name(base, {item.name for item in items})
                exp = incoming if name == base else incoming.model_copy(update={"name": name})
                hypothesis = hypotheses[position] if position < len(hypotheses) else None
                score = scores[position] if position < len(scores) else None
                info = {
                    "base_name": base,
                    "origin": origin or ("catalog" if found == 0 and not base.startswith("ai-") else "ai_advisor"),
                    "confidence": getattr(hypothesis, "confidence", None),
                    "hypothesis": getattr(hypothesis, "rationale", None) or exp.description,
                    "sci_score": getattr(score, "weighted_score", None),
                    "db_id": db_ids.get(base),
                }
                content_id = scenario_content_id(exp)
                if approved or (slot is not None and queue_info(items[slot]).get("approved_id") == content_id):
                    info["approved_id"] = content_id
                exp._queue = info
                if base in db_ids:
                    self._experiment_db_ids[name] = db_ids[base]
                if slot is None:
                    items.append(exp)
                else:
                    items[slot] = exp
                names.append(name)
            self.pending_experiments = items
            self._save_queue()
        return names

    def queue_batch(self, *, name: str, content_id: str, steps: List[Dict[str, Any]],
                    gap_seconds: int = 30, source_template: Optional[str] = None,
                    source_proposal: Optional[str] = None) -> Dict[str, Any]:
        """Append a checked batch as approved steps. Never injects.

        ``steps`` holds each gated copy with its stage, position and mode. Every send is its own copy with
        its own ``queue_id``: sending a batch again queues another run of it and never touches a copy that
        is waiting or running. A batch step never merges with a standalone script.
        """
        import uuid

        from chaosgen.config.infra_id import resolve_infra_id_from_settings
        from chaosgen.schemas.faults import scenario_content_id
        from chaosgen.storage.run_queue import queue_info, unique_name

        try:
            pinned = resolve_infra_id_from_settings(self._cg_settings)
        except Exception:
            pinned = None
        names = []
        with self._queue_lock:
            queue_id = uuid.uuid4().hex[:12]
            items = list(self.pending_experiments)
            # A finished step's name stays consumed; queued again under that name it would be hidden from the
            # queue and from Arm. Forget the names of steps that are gone, but not those of a batch still running.
            self._consumed_approvals &= {item.name for item in items} | set(getattr(self, "_running_batch_names", ()))
            taken = {item.name for item in items} | self._consumed_approvals
            for row in steps:
                exp = row["experiment"].model_copy(deep=True)
                exp.name = unique_name(exp.name, taken)
                taken.add(exp.name)
                if not exp.pinned_infra_id:
                    exp.pinned_infra_id = pinned
                exp._queue = {
                    "base_name": exp.name, "origin": "batch", "hypothesis": exp.description,
                    "batch": {"name": name, "content_id": content_id, "queue_id": queue_id, "stage": row["stage"],
                              "step": row["step"], "mode": row["mode"], "steps_total": len(steps),
                              "stages_total": len({r["stage"] for r in steps}),
                              "gap_seconds": gap_seconds, "source_template": source_template,
                              "source_proposal": source_proposal,
                              "infra_id": exp.pinned_infra_id},
                    "approved_id": scenario_content_id(exp),
                }
                items.append(exp)
                names.append(exp.name)
            self.pending_experiments = items
            self._save_queue()
        self._audit_emit("script_approved", run_id=None, experiment_name=names[0],
                         notes=(f"batch {name} approved into the pending queue: {len(names)} step(s), "
                                f"content_id={content_id}, queue_id={queue_id}; nothing injected"))
        if self.state == "idle":
            self.submit_for_approval()
        return {"names": names, "queue_id": queue_id}

    def _claim_peers(self, peers: List[ChaosExperiment]) -> Optional[str]:
        """Gate the other steps of a parallel stage exactly as Arm gates the first, then mark them used."""
        from chaosgen.schemas.faults import scenario_content_id
        from chaosgen.storage.run_queue import queue_stage, QUEUED

        for peer in peers:
            if queue_stage(peer) != QUEUED:
                return f"{peer.name} changed since the batch was approved"
            blocked = self._direct_run_block_reason(peer)
            if blocked:
                return f"{peer.name}: {blocked}"
            peer._queue = {**peer._queue, "approved_id": scenario_content_id(peer)}  # the gate filled its check
        with self._queue_lock:
            for peer in peers:
                self._consumed_approvals.add(peer.name)
            if not self._save_queue():
                for peer in peers:
                    self._consumed_approvals.discard(peer.name)
                return "the pending queue could not be saved"
        return None

    @staticmethod
    def _queue_id(exp: ChaosExperiment) -> Optional[str]:
        """Which send of a batch a step belongs to. Entries queued before queue_id existed use the content_id."""
        from chaosgen.storage.run_queue import queue_info

        batch = queue_info(exp).get("batch") or {}
        return batch.get("queue_id") or batch.get("content_id")

    def _batch_steps(self, queue_id: str) -> List[ChaosExperiment]:
        from chaosgen.storage.run_queue import queue_info

        with self._queue_lock:
            steps = [exp for exp in self.pending_experiments
                     if self._queue_id(exp) == queue_id and exp.name not in self._consumed_approvals]
        return sorted(steps, key=lambda exp: (queue_info(exp)["batch"]["stage"], queue_info(exp)["batch"]["step"]))

    def _resolve_batch_copy(self, content_id: Optional[str], queue_id: Optional[str]) -> tuple[Optional[str], Optional[str]]:
        """The one queued copy to act on, or why none can be chosen."""
        from chaosgen.storage.run_queue import queue_info

        with self._queue_lock:
            copies = {self._queue_id(exp) for exp in self.pending_experiments
                      if (queue_info(exp).get("batch") or {}).get("content_id") == content_id
                      or self._queue_id(exp) == queue_id} - {None}
        if queue_id:
            return (queue_id, None) if queue_id in copies else (None, "No queued batch has this queue_id.")
        if not copies:
            return None, "No queued batch has this content_id."
        if len(copies) > 1:
            return None, f"{len(copies)} copies of this batch are queued; choose one by its queue_id."
        return copies.pop(), None

    def remove_batch(self, queue_id: str) -> Dict[str, Any]:
        """Take one queued copy of a batch out of the queue. Never injects; refused while that copy runs."""
        if queue_id == getattr(self, "_running_batch", None):
            return {"removed": False, "reason": "This batch is running. HALT it, or wait for it to finish."}
        steps = self._batch_steps(queue_id)
        if not steps:
            return {"removed": False, "reason": "No queued batch has this queue_id."}
        from chaosgen.storage.run_queue import queue_info

        name = queue_info(steps[0])["batch"]["name"]
        self._drop_batch_steps(steps, f"batch {name} (queue_id={queue_id}) removed from the queue by the operator; "
                                      "nothing injected")
        return {"removed": True, "batch": name, "queue_id": queue_id, "names": [exp.name for exp in steps]}

    def _drop_batch_steps(self, steps: List[ChaosExperiment], reason: str) -> None:
        with self._queue_lock:
            self.pending_experiments = [exp for exp in self.pending_experiments
                                        if all(exp is not gone for gone in steps)]
            self._save_queue()
        for exp in steps:
            self._audit_emit("rejected", run_id=None, experiment_name=exp.name, notes=reason)
        if self.state == "pending_approval" and not self._awaiting_approval():
            self.reject_experiment()

    def arm_batch(self, content_id: Optional[str] = None, queue_id: Optional[str] = None) -> Dict[str, Any]:
        """Run a queued batch: stages in order, each through the Arm gate, stopping at the first stage
        that does not PASS or at HALT. Steps that did not run are removed: half a batch cannot be armed.
        The caller holds the run claim, so a HALT stays visible here until the batch ends."""
        from chaosgen.schemas.faults import scenario_content_id
        from chaosgen.storage.run_queue import QUEUED, queue_info, queue_stage

        queue_id, problem = self._resolve_batch_copy(content_id, queue_id)
        if problem:
            return {"ran": False, "outcome": None, "reason": problem}
        steps = self._batch_steps(queue_id)
        if not steps:
            return {"ran": False, "outcome": None, "reason": "No queued batch has this queue_id."}
        info = queue_info(steps[0])["batch"]
        content_id = info["content_id"]
        self._running_batch = queue_id  # Remove refuses this copy until the batch ends
        self._running_batch_names = {exp.name for exp in steps}
        # every stage is its own run; the run log shows them all, during the batch and after it
        self._batch_log = {"name": info["name"], "queue_id": queue_id, "running": True,
                           "stages_total": info.get("stages_total") or len({queue_info(e)["batch"]["stage"] for e in steps}),
                           "stages": []}
        from chaosgen.config.run_target import RunTargetError

        pins = {exp.pinned_infra_id for exp in steps}
        pin = next(iter(pins)) if len(pins) == 1 else None
        try:
            if len(pins) > 1:
                raise RunTargetError("the steps of one batch are pinned to different systems")
            with self.run_target(pin):
                return self._run_batch(steps, info, content_id)
        except RunTargetError as exc:
            return self._blocked_target(pin, exc, info.get("name"))
        finally:
            self._running_batch = None
            self._running_batch_names = set()
            self._batch_log["running"] = False

    def _run_batch(self, steps: List[ChaosExperiment], info: Dict[str, Any], content_id: str) -> Dict[str, Any]:
        from chaosgen.schemas.faults import scenario_content_id
        from chaosgen.storage.run_queue import QUEUED, queue_info, queue_stage

        if len(steps) != info["steps_total"]:
            return {"ran": False, "outcome": None,
                    "reason": f"Batch {info['name']} is incomplete: {len(steps)} of {info['steps_total']} steps "
                              "are in the queue. Send it again from the builder."}
        if any(queue_stage(exp) != QUEUED for exp in steps):
            return {"ran": False, "outcome": None, "reason": "A step changed since the batch was approved."}
        gap = int(info.get("gap_seconds", 30))
        stages: List[List[ChaosExperiment]] = []
        for exp in steps:
            if stages and queue_info(stages[-1][0])["batch"]["stage"] == queue_info(exp)["batch"]["stage"]:
                stages[-1].append(exp)
            else:
                stages.append([exp])
        results: List[Dict[str, Any]] = []
        stopped = None
        for number, group in enumerate(stages):
            exp, peers = group[0], group[1:]
            where = queue_info(exp)["batch"]
            if number and gap:
                deadline = time.time() + gap
                while time.time() < deadline and not self.cancellation_requested():
                    time.sleep(min(0.2, max(0.0, deadline - time.time())))
            if self.cancellation_requested():
                stopped = f"HALT before stage {where['stage']}"
                break
            index = next((i for i, item in enumerate(self.pending_experiments) if item is exp), None)
            if index is None:
                stopped = f"stage {where['stage']} was removed from the queue during the batch"
                break
            blocked = self._claim_peers(peers)
            if blocked:
                results.append({"stage": where["stage"], "step": 1, "name": exp.name, "target": _target(exp),
                                "mode": where["mode"], "run_id": None, "outcome": "BLOCKED", "reason": blocked})
                stopped = f"stage {where['stage']} ended BLOCKED"
                break
            self._parallel_peers = peers
            try:
                result = self.approve_and_run(index, expected_scenario_id=scenario_content_id(exp), batch_runner=True)
            finally:
                self._parallel_peers = []
            outcome = result.get("outcome") if result.get("ran") else "BLOCKED"
            meta = getattr(getattr(self, "last_verdict_report", None), "metadata", None) or {}
            if not result.get("ran") or meta.get("run_id") != self._run_id:
                meta = {}  # never show the evidence of an earlier stage
            run_id = self._run_id if result.get("ran") else None
            if run_id:
                self._batch_log["stages"].append({"stage": where["stage"], "run_id": run_id,
                                                  "steps": list(getattr(self, "_run_steps", None) or [exp])})
            failure = getattr(self, "_inject_failure", None) or {}
            if not run_id or failure.get("run_id") != run_id:
                failure = {}
            # A stage that failed to inject measured nothing: the failing step is ERROR with its error,
            # every other step of the stage did not run (any fault already applied was rolled back).
            failed_step = failure.get("step") or (exp.name if failure else None)

            def _failure_row(name: str) -> Dict[str, Any]:
                if name == failed_step:
                    return {"outcome": "ERROR", "reason": f"failed to inject: {failure.get('error')}"}
                return {"outcome": "NOT_RUN", "reason": f"not judged: {failed_step} failed to inject, so the stage stopped"}

            own = meta.get("main_outcome") if peers and outcome != "ABORTED" else None
            primary = _failure_row(exp.name) if failure else {"outcome": own or outcome or "INCONCLUSIVE",
                                                               "reason": result.get("reason")}
            results.append({"stage": where["stage"], "step": where["step"], "name": exp.name, "target": _target(exp),
                            "mode": where["mode"], "run_id": run_id, **primary,
                            "effect": (meta.get("effect") or {}).get("detail"),
                            "recovery": meta.get("recovery_status"), "cleanup": meta.get("cleanup_status")})
            judged = {row["name"]: row for row in meta.get("peers") or []}
            for peer in peers:
                row = judged.get(peer.name, {})
                if failure:
                    results.append({"stage": where["stage"], "step": queue_info(peer)["batch"]["step"],
                                    "name": peer.name, "target": _target(peer), "mode": where["mode"],
                                    "run_id": run_id, **_failure_row(peer.name), "effect": None, "recovery": None,
                                    "cleanup": meta.get("cleanup_status")})
                    continue
                results.append({"stage": where["stage"], "step": queue_info(peer)["batch"]["step"], "name": peer.name,
                                "target": _target(peer), "mode": where["mode"], "run_id": run_id,
                                # a halted run is aborted for every step, not only the primary
                                "outcome": "ABORTED" if outcome == "ABORTED" else (
                                    row.get("outcome") or ("INCONCLUSIVE" if run_id else "BLOCKED")),
                                "reason": None if run_id else result.get("reason"),
                                "effect": (row.get("effect") or {}).get("detail"), "recovery": row.get("recovery"),
                                "cleanup": meta.get("cleanup_status")})
            if self.cancellation_requested():
                stopped = f"HALT during stage {where['stage']}"
                break
            if outcome != "PASS":
                stopped = f"stage {where['stage']} ended {outcome or 'INCONCLUSIVE'}"
                break

        ran = {r["name"] for r in results if r["run_id"]} | {
            name for name in self._consumed_approvals if any(exp.name == name for exp in steps)}
        left = [exp for exp in steps if exp.name not in ran]
        if left:
            self._drop_batch_steps(left, f"batch {info['name']} stopped ({stopped}); this step did not run")
        if stopped is None:
            overall = "PASS"
        elif stopped.startswith("HALT"):
            overall = "ABORTED"
        else:
            overall = _worst([r["outcome"] for r in results if r["outcome"] not in ("PASS", "NOT_RUN")]) or "INCONCLUSIVE"
        self.logger.info("Batch %s finished: %s (%s)", info["name"], overall, stopped or "all stages passed")
        verdict = self._record_batch_verdict(info, content_id, overall, stopped, results, left)
        return {"ran": bool(ran), "outcome": overall, "batch": info["name"], "stages": results,
                "stopped": stopped, "not_run": [exp.name for exp in left], "verdict": verdict}

    def _record_batch_verdict(self, info: Dict[str, Any], content_id: str, overall: str, stopped: Optional[str],
                              results: List[Dict[str, Any]], left: List[ChaosExperiment]) -> Dict[str, Any]:
        """Saved and audited, so the batch result outlives the browser tab that armed it."""
        from datetime import datetime, timezone

        from chaosgen.advisor.report_store import save_batch_verdict
        from chaosgen.evaluation.batch_verdict import batch_verdict
        from chaosgen.storage.run_queue import queue_info

        not_run = [{"stage": queue_info(exp)["batch"]["stage"], "step": queue_info(exp)["batch"]["step"],
                    "mode": queue_info(exp)["batch"]["mode"], "name": exp.name, "target": _target(exp)}
                   for exp in left]
        verdict = batch_verdict(name=info["name"], content_id=content_id, outcome=overall, stopped=stopped,
                                rows=results, not_run=not_run)
        verdict["finished_at"] = datetime.now(timezone.utc).isoformat()
        verdict["armed_by"] = self._resolve_audit_actor()
        # which send this was, the system it ran on and the Catalog entry it was filled from: the entry's run history
        verdict.update(queue_id=info.get("queue_id"), infra_id=info.get("infra_id"),
                       source_template=info.get("source_template"), source_proposal=info.get("source_proposal"))
        try:
            save_batch_verdict(verdict)
        except Exception as exc:  # the run already happened; losing the summary file must not hide its result
            self.logger.error("Could not save the batch verdict: %s", exc)
            verdict["save_error"] = str(exc)
        self._audit_emit("batch_verdict", run_id=None, experiment_name=info["name"],
                         notes=f"batch {info['name']} content_id={content_id}: {verdict['headline']}")
        return verdict

    def enable_queue_persistence(self, path: Path) -> None:
        """Restore what was waiting. Nothing runs or resumes: Arm checks everything again."""
        from chaosgen.storage.run_queue import load_queue, queue_info

        with self._queue_lock:
            self.pending_experiments = load_queue(Path(path))
            self._queue_path = Path(path)
            for exp in self.pending_experiments:
                if queue_info(exp).get("db_id") is not None:
                    self._experiment_db_ids[exp.name] = queue_info(exp)["db_id"]
        if self.pending_experiments and self.state == "idle":
            self.submit_for_approval()

    def _save_queue(self) -> bool:
        path = getattr(self, "_queue_path", None)
        if path is None:
            return True
        from chaosgen.storage.run_queue import save_queue

        with self._queue_lock:
            try:
                save_queue(path, self._awaiting_approval())
                return True
            except Exception as exc:
                self.logger.error("Could not save the pending queue: %s", exc)
                return False

    def _waiting_item(self, index: int, expected_scenario_id: str) -> tuple[Optional[ChaosExperiment], Optional[str]]:
        from chaosgen.schemas.faults import scenario_content_id

        items = self.pending_experiments
        if not items:
            return None, "no pending experiments"
        if not 0 <= index < len(items):
            return None, f"invalid experiment index {index}"
        exp = items[index]
        if exp.name in self._consumed_approvals:
            return None, f"already approved this queue: {exp.name}"
        if scenario_content_id(exp) != expected_scenario_id:
            return None, "Scenario identity mismatch: the queue changed. Review the current scenario before confirming."
        return exp, None

    def approve_script(self, index: int, *, expected_scenario_id: str) -> Dict[str, Any]:
        """Gate 1: the script makes sense. Never injects. On a queued item it only rechecks readiness."""
        from chaosgen.evaluation.target_contract import has_target_verification
        from chaosgen.schemas.faults import scenario_content_id
        from chaosgen.storage.run_queue import QUEUED, queue_info, queue_stage
        from chaosgen.ucal.capability import annotate_experiments_readiness

        exp, error = self._waiting_item(index, expected_scenario_id)
        if error:
            return {"approved": False, "reason": error}
        if any(reason.startswith("Frozen Review draft") for reason in exp.readiness_reasons):
            return {"approved": False, "reason": "A Frozen Review draft is unvalidated and cannot be approved."}
        settings = self._cg_settings
        recheck = queue_stage(exp) == QUEUED
        check = exp.steady_state_check
        if not recheck and not check and settings is not None:
            check = settings.evaluation.criteria_for(
                namespace=exp.target.namespace or settings.inject.default_namespace, name=exp.target.name,
            )
        if not has_target_verification(check, exp.target.name):
            return {"approved": False,
                    "reason": "Set up this target's success check in the Catalog, then approve again."}
        exp.steady_state_check = check
        annotate_experiments_readiness([exp], settings=settings)
        if not recheck:
            exp._queue = {**queue_info(exp), "approved_id": scenario_content_id(exp)}
            self._audit_emit("script_approved", run_id=None, experiment_name=exp.name,
                             notes="script approved into the pending queue; nothing injected")
        self._save_queue()
        return {"approved": True, "injected": False, "scenario_id": scenario_content_id(exp)}

    def arm_and_run(self, index: int, *, expected_scenario_id: str) -> Dict[str, Any]:
        """Gate 2: run it now. Only content that was approved can be armed."""
        from chaosgen.storage.run_queue import QUEUED, queue_stage

        exp, error = self._waiting_item(index, expected_scenario_id)
        if error:
            return {"ran": False, "outcome": None, "reason": error}
        if queue_stage(exp) != QUEUED:
            return {"ran": False, "outcome": None,
                    "reason": "Arm blocked: this script is not approved. Approve it in Analyze first."}
        return self.approve_and_run(index, expected_scenario_id=expected_scenario_id)

    def reject_stage(self, stage: str) -> int:
        """Clear one gate's list and leave the other intact."""
        from chaosgen.storage.run_queue import queue_stage

        with self._queue_lock:
            removed = [exp for exp in self._awaiting_approval() if queue_stage(exp) == stage]
            self.pending_experiments = [
                exp for exp in self.pending_experiments if all(exp is not gone for gone in removed)
            ]
            self._save_queue()
        for exp in removed:
            self._audit_emit("rejected", run_id=None, experiment_name=exp.name, notes=f"removed from {stage}")
        if self.state == "pending_approval" and not self._awaiting_approval():
            self.reject_experiment()
        return len(removed)

    def approve_and_run(self, experiment_index: int = 0, *, expected_scenario_id: str | None = None,
                        batch_runner: bool = False) -> Dict[str, Any]:
        """Approve and run one pending experiment on the system it was pinned to (see run_target)."""
        from chaosgen.config.run_target import RunTargetError

        candidate = (self.pending_experiments[experiment_index]
                     if 0 <= experiment_index < len(self.pending_experiments) else None)
        pin = getattr(candidate, "pinned_infra_id", None)
        try:
            with self.run_target(pin):
                return self._approve_and_run(experiment_index, expected_scenario_id=expected_scenario_id,
                                             batch_runner=batch_runner)
        except RunTargetError as exc:
            return self._blocked_target(pin, exc, getattr(candidate, "name", None))

    def _approve_and_run(self, experiment_index: int = 0, *, expected_scenario_id: str | None = None,
                         batch_runner: bool = False) -> Dict[str, Any]:
        """Approve a specific pending experiment and execute it.

        Returns a small outcome dict for GUI toast honesty (ran/outcome/reason). A batch step runs
        only from the batch runner, which keeps its stages in order.
        """
        if not batch_runner and 0 <= experiment_index < len(self.pending_experiments):
            from chaosgen.storage.run_queue import queue_info

            batch = queue_info(self.pending_experiments[experiment_index]).get("batch")
            if batch:
                return {"ran": False, "outcome": None,
                        "reason": f"This step belongs to batch {batch['name']}. Arm the batch, not one step."}
        if expected_scenario_id is None:
            self._audit_emit(
                "approval_identity_unchecked",
                path_used=self._audit_path_override or "ai_hitl",
                run_id=None,
                experiment_name=None,
                notes=f"Legacy index-only approval requested; index={experiment_index}; fingerprint absent. Identity is not authorization.",
            )
        if not self.pending_experiments:
            self.logger.warning("No pending experiments to approve.")
            return {"ran": False, "outcome": None, "reason": "no pending experiments"}

        if experiment_index >= len(self.pending_experiments):
            self.logger.error("Invalid experiment index: %d", experiment_index)
            return {
                "ran": False,
                "outcome": None,
                "reason": f"invalid experiment index {experiment_index}",
            }

        # --- START MODIFICATION ---
        # After a prior run the FSM is idle while pending_experiments may still
        # hold the rest of the AI queue. Re-enter pending_approval before approve.
        if self.state == "idle":
            self.submit_for_approval()
        if self.state != "pending_approval":
            self.logger.error(
                "Cannot approve_experiment from state %s (need pending_approval).",
                self.state,
            )
            return {
                "ran": False,
                "outcome": None,
                "reason": f"invalid state {self.state}",
            }
        # --- END MODIFICATION ---

        # --- START MODIFICATION ---
        # MS-Q0: block if Active Connect infra_id ≠ pin stamped at stage.
        candidate = self.pending_experiments[experiment_index]
        if expected_scenario_id is not None:
            from chaosgen.schemas.faults import scenario_content_id
            if scenario_content_id(candidate) != expected_scenario_id:
                return {"ran": False, "outcome": None,
                        "reason": "Scenario identity mismatch: the queue changed. Review the current scenario before confirming."}
        pinned = getattr(candidate, "pinned_infra_id", None)
        if pinned:
            try:
                from chaosgen.config.infra_id import resolve_infra_id_from_settings

                active = resolve_infra_id_from_settings(self._cg_settings)
            except Exception:
                active = None
            if active != pinned:
                reason = (
                    f"infra_id pin mismatch: experiment pinned to {pinned!r} but "
                    f"Active Connect is {active!r}. Switch Active back to the pinned "
                    f"profile in Settings before approve (MS-Q0 block-only)."
                )
                self.logger.warning(reason)
                return {"ran": False, "outcome": None, "reason": reason}
        # --- END MODIFICATION ---

        # MODIFIED: enforce the same target-specific baseline contract in the
        # execution path as in GET /pending; direct callers cannot bypass UI.
        from chaosgen.evaluation.target_contract import has_target_verification

        if not has_target_verification(getattr(candidate, "steady_state_check", None), candidate.target.name):
            reason = "Arm blocked: target-specific steady-state criteria missing"
            self.logger.warning(reason)
            return {"ran": False, "outcome": None, "reason": reason}

        # --- START MODIFICATION ---
        # Lab Mesh PR2: recheck capability immediately before inject; refuse if not ready.
        from chaosgen.ucal.capability import annotate_experiments_readiness

        annotate_experiments_readiness(
            [candidate],
            settings=self._cg_settings,
        )
        state = getattr(candidate, "readiness_state", None) or "ready"
        if state != "ready":
            reasons = list(getattr(candidate, "readiness_reasons", None) or [])
            reason = (
                f"Arm blocked: readiness_state={state!r}. "
                + ("; ".join(reasons) if reasons else "Prepare environment or wait for adapter.")
            )
            self.logger.warning(reason)
            return {"ran": False, "outcome": None, "reason": reason}
        # Lab Mesh PR3: atomic run-claim vs tearing_down (shared session mutex).
        mesh_gate = self._mesh_gate()
        claimed, mesh_block = self._claim_mesh_run()
        if mesh_block:
            reason = f"Arm blocked: {mesh_block}"
            self.logger.warning(reason)
            return {"ran": False, "outcome": None, "reason": reason}

        try:
            # Clear stale PASS from a previous run before this approve cycle.
            self.last_outcome = None
            self.current_experiment = candidate
            self._current_experiment_db_id = self._experiment_db_ids.get(
                self.current_experiment.name
            )
            # --- START MODIFICATION ---
            # Anti-reapprove: consume experiment name before FSM inject path.
            name = self.current_experiment.name
            with self._queue_lock:
                if name in self._consumed_approvals:
                    self.logger.warning("Already approved this queue: %s", name)
                    return {
                        "ran": False,
                        "outcome": None,
                        "reason": f"already approved this queue: {name}",
                    }
                if all(item is not candidate for item in self.pending_experiments):
                    # removed or refreshed while the readiness probes ran
                    return {"ran": False, "outcome": None,
                            "reason": "Scenario identity mismatch: the queue changed while it was being checked."}
                self._consumed_approvals.add(name)
                if not self._save_queue():
                    # without this save a restart could offer an already injected run again
                    self._consumed_approvals.discard(name)
                    return {"ran": False, "outcome": None, "reason": "Arm blocked: the pending queue could not be saved"}
            # --- END MODIFICATION ---
            self.logger.info("Approved experiment: %s", self.current_experiment.name)
            # A1/A4: the approval decision is its own audit row; inject events that
            # follow carry the same run_id.
            self._audit_path = "ai_hitl"
            # Fresh run_id per Approve so multi-scenario HITL does not share one id.
            # Lab runners (PR5 live) may pin run_id before apply for ownership cleanup.
            lab_pinned = getattr(self, "_lab_pinned_run_id", None)
            if lab_pinned:
                self._run_id = str(lab_pinned)
            else:
                self._run_id = str(uuid.uuid4())
            self._active_run_started_at = time.time()
            # "approved" stays the permission to inject: attestation and lab admission read it.
            self._audit_emit("approved")
            self.approve_experiment()
            return {
                "ran": True,
                "outcome": self.last_outcome,
                "experiment": self.current_experiment.name
                if self.current_experiment
                else None,
                "reason": getattr(self, "_refusal_reason", None),
            }
        finally:
            if claimed and mesh_gate is not None:
                mesh_gate.release_run_claim()
        # --- END MODIFICATION ---

    def reject_all(self) -> None:
        """Reject all pending experiments and return to idle."""
        if self.state == 'pending_approval':
            self.logger.info("Rejected %d pending experiments.", len(self.pending_experiments))
            self._audit_emit(
                "rejected",
                path_used=self._audit_path_override or "ai_hitl",
                run_id=None,
                experiment_name=(
                    self.pending_experiments[0].name
                    if self.pending_experiments
                    else None
                ),
                notes=f"{len(self.pending_experiments)} experiment(s) rejected",
            )
            self.reject_experiment()

    def reject_pending_at(self, experiment_index: int = 0) -> bool:
        """Reject a specific pending experiment from the queue.

        If it was the last experiment in pending_experiments, transitions FSM to idle.
        Returns True if removed, False if index invalid or queue empty.
        """
        if not self.pending_experiments:
            self.logger.warning("No pending experiments to reject.")
            return False

        if experiment_index < 0 or experiment_index >= len(self.pending_experiments):
            self.logger.error("Invalid experiment index to reject: %d", experiment_index)
            return False

        with self._queue_lock:
            exp = self.pending_experiments.pop(experiment_index)
            self._consumed_approvals.discard(exp.name)
            self._experiment_db_ids.pop(exp.name, None)
            self._save_queue()

        self._audit_emit(
            "rejected",
            path_used=self._audit_path_override or "ai_hitl",
            run_id=None,
            experiment_name=exp.name,
            notes=f"experiment '{exp.name}' rejected by operator",
        )
        self.logger.info("Rejected pending experiment [%d]: %s", experiment_index, exp.name)

        if not self._awaiting_approval() and self.state == "pending_approval":
            self.reject_experiment()
        return True

    def _awaiting_approval(self) -> List[ChaosExperiment]:
        consumed = self._consumed_approvals
        return [exp for exp in self.pending_experiments if exp.name not in consumed]

    def _clear_pending(self) -> None:
        """Clear the pending experiments queue."""
        self.pending_experiments = []
        self._save_queue()
        self.pending_report = None
        self._current_experiment_db_id = None
        self._experiment_db_ids = {}
        # MODIFIED: reject/clear queue also resets anti-reapprove tokens
        self._consumed_approvals = set()
        # MODIFIED: Stage 2c — reject→idle clears Dashboard elapsed clock
        self._active_run_started_at = None

    def get_pending_experiments(self) -> List[ChaosExperiment]:
        """Return the list of experiments awaiting approval."""
        return list(self.pending_experiments)

    # --- AI Scenario Refinement ---

    def refine_scenario(
        self,
        experiment_index: int,
        refinement_prompt: str,
        context: "Optional[Any]" = None,
    ) -> Optional[ChaosExperiment]:
        """
        Re-generate a pending experiment using the user's natural-language
        refinement instruction. The refined experiment replaces the original
        in pending_experiments and remains in pending_approval for re-review.

        Args:
            experiment_index: Index into self.pending_experiments.
            refinement_prompt: Natural-language instruction, e.g.
                "target only the payment service" or "increase duration to 2 minutes".
            context: Optional ScenarioContext from the original generation run.
                     Used to preserve architecture-specific system prompt.

        Returns:
            The refined ChaosExperiment on success, or None on failure.

        The state machine remains in pending_approval — the user must
        explicitly call approve_and_run() again after reviewing the refinement.
        """
        if not self.pending_experiments:
            self.logger.warning("refine_scenario: no pending experiments.")
            return None

        if experiment_index >= len(self.pending_experiments):
            self.logger.error("refine_scenario: invalid index %d", experiment_index)
            return None

        original = self.pending_experiments[experiment_index]
        self.logger.info(
            "Refining experiment '%s' with instruction: %s",
            original.name,
            refinement_prompt,
        )

        try:
            from chaosgen.advisor.llm_advisor import LLMAdvisor
            from chaosgen.schemas.scenarios import AnomalySummary, AnomalySeverity

            advisor = LLMAdvisor()

            # Synthesise a pseudo-AnomalySummary that encodes the refinement request
            refinement_summary = AnomalySummary(
                source_cluster_id=experiment_index,
                severity=AnomalySeverity.MEDIUM,
                description=(
                    f"REFINEMENT REQUEST for experiment '{original.name}': "
                    f"{refinement_prompt}. "
                    f"Original target: {original.target.name}. "
                    f"Original faults: {[f.fault_type.value for f in original.faults]}."
                ),
                dominant_features=[refinement_prompt],
                affected_services=[original.target.name],
            )

            hypotheses = advisor.interpret_anomalies(
                summaries=[refinement_summary],
                context=context,
            )

            if not hypotheses:
                self.logger.warning("Refinement produced no hypotheses — keeping original.")
                return None

            # Re-run through ScenarioGenerator to produce a proper ChaosExperiment
            from chaosgen.advisor.scenario_generator import ScenarioGenerator
            generator = ScenarioGenerator()
            refined_experiments = generator.generate(hypotheses)

            if not refined_experiments:
                self.logger.warning("Refinement generator produced no experiments — keeping original.")
                return None

            refined = refined_experiments[0]
            # Preserve the original name to make HITL review traceable
            refined.name = f"{original.name} (refined)"
            # --- START MODIFICATION ---
            # MS-Q0: refinement must not drop the stage-time Connect pin.
            pin = getattr(original, "pinned_infra_id", None)
            if pin and not getattr(refined, "pinned_infra_id", None):
                refined = refined.model_copy(update={"pinned_infra_id": pin})
            # --- END MODIFICATION ---

            from chaosgen.storage.run_queue import queue_info

            # an edit always needs approval again
            refined._queue = {**queue_info(original), "approved_id": None, "base_name": refined.name}
            self.pending_experiments[experiment_index] = refined
            self._save_queue()
            self.logger.info("Refinement complete: '%s'", refined.name)
            return refined

        except Exception as exc:
            self.logger.error("Refinement failed: %s", exc)
            return None
