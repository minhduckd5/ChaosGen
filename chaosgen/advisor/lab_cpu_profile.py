"""Explicit CPU/latency-impact profile; eligibility is not confidence or readiness."""
from dataclasses import dataclass
import hashlib
import json
import math
import re

from chaosgen.advisor.grounding import EvidenceAdvice, check_advice
from chaosgen.schemas.faults import ChaosExperiment, FaultType, ResourceFaultSpec
from chaosgen.schemas.scenarios import AnomalySummary, FaultHypothesis

PROFILE = 'lab-cpu-0.01core-30s/v1'
BACKEND = 'lab-helper'


def fingerprint(hypothesis: FaultHypothesis) -> str:
    return hashlib.sha256(hypothesis.model_dump_json().encode()).hexdigest()


def number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError('INVALID_NUMERIC_EVIDENCE')
    return value


@dataclass(frozen=True)
class CpuLatencyEvidence:
    """Immutable application-side inputs, rechecked instead of trusting a flag."""
    summary_json: str
    advice_json: str
    hypothesis_sha256: str

    @classmethod
    def bind(cls, summary, advice, hypothesis):
        return cls(summary.model_dump_json(), EvidenceAdvice.model_validate(advice).model_dump_json(),
                   fingerprint(hypothesis))

    def rejection(self, hypothesis):
        try:
            summary = AnomalySummary.model_validate_json(self.summary_json)
            advice = EvidenceAdvice.model_validate_json(self.advice_json)
            if (self.hypothesis_sha256 != fingerprint(hypothesis)
                    or hypothesis.source_cluster_id != summary.source_cluster_id
                    or hypothesis.target_hint != summary.service_name
                    or hypothesis.fault_type != advice.proposed_fault):
                return 'EVIDENCE_BINDING_MISMATCH'
            audit = check_advice(summary, advice)
            if not audit['passed'] or advice.insufficient_data or advice.proposed_fault != FaultType.RESOURCE_EXHAUSTION:
                return 'EVIDENCE_NOT_ELIGIBLE'
            required = {'cpu_baseline', 'cpu_sustained', 'frontend_latency'}
            if not required.issubset(advice.observation_ids):
                return 'MISSING_PROFILE_OBSERVATIONS'
            baseline, sustained, latency = (summary.evidence[key] for key in
                                             ('cpu_baseline', 'cpu_sustained', 'frontend_latency'))
            for series in (baseline, sustained):
                count = number(series['samples'])
                if (type(series['samples']) is not int or count < 2
                        or number(series['sample_interval_seconds']) <= 0
                        or not math.isclose(number(series['duration_seconds']),
                                            count * series['sample_interval_seconds'])):
                    return 'INSUFFICIENT_SAMPLING_SUPPORT'
            capacity = number(sustained['cpu_limit_cores'])
            base = number(baseline['mean_cores'])
            if not (capacity == number(baseline['cpu_limit_cores']) and
                    0 <= base < number(sustained['minimum_cores']) <= number(sustained['mean_cores'])
                    <= number(sustained['maximum_cores']) <= capacity):
                return 'NO_SUPPORTED_CPU_INCREASE'
            if not (0 <= number(latency['baseline_p95_seconds'])
                    <= number(latency['hypothetical_slo_p95_seconds'])
                    < number(latency['episode_p95_seconds'])):
                return 'NO_OBSERVED_SLO_IMPACT_FOR_CPU_LATENCY_PROFILE'
            return None
        except (ValueError, KeyError, TypeError):
            return 'INVALID_OR_MISSING_PROFILE_EVIDENCE'


def contexts_from_audits(hypotheses, summaries, audits):
    """Bind actual source input and captured advice, never a provider eligibility flag."""
    contexts = {}
    for hypothesis in hypotheses:
        sources = [summary for summary in summaries if summary.source_cluster_id == hypothesis.source_cluster_id
                   and summary.service_name == hypothesis.target_hint]
        matching = [audit for audit in audits if audit.get('source_cluster_id') == hypothesis.source_cluster_id
                    and audit.get('service') == hypothesis.target_hint and 'provider_output' in audit]
        if len(sources) == len(matching) == 1:
            context = CpuLatencyEvidence.bind(sources[0], matching[0]['provider_output'], hypothesis)
            contexts[fingerprint(hypothesis)] = context
    return contexts


def profile_fault():
    return ResourceFaultSpec(fault_type=FaultType.RESOURCE_EXHAUSTION, cpu_cores=0.01, duration='30s')


def validate_lab_cpu_experiment(experiment: ChaosExperiment, *, backend: str):
    """Absolute units only; no clipping, percent conversion or helper admission claim."""
    if backend != BACKEND or experiment.target.name != 'shippingservice' or len(experiment.faults) != 1:
        raise ValueError('LAB_PROFILE_TARGET_OR_BACKEND_MISMATCH')
    fault = experiment.faults[0]
    if (not isinstance(fault, ResourceFaultSpec) or fault.fault_type != FaultType.RESOURCE_EXHAUSTION
            or fault.cpu_percent is not None or fault.cpu_cores is None):
        raise ValueError('UNSUPPORTED_DOSE_MAPPING')
    if (any(value is not None for value in (fault.memory_percent, fault.memory_bytes))
            or not 0 < number(fault.cpu_cores) <= 0.01):
        raise ValueError('LAB_DOSE_OUTSIDE_ENVELOPE')
    match = re.fullmatch(r'(\d+(?:\.\d+)?)s', fault.duration)
    if not match or not 0 < float(match[1]) <= 30 or fault.delay is not None:
        raise ValueError('LAB_DURATION_OUTSIDE_ENVELOPE')
    return {'status': 'OFFLINE_CONTRACT_VALID', 'profile': PROFILE, 'backend': BACKEND,
            'cpu_cores': fault.cpu_cores, 'duration': fault.duration,
            'dose_origin': 'operator profile', 'helper_admission': 'NOT_PROVEN',
            'execution_authorized': False}
