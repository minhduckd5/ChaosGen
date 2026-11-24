"""Single materialization boundary from declarative hypotheses to runnable scenarios."""

from __future__ import annotations

import hashlib
import subprocess

from chaosgen.advisor.scenario_generator import ScenarioGenerator
from chaosgen.advisor.target_inventory import KubernetesInventory
from chaosgen.config.infra_id import resolve_infra_id_from_settings
from chaosgen.evaluation.target_contract import has_target_verification
from chaosgen.schemas.faults import ChaosExperiment, TargetSpec, ResourceFaultSpec
from chaosgen.schemas.scenarios import (
    CompileStatus,
    FaultHypothesis,
    ScenarioCompileResult,
)
from chaosgen.ucal.capability import annotate_experiments_readiness


class RunnableScenarioCompiler:
    """Materialize, probe, and return only scenarios that are currently Arm-ready."""

    def __init__(self, *, settings, generator: ScenarioGenerator) -> None:
        self.settings = settings
        self.generator = generator

    def compile_batch(
        self,
        hypotheses: list[FaultHypothesis],
        *,
        available_targets: dict[str, TargetSpec] | None = None,
    ) -> tuple[list[ScenarioCompileResult], list[ChaosExperiment], list[FaultHypothesis]]:
        results: list[ScenarioCompileResult] = []
        ready_experiments: list[ChaosExperiment] = []
        ready_hypotheses: list[FaultHypothesis] = []
        for hypothesis in hypotheses:
            result, experiment = self.compile_one(
                hypothesis, available_targets=available_targets
            )
            results.append(result)
            if experiment is not None and result.status == CompileStatus.READY:
                ready_experiments.append(experiment)
                ready_hypotheses.append(hypothesis)
        return results, ready_experiments, ready_hypotheses

    def compile_one(
        self,
        hypothesis: FaultHypothesis,
        *,
        available_targets: dict[str, TargetSpec] | None = None,
    ) -> tuple[ScenarioCompileResult, ChaosExperiment | None]:
        # MODIFIED: Always resolve current inventory; caller hints are scope, not proof.
        try:
            snapshot = self._snapshot_for(hypothesis, available_targets)
            target = snapshot.target()
        except (ValueError, KeyError, OSError, TimeoutError, subprocess.SubprocessError) as exc:
            return self._result(hypothesis, CompileStatus.UNRESOLVED_TARGET,
                                f"Target inventory unavailable: {type(exc).__name__}"), None
        if target is None:
            return self._result(
                hypothesis,
                CompileStatus.UNRESOLVED_TARGET,
                "No verified target mapping for the logical target",
            ), None

        experiments = self.generator.generate(
            [hypothesis], {hypothesis.target_hint: target}
        )
        if not experiments:
            return self._result(
                hypothesis,
                CompileStatus.UNSUPPORTED_FAULT,
                "Fault/target pair was rejected by compiler safety policy",
                target=target,
            ), None

        experiment = experiments[0]
        experiment.target_snapshot = snapshot.model_dump(mode="json")
        experiment.compile_revision = snapshot.identity_hash
        experiment.pinned_infra_id = resolve_infra_id_from_settings(self.settings)
        experiment.steady_state_check = self.settings.evaluation.criteria_for(
            namespace=target.namespace or self.settings.inject.default_namespace,
            name=target.name,
        )
        if not has_target_verification(experiment.steady_state_check, target.name):
            return self._result(
                hypothesis,
                CompileStatus.OPERATOR_ACTION_REQUIRED,
                "Target-specific steady-state criteria are missing",
                target=target,
                scenario_name=experiment.name,
            ), None

        if any(isinstance(fault, ResourceFaultSpec) and fault.cpu_cores is not None
               for fault in experiment.faults):
            from chaosgen.advisor.lab_cpu_profile import BACKEND, validate_lab_cpu_experiment
            try:
                validate_lab_cpu_experiment(experiment, backend=BACKEND)
            except ValueError as exc:
                return self._result(hypothesis, CompileStatus.UNSUPPORTED_FAULT, str(exc), target=target), None
            return self._result(hypothesis, CompileStatus.REQUIRES_SETUP,
                                "Absolute CPU contract valid; lab-helper bridge and live admission missing",
                                target=target, scenario_name=experiment.name), None

        annotate_experiments_readiness([experiment], settings=self.settings)
        state = experiment.readiness_state or "missing_adapter"
        reason = "; ".join(experiment.readiness_reasons) or state
        status = self._map_readiness(state, reason)
        result = self._result(
            hypothesis,
            status,
            reason,
            target=target,
            scenario_name=experiment.name,
        )
        if status == CompileStatus.REQUIRES_SETUP:
            result.setup_requirement_id = self._setup_requirement_id(hypothesis, target)
        return result, experiment if status == CompileStatus.READY else None

    def _snapshot_for(
        self,
        hypothesis: FaultHypothesis,
        available_targets: dict[str, TargetSpec] | None,
    ):
        # MODIFIED: No TargetType.SERVICE/default selector synthesized from LLM text.
        profile = self.settings.connect.kubernetes
        infra_id = resolve_infra_id_from_settings(self.settings)
        if not infra_id or not infra_id.startswith("connect-kubernetes"):
            raise ValueError("No supported inventory resolver for active Connect")
        hinted = (available_targets or {}).get(hypothesis.target_hint)
        namespace = hinted.namespace if hinted else profile.default_namespace
        if not namespace:
            raise ValueError("Explicit inventory namespace required")
        inventory = KubernetesInventory(kubeconfig=profile.kubeconfig, context=profile.context,
                                        connect_id=infra_id)
        return inventory.resolve(hypothesis.target_hint, namespace)

    @staticmethod
    def _map_readiness(state: str, reason: str) -> CompileStatus:
        if state == "ready":
            return CompileStatus.READY
        if state == "missing_adapter":
            return CompileStatus.UNSUPPORTED_CAPABILITY
        if state == "insufficient_permissions":
            return CompileStatus.OPERATOR_ACTION_REQUIRED
        lowered = reason.lower()
        if "target" in lowered and ("selector" in lowered or "pod" in lowered):
            return CompileStatus.UNRESOLVED_TARGET
        if "role" in lowered or "criteria" in lowered:
            return CompileStatus.OPERATOR_ACTION_REQUIRED
        return CompileStatus.REQUIRES_SETUP

    def _result(
        self,
        hypothesis: FaultHypothesis,
        status: CompileStatus,
        reason: str,
        *,
        target: TargetSpec | None = None,
        scenario_name: str | None = None,
    ) -> ScenarioCompileResult:
        return ScenarioCompileResult(
            candidate_id=hypothesis.source_cluster_id,
            status=status,
            reason=reason,
            scenario_name=scenario_name,
            target_name=target.name if target else hypothesis.target_hint,
            target_namespace=target.namespace if target else None,
            fault_type=hypothesis.fault_type,
            source_fingerprint=resolve_infra_id_from_settings(self.settings),
        )

    def _setup_requirement_id(
        self, hypothesis: FaultHypothesis, target: TargetSpec
    ) -> str:
        raw = "|".join(
            [
                str(hypothesis.source_cluster_id),
                hypothesis.fault_type.value,
                target.namespace or "default",
                target.name,
                resolve_infra_id_from_settings(self.settings) or "unbound",
            ]
        )
        return "setup-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
