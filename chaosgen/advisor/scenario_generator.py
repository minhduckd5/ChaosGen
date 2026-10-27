import logging
from typing import Dict, List, Optional

from chaosgen.schemas.faults import (
    ChaosExperiment,
    FaultSpec,
    FaultType,
    NetworkFaultSpec,
    ProcessFaultSpec,
    ResourceFaultSpec,
    TargetSpec,
    TargetType,
)
from chaosgen.schemas.scenarios import (
    FaultHypothesis,
    ScenarioComplexityIndex,
)
from chaosgen.safety.governance import BlastRadiusController, SafetyPolicy

logger = logging.getLogger(__name__)


class ScenarioGenerator:
    """
    Maps LLM-generated FaultHypotheses into executable ChaosExperiment
    objects, enforcing confidence thresholds and blast radius safety.
    """

    def __init__(
        self,
        safety_policy: Optional[SafetyPolicy] = None,
        confidence_threshold: float = 0.6,
        preferred_inject_targets: Optional[List[str]] = None,
        lab_cpu_profile: str | None = None,
    ):
        self.confidence_threshold = confidence_threshold
        self.blast_radius = BlastRadiusController(safety_policy)
        from chaosgen.advisor.lab_cpu_profile import PROFILE
        if lab_cpu_profile not in (None, PROFILE):
            raise ValueError("Unknown lab CPU profile")
        self.lab_cpu_profile = lab_cpu_profile
        self.evidence_contexts = {}
        self.eligibility_rejections = {}
        # MODIFIED: ordered prefer list for demo narrative (empty = LLM order)
        self.preferred_inject_targets = [
            t.strip() for t in (preferred_inject_targets or []) if t and str(t).strip()
        ]

    def generate(
        self,
        hypotheses: List[FaultHypothesis],
        available_targets: Optional[Dict[str, TargetSpec]] = None,
    ) -> List[ChaosExperiment]:
        """
        Convert validated hypotheses into ChaosExperiment objects.
        Low-confidence hypotheses are dropped; unsafe experiments are rejected.
        """
        accepted = self._filter_by_confidence(hypotheses)
        accepted = self._prefer_target_order(accepted)
        experiments: List[ChaosExperiment] = []

        for hyp in accepted:
            try:
                target = self._resolve_target(hyp.target_hint, available_targets)
                if self.lab_cpu_profile:
                    from chaosgen.advisor.lab_cpu_profile import profile_fault
                    fault = profile_fault()
                else:
                    fault = self._map_hypothesis_to_fault(hyp)
                experiment = ChaosExperiment(
                    name=f"ai-{hyp.fault_type.value}-{hyp.target_hint}",
                    description=hyp.rationale,
                    target=target,
                    faults=[fault],
                    # Operator-side Prom default via orchestrator._default_steady_state
                    # when None (not cluster DNS http://{hint}:8080/health).
                    steady_state_check=None,
                    rollback=True,
                )
                self.blast_radius.validate_experiment(experiment)
                if self.lab_cpu_profile:
                    from chaosgen.advisor.lab_cpu_profile import BACKEND, validate_lab_cpu_experiment
                    validate_lab_cpu_experiment(experiment, backend=BACKEND)
                experiments.append(experiment)
                logger.info(
                    "Generated experiment '%s' (SCI=%.3f)",
                    experiment.name,
                    self.compute_sci(experiment).compute(),
                )
            except ValueError as e:
                logger.warning("Safety rejected hypothesis for '%s': %s",
                               hyp.target_hint, e)
            except Exception as e:
                logger.error("Failed to generate experiment from hypothesis: %s", e)

        return experiments

    def _prefer_target_order(
        self, hypotheses: List[FaultHypothesis]
    ) -> List[FaultHypothesis]:
        """Stable-sort so preferred_inject_targets appear first (demo pin)."""
        if not self.preferred_inject_targets:
            return hypotheses
        rank = {
            name.lower(): idx
            for idx, name in enumerate(self.preferred_inject_targets)
        }

        def _key(hyp: FaultHypothesis) -> tuple[int, str]:
            hint = (hyp.target_hint or "").lower()
            return (rank.get(hint, 10_000), hint)

        ordered = sorted(hypotheses, key=_key)
        if ordered and rank:
            top = ordered[0].target_hint
            if (top or "").lower() in rank:
                logger.info(
                    "preferred_inject_targets active; leading experiment target=%s",
                    top,
                )
        return ordered

    def _filter_by_confidence(
        self, hypotheses: List[FaultHypothesis]
    ) -> List[FaultHypothesis]:
        """Drop hypotheses below the confidence threshold."""
        accepted = []
        for hyp in hypotheses:
            if self.lab_cpu_profile:
                from chaosgen.advisor.lab_cpu_profile import CpuLatencyEvidence, fingerprint
                key = fingerprint(hyp)
                context = self.evidence_contexts.get(key)
                reason = context.rejection(hyp) if isinstance(context, CpuLatencyEvidence) else 'MISSING_BOUND_EVIDENCE'
                if reason:
                    self.eligibility_rejections[key] = reason
                    logger.info("NOT_ELIGIBLE: %s", reason)
                else:
                    self.eligibility_rejections.pop(key, None)
                    accepted.append(hyp)
            elif hyp.confidence >= self.confidence_threshold:
                accepted.append(hyp)
            else:
                logger.info(
                    "SKIPPED_LOW_CONFIDENCE: cluster=%d, fault=%s, confidence=%.2f < %.2f, rationale='%s'",
                    hyp.source_cluster_id,
                    hyp.fault_type.value,
                    hyp.confidence,
                    self.confidence_threshold,
                    hyp.rationale,
                )
        return accepted

    @staticmethod
    def _map_hypothesis_to_fault(hyp: FaultHypothesis) -> FaultSpec:
        """Compile a declarative hypothesis with bounded policy defaults."""
        duration = "30s"

        if hyp.fault_type == FaultType.NETWORK_LATENCY:
            return NetworkFaultSpec(
                fault_type=hyp.fault_type,
                duration=duration,
                latency="100ms",
                jitter="10ms",
                loss_percentage=0,
            )
        elif hyp.fault_type == FaultType.PACKET_LOSS:
            return NetworkFaultSpec(
                fault_type=hyp.fault_type,
                duration=duration,
                loss_percentage=10,
            )
        elif hyp.fault_type == FaultType.RESOURCE_EXHAUSTION:
            return ResourceFaultSpec(
                fault_type=hyp.fault_type,
                duration=duration,
                cpu_percent=80,
                memory_percent=None,
            )
        elif hyp.fault_type in (FaultType.PROCESS_KILL, FaultType.SERVICE_FAILURE):
            return ProcessFaultSpec(
                fault_type=hyp.fault_type,
                duration=duration,
                signal="SIGKILL",
                grace_period=0,
            )
        else:
            return FaultSpec(fault_type=hyp.fault_type, duration=duration)

    @staticmethod
    def _resolve_target(
        hint: str,
        available_targets: Optional[Dict[str, TargetSpec]],
    ) -> TargetSpec:
        """Resolve a service name hint into a concrete TargetSpec."""
        if available_targets and hint in available_targets:
            return available_targets[hint]

        return TargetSpec(
            type=TargetType.SERVICE,
            name=hint,
            namespace="default",
        )

    @staticmethod
    def compute_sci(experiment: ChaosExperiment) -> ScenarioComplexityIndex:
        """Compute the Scenario Complexity Index for an experiment."""
        fault_types = {f.fault_type for f in experiment.faults}
        return ScenarioComplexityIndex(
            fault_cardinality=len(fault_types),
            target_diversity=1,
            temporal_stages=len(experiment.faults),
            blast_radius_percent=0.0,
            causal_chain_depth=1,
        )
