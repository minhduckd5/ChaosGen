"""
Shared advisor pipeline orchestrator (P4 — Pipeline CLI Integration).

Single entry point wiring P1 gatekeeper → P2 describer → downstream filter →
LLM interpret → scenario generation. Used by CLI, GUI, and ``ChaosAdvisor``.
"""

from __future__ import annotations

import logging
from typing import Dict, List, Optional, TYPE_CHECKING

from chaosgen.advisor.chaos_eligibility import apply_chaos_eligibility
from chaosgen.advisor.compiler import RunnableScenarioCompiler
from chaosgen.advisor.context_builder import ScenarioContext
from chaosgen.advisor.llm_advisor import LLMAdvisor, build_provider
from chaosgen.advisor.manifest_writer import ManifestWriter
from chaosgen.advisor.scenario_describer import ScenarioDescriber
from chaosgen.advisor.scenario_generator import ScenarioGenerator
from chaosgen.config.settings import ChaosGenSettings
from chaosgen.ml.gatekeeper import IncidentGatekeeper
from chaosgen.schemas.faults import TargetSpec
from chaosgen.schemas.incidents import IncidentCandidate, IncidentVerdict
from chaosgen.schemas.scenarios import (
    AdvisorReport,
    AnomalyCluster,
    AnomalySeverity,
    AnomalySummary,
    FaultHypothesis,
    CompileStatus,
    ScenarioCompileResult,
    ScenarioKnowledgeState,
    UnknownScenarioDescription,
)

if TYPE_CHECKING:
    from chaosgen.storage.history import HistoryStore

logger = logging.getLogger(__name__)

_SEVERITY_NUMERIC: Dict[AnomalySeverity, float] = {
    AnomalySeverity.LOW: 0.25,
    AnomalySeverity.MEDIUM: 0.50,
    AnomalySeverity.HIGH: 0.75,
    AnomalySeverity.CRITICAL: 1.0,
}


def filter_chaos_descriptions(
    descriptions: List[UnknownScenarioDescription],
) -> List[UnknownScenarioDescription]:
    """Return only LLM-described incidents eligible for chaos generation."""
    return [
        d
        for d in descriptions
        if d.knowledge_state == ScenarioKnowledgeState.DESCRIBED
        and not d.metadata.get("describe_fallback")
    ]


def summaries_for_chaos(
    summaries: List[AnomalySummary],
    chaos_descriptions: List[UnknownScenarioDescription],
) -> List[AnomalySummary]:
    """Restrict anomaly summaries to clusters that survived the describe filter."""
    cluster_ids = {d.source_incident_id for d in chaos_descriptions}
    return [s for s in summaries if s.source_cluster_id in cluster_ids]


def hypotheses_with_verified_source_target(
    hypotheses: List[FaultHypothesis],
    summaries: List[AnomalySummary],
) -> List[FaultHypothesis]:
    """Keep only hypotheses targeting the service attributed to their anomaly."""
    # MODIFIED: source_cluster_id is assigned by our code, but target_hint is
    # supplied by the LLM. Reject cross-cluster target swaps before generation.
    source_targets = {
        summary.source_cluster_id: summary.service_name.strip().lower()
        for summary in summaries
        if summary.service_name and summary.service_name.strip()
    }
    accepted: List[FaultHypothesis] = []
    for hypothesis in hypotheses:
        expected = source_targets.get(hypothesis.source_cluster_id)
        actual = (hypothesis.target_hint or "").strip().lower()
        if expected and actual == expected:
            accepted.append(hypothesis)
        else:
            logger.warning(
                "Rejecting hypothesis with unverified source target: cluster=%s "
                "target=%r expected=%r",
                hypothesis.source_cluster_id,
                hypothesis.target_hint,
                expected,
            )
    return accepted


def experiments_from_describe_fallback(
    descriptions: List[UnknownScenarioDescription],
    summaries: List[AnomalySummary],
) -> tuple[list, list]:
    """
    REAL/CHRONIC incidents whose describe step fell back still get a conservative
    HITL experiment. Labeled describe_fallback — never auto-injected.
    """
    return _experiments_from_descriptions(
        descriptions,
        summaries,
        only_fallback=True,
        name_prefix="fallback",
        confidence=0.35,
        rationale_builder=lambda service, desc: (
            f"Conservative HITL probe from describe fallback on {service}. "
            f"LLM describe did not produce a trusted description "
            f"({str((desc.metadata or {}).get('failure_reason') or 'describe fallback')[:240]})."
        ),
    )


def experiments_from_described(
    descriptions: List[UnknownScenarioDescription],
    summaries: List[AnomalySummary],
) -> tuple[list, list]:
    """
    Trusted DESCRIBED incidents when LLM interpret/generate yields zero experiments
    (e.g. reasoning model returns <think> instead of FaultHypothesis JSON).
    """
    return _experiments_from_descriptions(
        descriptions,
        summaries,
        only_fallback=False,
        name_prefix="described",
        confidence=None,
        rationale_builder=lambda service, desc: (
            f"HITL probe from trusted description on {service}: "
            f"{(desc.root_cause_hypothesis or desc.title or 'described incident')[:240]}"
        ),
    )


def _experiments_from_descriptions(
    descriptions: List[UnknownScenarioDescription],
    summaries: List[AnomalySummary],
    *,
    only_fallback: bool,
    name_prefix: str,
    confidence: float | None,
    rationale_builder,
) -> tuple[list, list]:
    from chaosgen.schemas.faults import (
        ChaosExperiment,
        FaultType,
        NetworkFaultSpec,
        ProcessFaultSpec,
        ResourceFaultSpec,
        TargetSpec,
        TargetType,
    )
    from chaosgen.schemas.scenarios import FaultHypothesis

    summary_by_cluster = {s.source_cluster_id: s for s in summaries}
    experiments: list = []
    hypotheses: list = []
    for desc in descriptions:
        is_fallback = bool((desc.metadata or {}).get("describe_fallback"))
        if only_fallback and not is_fallback:
            continue
        if not only_fallback and is_fallback:
            continue
        summary = summary_by_cluster.get(desc.source_incident_id)
        service = (summary.service_name if summary else None) or "unknown"
        fault_type = desc.suggested_fault_type
        if not isinstance(fault_type, FaultType):
            try:
                fault_type = FaultType(str(fault_type))
            except ValueError:
                fault_type = FaultType.NETWORK_LATENCY
        duration = "30s"
        if fault_type in (FaultType.NETWORK_LATENCY, FaultType.PACKET_LOSS):
            fault = NetworkFaultSpec(
                fault_type=fault_type,
                duration=duration,
                latency="200ms" if fault_type == FaultType.NETWORK_LATENCY else None,
                loss_percentage=10.0 if fault_type == FaultType.PACKET_LOSS else None,
            )
        elif fault_type == FaultType.RESOURCE_EXHAUSTION:
            fault = ResourceFaultSpec(
                fault_type=fault_type, duration=duration, cpu_percent=50
            )
        else:
            fault = ProcessFaultSpec(fault_type=fault_type, duration=duration)
        rationale = rationale_builder(service, desc)
        conf = (
            float(confidence)
            if confidence is not None
            else max(0.4, min(float(desc.confidence or 0.5), 0.85))
        )
        hypotheses.append(
            FaultHypothesis(
                fault_type=fault_type,
                target_hint=service,
                rationale=rationale,
                confidence=conf,
                source_cluster_id=desc.source_incident_id,
            )
        )
        safe = "".join(ch if ch.isalnum() or ch in ".-" else "-" for ch in service)[:40]
        experiments.append(
            ChaosExperiment(
                name=f"{name_prefix}-{safe}-c{desc.source_incident_id}"[:80],
                description=rationale,
                target=TargetSpec(
                    type=TargetType.SERVICE, name=service, namespace="default"
                ),
                faults=[fault],
                rollback=True,
            )
        )
    return experiments, hypotheses


def _bypass_candidates(
    clusters: List[AnomalyCluster],
    summaries: List[AnomalySummary],
    window_hours: float,
) -> List[IncidentCandidate]:
    """Synthetic ELIGIBLE candidates when --skip-gatekeeper is enabled (debug only)."""
    summary_by_cluster = {s.source_cluster_id: s for s in summaries}
    candidates: List[IncidentCandidate] = []
    for cluster in clusters:
        summary = summary_by_cluster.get(cluster.cluster_id)
        service = (
            cluster.affected_services[0]
            if cluster.affected_services
            else (summary.service_name if summary else None)
        )
        frequency = cluster.sample_count / window_hours if window_hours > 0 else 0.0
        candidates.append(
            IncidentCandidate(
                cluster_id=cluster.cluster_id,
                frequency=round(frequency, 4),
                severity=_SEVERITY_NUMERIC.get(cluster.severity, 0.5),
                log_correlated=False,
                service_target=service,
                metadata={"skip_gatekeeper": True},
                verdict=IncidentVerdict.ELIGIBLE,
                rationale="skip-gatekeeper debug bypass",
            )
        )
    return candidates


def run_advisor_pipeline(
    clusters: List[AnomalyCluster],
    summaries: List[AnomalySummary],
    *,
    settings: ChaosGenSettings,
    lookback_hours: float,
    context: Optional[ScenarioContext] = None,
    skip_gatekeeper: bool = False,
    generate_chaos: bool = True,
    write_manifests: bool = False,
    output_dir: str = "./generated_scenarios",
    confidence_threshold: float | None = None,
    gatekeeper: Optional[IncidentGatekeeper] = None,
    describer: Optional[ScenarioDescriber] = None,
    llm_advisor: Optional[LLMAdvisor] = None,
    scenario_generator: Optional[ScenarioGenerator] = None,
    manifest_writer: Optional[ManifestWriter] = None,
    available_targets: Optional[Dict[str, TargetSpec]] = None,
    history_store: Optional["HistoryStore"] = None,
    report_path: Optional[str] = None,
    review_drafts: bool = False,
) -> AdvisorReport:
    """
    Run gatekeeper → describe → downstream filter → interpret → generate.

    ``analyze_dataset`` / anomaly detection stays outside this function.
    """
    if lookback_hours <= 0:
        raise ValueError("lookback_hours must be > 0")

    # MODIFIED: P8 — advisor knobs from settings when caller omits overrides
    effective_confidence = (
        confidence_threshold
        if confidence_threshold is not None
        else settings.advisor.confidence_threshold
    )

    store = history_store
    if store is None and settings.history.enabled:
        from chaosgen.storage.history import get_default_history_store

        store = get_default_history_store(settings, async_writes=False)

    run_id: Optional[int] = None
    if store is not None:
        run_id = store.begin_run(
            lookback_hours=lookback_hours,
            skip_gatekeeper=skip_gatekeeper,
        )

    gk = gatekeeper or IncidentGatekeeper(settings=settings.gatekeeper)
    lookback = store.lookback_store() if store is not None else None

    if skip_gatekeeper:
        logger.warning(
            "skip_gatekeeper=True: bypassing incident gatekeeper (debug only)"
        )
        # A3: gatekeeper bypass is an analysis-stage hatch — it implies no
        # inject, so the chain stops at hatch_used.
        from chaosgen.storage.audit import emit_best_effort

        emit_best_effort(
            event_type="hatch_used",
            path_used="skip_gatekeeper",
            settings=settings,
            history_store=store,
            notes=(
                f"gatekeeper bypass; analysis_run_id={run_id}, "
                f"lookback_hours={lookback_hours}"
            ),
        )
        candidates = _bypass_candidates(clusters, summaries, lookback_hours)
        dropped_noise = 0
    else:
        # Cluster-based triage belongs to the legacy Advisor path. Saved-evidence Analyze
        # classifies service measurements without KMeans or the Advisor compiler.
        candidates, dropped_noise = gk.filter(
            clusters, lookback_hours, summaries=summaries, state_store=lookback
        )

    # --- START MODIFICATION ---
    # Analyze-stage honesty: keep REAL/CHRONIC in triage, block system/infra from chaos.
    from chaosgen.config.infra_id import resolve_infra_id_from_settings

    candidates = apply_chaos_eligibility(
        candidates,
        blocked_services=list(getattr(settings.safety, "blocked_services", None) or []),
        # MODIFIED: live injection requires an explicit application role before
        # any LLM, described, or fallback branch can manufacture a target.
        target_roles=settings.safety.target_roles,
        namespace=settings.inject.default_namespace,
        require_role=settings.inject.enabled,
        infra_id=resolve_infra_id_from_settings(settings),
    )
    # --- END MODIFICATION ---

    transient_count = sum(
        1 for c in candidates if c.verdict == IncidentVerdict.TRANSIENT
    )
    passed = [c for c in candidates if c.passes_downstream]
    if review_drafts:
        evidence_by_id = {summary.source_cluster_id: summary.evidence for summary in summaries}
        for candidate in passed:
            candidate.metadata["measured_evidence"] = evidence_by_id[candidate.cluster_id]

    descriptions: List[UnknownScenarioDescription] = []
    if passed:
        desc = describer or ScenarioDescriber(
            provider_name=settings.llm_provider,
            model=settings.llm_model,
            max_retries=settings.advisor.describer_max_retries,
        )
        descriptions = desc.describe_batch(passed, summaries, context)

    chaos_descriptions = filter_chaos_descriptions(descriptions)
    chaos_summaries = summaries_for_chaos(summaries, chaos_descriptions)
    descriptions_by_cluster = {
        d.source_incident_id: d for d in chaos_descriptions
    }

    hypotheses = []
    candidate_hypotheses: List[FaultHypothesis] = []
    experiments = []
    drafts = []
    compile_results: List[ScenarioCompileResult] = []
    manifest_paths: List[str] = []
    sci_scores = []
    dropped_hypotheses = 0

    if generate_chaos and chaos_summaries:
        advisor = llm_advisor or LLMAdvisor(
            provider=build_provider(settings.llm_provider, model=settings.llm_model)
        )
        from chaosgen.safety.governance import SafetyPolicy

        generator = scenario_generator or ScenarioGenerator(
            confidence_threshold=effective_confidence,
            safety_policy=SafetyPolicy.from_settings(settings.safety),
            preferred_inject_targets=list(
                getattr(settings.advisor, "preferred_inject_targets", None) or []
            ),
            lab_cpu_profile=getattr(settings.advisor, "lab_cpu_profile", None),
        )
        hypotheses = advisor.interpret_anomalies(
            chaos_summaries,
            context=context,
            descriptions_by_cluster=descriptions_by_cluster,
        )
        # MODIFIED: an LLM may swap valid service names between anomaly clusters.
        # Generate only from the service attributed to each source cluster.
        raw_hypothesis_count = len(hypotheses)
        hypotheses = hypotheses_with_verified_source_target(
            hypotheses, chaos_summaries
        )
        candidate_hypotheses = list(hypotheses)
        if getattr(generator, "lab_cpu_profile", None):
            from chaosgen.advisor.lab_cpu_profile import contexts_from_audits
            generator.evidence_contexts = contexts_from_audits(
                hypotheses, chaos_summaries, advisor.grounding_audits)
        if review_drafts:
            # Evidence-checked proposals are review-only. Current inventory and
            # readiness must be verified separately before a runnable compile.
            reason = "Review draft: target and readiness require separate verification."
            ready_hypotheses = []
            for hypothesis in hypotheses:
                target = (available_targets or {}).get(hypothesis.target_hint)
                generated = generator.generate([hypothesis], available_targets) if target else []
                for draft in generated:
                    drafts.append(draft)
                    ready_hypotheses.append(hypothesis)
                    compile_results.append(ScenarioCompileResult(
                        candidate_id=hypothesis.source_cluster_id, status=CompileStatus.REQUIRES_SETUP,
                        reason=reason, scenario_name=draft.name, target_name=target.name,
                        target_namespace=target.namespace, fault_type=hypothesis.fault_type,
                    ))
        else:
            compiler = RunnableScenarioCompiler(settings=settings, generator=generator)
            compile_results, experiments, ready_hypotheses = compiler.compile_batch(
                hypotheses, available_targets=available_targets
            )
        hypotheses = ready_hypotheses
        dropped_hypotheses = raw_hypothesis_count - len(
            [
                h
                for h in hypotheses
                if h.confidence >= generator.confidence_threshold
            ]
        )
        if not experiments and chaos_descriptions:
            logger.warning(
                "Interpret/compile yielded no runnable experiment; candidates remain ELIGIBLE"
            )

        if write_manifests and experiments:
            writer = manifest_writer or ManifestWriter(output_dir=output_dir)
            for exp in experiments:
                try:
                    litmus_path = writer.write_litmus(exp)
                    manifest_paths.append(str(litmus_path))
                except Exception as exc:
                    logger.warning("Litmus manifest generation failed: %s", exc)
                try:
                    cm_path = writer.write_chaosmesh(exp)
                    manifest_paths.append(str(cm_path))
                except Exception as exc:
                    logger.warning("ChaosMesh manifest generation failed: %s", exc)
                sci = ScenarioGenerator.compute_sci(exp)
                sci.compute()
                sci_scores.append(sci)
    elif generate_chaos and passed and not chaos_summaries:
        logger.warning(
            "No trusted DESCRIBED hypotheses; candidates remain ELIGIBLE and no scenario is staged"
        )

    # Compiler outcomes also cover candidates stopped before hypothesis creation.
    compiled_candidate_ids = {result.candidate_id for result in compile_results}
    for candidate in candidates:
        if candidate.cluster_id in compiled_candidate_ids:
            continue
        if candidate.verdict != IncidentVerdict.ELIGIBLE:
            continue
        blocked_reason = str((candidate.metadata or {}).get("chaos_blocked_reason") or "")
        if blocked_reason:
            compile_results.append(
                ScenarioCompileResult(
                    candidate_id=candidate.cluster_id,
                    status=CompileStatus.OPERATOR_ACTION_REQUIRED,
                    reason=blocked_reason,
                    target_name=candidate.service_target,
                )
            )
        else:
            compile_results.append(
                ScenarioCompileResult(
                    candidate_id=candidate.cluster_id,
                    status=CompileStatus.INSUFFICIENT_EVIDENCE,
                    reason="No validated declarative hypothesis was produced",
                    target_name=candidate.service_target,
                )
            )

    # REAL/CHRONIC is a post-compile verdict. Candidates with no generated
    # experiment remain ELIGIBLE and are never presented as proven incidents.
    compiled_targets = {
        (experiment.target.name or "").strip().lower() for experiment in experiments
    }
    compiled_cluster_ids = {
        hypothesis.source_cluster_id
        for hypothesis in hypotheses
        if (hypothesis.target_hint or "").strip().lower() in compiled_targets
    }
    candidates = [
        candidate.model_copy(
            update={
                "verdict": (
                    IncidentVerdict.CHRONIC
                    if (candidate.metadata or {}).get("provisional_chronic")
                    else IncidentVerdict.REAL
                )
            }
        )
        if candidate.cluster_id in compiled_cluster_ids and experiments
        else candidate
        for candidate in candidates
    ]
    # --- END MODIFICATION ---

    report = AdvisorReport(
        anomalies_found=len(clusters),
        clusters=clusters,
        summaries=summaries,
        incident_candidates=candidates,
        filtered_noise_count=dropped_noise,
        filtered_transient_count=transient_count,
        descriptions=descriptions,
        hypotheses=hypotheses,
        candidate_hypotheses=candidate_hypotheses,
        compile_results=compile_results,
        dropped_hypotheses=dropped_hypotheses,
        generated_experiments=drafts if review_drafts else experiments,
        manifest_paths=manifest_paths,
        sci_scores=sci_scores,
        run_id=run_id,
    )

    if store is not None and run_id is not None:
        summary_by_cluster = {s.source_cluster_id: s for s in summaries}
        experiment_cluster_ids = [
            hypotheses[i].source_cluster_id if i < len(hypotheses) else None
            for i in range(len(experiments))
        ]
        try:
            snapshot = store.persist_run_snapshot(
                run_id,
                candidates=candidates,
                summaries_by_cluster=summary_by_cluster,
                descriptions=descriptions,
                experiments=experiments,
                sci_scores=sci_scores,
                filtered_noise_count=dropped_noise,
                report_path=report_path,
                experiment_cluster_ids=experiment_cluster_ids,
            )
            report.description_db_ids = snapshot.description_row_ids
            report.experiment_db_ids = snapshot.experiment_row_ids
        except Exception as exc:
            logger.warning("History persist failed (runtime unaffected): %s", exc)

    logger.info(
        "Pipeline report: anomalies=%d candidates=%d descriptions=%d "
        "chaos_eligible=%d experiments=%d",
        report.anomalies_found,
        len(candidates),
        len(descriptions),
        len(chaos_descriptions),
        len(experiments),
    )
    return report
