"""Same frozen inputs, plus adversarial unit/eligibility boundaries; offline only."""
import copy
import math

import pytest
from pydantic import ValidationError

from chaosgen.advisor.lab_cpu_profile import (
    BACKEND, PROFILE, CpuLatencyEvidence, contexts_from_audits, fingerprint,
    profile_fault, validate_lab_cpu_experiment,
)
from chaosgen.advisor.manifest_writer import ManifestWriter
from chaosgen.advisor.promoted_store import experiment_from_dict, experiment_to_dict
from chaosgen.advisor.scenario_generator import ScenarioGenerator
from chaosgen.schemas.faults import ChaosExperiment, FaultType, ResourceFaultSpec, TargetSpec, TargetType
from chaosgen.schemas.scenarios import FaultHypothesis
from chaosgen.ucal.translator import ChaosTranslator, ExecutionEnvironment
from tests.lab_cpu_fixtures import DATA
from tests.lab_cpu_support import SnapshotCompiler, replay


def prepared(row=None):
    row = row or DATA['saved_replies'][0]
    summary, hypotheses, audits = replay(row['summary'], row['advice'])
    generator = ScenarioGenerator(lab_cpu_profile=PROFILE)
    generator.evidence_contexts = contexts_from_audits(hypotheses, [summary], audits)
    return summary, hypotheses, generator


def experiment(fault=None):
    return ChaosExperiment(name='synthetic-absolute-dose',
        target=TargetSpec(type=TargetType.POD, name='shippingservice', namespace='synthetic-review',
                          selector={'synthetic-app': 'shippingservice'}), faults=[fault or profile_fault()])


@pytest.mark.parametrize('row', DATA['saved_replies'], ids=lambda row: row['case'])
def test_same_saved_inputs(row):
    _, hypotheses, generator = prepared(row)
    if row['before_hypothesis'] is None:
        assert hypotheses == []
        assert generator.generate(hypotheses) == []
        return
    assert hypotheses[0].model_dump(mode='json') == row['before_hypothesis']
    assert hypotheses[0].confidence == 0.5 and generator.confidence_threshold == 0.6
    scenarios = generator.generate(hypotheses)
    assert len(scenarios) == 1
    assert validate_lab_cpu_experiment(scenarios[0], backend=BACKEND)['status'] == 'OFFLINE_CONTRACT_VALID'
    assert scenarios[0].faults[0].cpu_cores == 0.01


def test_weak_grounded_candidate_is_not_eligible():
    _, hypotheses, generator = prepared({'summary': DATA['weak_summary'], 'advice': DATA['weak_advice']})
    assert hypotheses
    assert generator.generate(hypotheses) == []
    assert generator.eligibility_rejections[fingerprint(hypotheses[0])] == 'NO_OBSERVED_SLO_IMPACT_FOR_CPU_LATENCY_PROFILE'


@pytest.mark.parametrize('mutation', ['changed_hypothesis', 'wrong_target', 'unknown_evidence', 'forged_flag', 'missing_context', 'sparse'])
def test_evidence_gate_fails_closed(mutation):
    summary, hypotheses, generator = prepared()
    hypothesis = hypotheses[0]
    key = fingerprint(hypothesis)
    if mutation == 'changed_hypothesis':
        hypotheses = [hypothesis.model_copy(update={'rationale': 'changed after binding'})]
    elif mutation == 'forged_flag':
        generator.evidence_contexts[key] = {'eligible': True}
    elif mutation == 'missing_context':
        generator.evidence_contexts = {}
    else:
        advice = copy.deepcopy(DATA['saved_replies'][0]['advice'])
        if mutation == 'wrong_target':
            advice['target'] = 'other-service'
        elif mutation == 'unknown_evidence':
            advice['observation_ids'] = ['invented']
        else:
            summary.evidence['cpu_sustained']['samples'] = 1
        generator.evidence_contexts[key] = CpuLatencyEvidence.bind(summary, advice, hypothesis)
    assert generator.generate(hypotheses) == []


def test_legacy_threshold_and_percentage_unchanged():
    high = next(case['hypothesis'] for case in DATA['original_cases'] if case['name'] == 'synthetic-high-confidence-mapper')
    hypothesis = FaultHypothesis.model_validate(high)
    generator = ScenarioGenerator()
    assert generator.confidence_threshold == 0.6
    scenario = generator.generate([hypothesis])[0]
    assert scenario.faults[0].cpu_percent == 80
    with pytest.raises(ValueError, match='UNSUPPORTED_DOSE_MAPPING'):
        validate_lab_cpu_experiment(scenario, backend=BACKEND)
    assert generator.generate([hypothesis.model_copy(update={'confidence': 0.5})]) == []


@pytest.mark.parametrize('case', [case for case in DATA['original_cases'] if case['expected'] == 'UNRESOLVED_TARGET'], ids=lambda case: case['name'])
def test_inventory_negatives_remain_rejected(case):
    compiler = SnapshotCompiler(ScenarioGenerator(lab_cpu_profile=PROFILE), case['inventory'])
    result, scenario = compiler.compile_one(FaultHypothesis.model_validate(case['hypothesis']))
    assert result.status.value == 'unresolved_target' and scenario is None


def test_absolute_contract_never_becomes_live_ready(monkeypatch):
    _, hypotheses, generator = prepared()
    def forbidden(*args, **kwargs):
        raise AssertionError('Live readiness evaluator must not be reached for absolute CPU')
    monkeypatch.setattr('chaosgen.advisor.compiler.annotate_experiments_readiness', forbidden)
    compiler = SnapshotCompiler(generator, DATA['inventory'])
    result, scenario = compiler.compile_one(hypotheses[0])
    assert result.status.value == 'requires_setup' and scenario is None
    assert 'bridge' in result.reason


@pytest.mark.parametrize('value', [0, -0.01, math.inf, math.nan, True, '0.01'])
def test_invalid_absolute_cpu_schema(value):
    with pytest.raises(ValidationError):
        ResourceFaultSpec(fault_type=FaultType.RESOURCE_EXHAUSTION, cpu_cores=value)


def test_mixed_cpu_units_rejected():
    with pytest.raises(ValidationError):
        ResourceFaultSpec(fault_type=FaultType.RESOURCE_EXHAUSTION, cpu_cores=0.01, cpu_percent=80)


@pytest.mark.parametrize('patch', [{'cpu_cores': 0.01001}, {'duration': '31s'}, {'duration': '0s'},
                                  {'memory_percent': 1}, {'delay': '1s'}, {'cpu_cores': None}])
def test_envelope_rejects_without_clipping(patch):
    fault = profile_fault().model_copy(update=patch)
    with pytest.raises(ValueError):
        validate_lab_cpu_experiment(experiment(fault), backend=BACKEND)


def test_backend_and_target_must_match():
    with pytest.raises(ValueError):
        validate_lab_cpu_experiment(experiment(), backend='chaosmesh')
    scenario = experiment()
    scenario.target.name = 'other-service'
    with pytest.raises(ValueError):
        validate_lab_cpu_experiment(scenario, backend=BACKEND)


def test_round_trips_retain_units():
    scenario = experiment()
    for restored in (ChaosExperiment.model_validate_json(scenario.model_dump_json()),
                     experiment_from_dict(experiment_to_dict(scenario))):
        assert restored.faults[0].cpu_cores == 0.01
        assert restored.faults[0].cpu_percent is None
        assert validate_lab_cpu_experiment(restored, backend=BACKEND)


def test_unsupported_export_and_translation_reject(tmp_path):
    scenario = experiment()
    writer = ManifestWriter(output_dir=str(tmp_path))
    for render in (writer.write_chaosmesh, writer.write_litmus):
        with pytest.raises(ValueError):
            render(scenario)
    assert list(tmp_path.iterdir()) == []
    translator = ChaosTranslator(forced_env=ExecutionEnvironment.KUBERNETES)
    with pytest.raises(ValueError, match='Absolute CPU'):
        translator.translate(scenario)


def test_unknown_profile_and_wrong_fault_units_reject():
    with pytest.raises(ValueError):
        ScenarioGenerator(lab_cpu_profile='unknown')
    data = experiment().model_dump(mode='json')
    data['faults'][0]['fault_type'] = 'network_latency'
    with pytest.raises(ValidationError):
        ChaosExperiment.model_validate(data)


def test_chat_does_not_drop_absolute_units():
    from fastapi import HTTPException
    from chaosgen.api.routes.chat import _card_to_experiment
    from chaosgen.schemas.chat import ActionCardPayload
    card = ActionCardPayload(card_id='synthetic', title='CPU', fault_type='resource_exhaustion',
        target='shippingservice', parameters={'cpu_cores': 0.01}, rationale='synthetic', raw_ucal_yaml='')
    with pytest.raises(HTTPException) as error:
        _card_to_experiment(card)
    assert error.value.status_code == 422
