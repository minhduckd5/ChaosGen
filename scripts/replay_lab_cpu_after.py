"""One offline after revision against committed inputs; never executes a fault."""
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / 'scratch/lab-cpu-after-20261027'
sys.dont_write_bytecode = True
sys.path[:0] = [str(ROOT), str(Path(sys.executable).parent.parent / 'Lib/site-packages')]
DENIED = []


def guard(event, args):
    if event in ('socket.connect', 'socket.bind', 'socket.getaddrinfo', 'subprocess.Popen', 'os.system'):
        DENIED.append(event)
        raise PermissionError('Offline replay blocks network and subprocesses')
    if event == 'open' and isinstance(args[0], (str, bytes)):
        path = Path(str(args[0])).resolve()
        if path.name.lower().startswith('.env') or path.suffix.lower() in ('.pem', '.key'):
            raise PermissionError('Credential files forbidden')
        import os
        mode, flags = args[1], args[2]
        writing = (isinstance(mode, str) and any(char in mode for char in 'wax+')) or (
            isinstance(flags, int) and bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT)))
        if writing and not path.is_relative_to(OUTPUT.resolve()):
            raise PermissionError('Evidence writes must stay inside the new result folder')


def save(name, value):
    with (OUTPUT / name).open('x', encoding='utf-8') as stream:
        json.dump(value, stream, sort_keys=True, indent=2, allow_nan=False)
        stream.write('\n')


def run():
    from chaosgen.advisor.lab_cpu_profile import BACKEND, PROFILE, contexts_from_audits, fingerprint, validate_lab_cpu_experiment
    from chaosgen.advisor.scenario_generator import ScenarioGenerator
    from chaosgen.schemas.scenarios import FaultHypothesis
    from tests.lab_cpu_fixtures import DATA
    from tests.lab_cpu_support import SnapshotCompiler, replay

    before = ROOT / 'scratch/generator-only-baseline-20261027/review'
    criteria = ROOT / 'scratch/generator-after-review-20261027'
    assert hashlib.sha256((criteria / 'after-pass-criteria.json').read_bytes()).hexdigest() == 'f701a4c7aadd162a8c56179292100316c85848c335884f15bfeba0197ed1739d'
    assert hashlib.sha256((before / 'generator-compiler-before-results/predeclared-inputs.json').read_bytes()).hexdigest() == DATA['provenance']['source_hashes']['original_inputs']
    assert hashlib.sha256((criteria / 'weak-evidence-predeclaration/weak-evidence-fixture.json').read_bytes()).hexdigest() == DATA['provenance']['source_hashes']['weak_fixture']
    save('revision-inputs.json', {'label': 'OFFLINE AFTER; not lab readiness, detection or end-to-end',
        'evidence_first_commit': 'bdd95e9', 'profile': PROFILE, 'legacy_threshold': 0.6,
        'new_policy': 'source-bound CPU increase plus observed latency SLO impact; not probability',
        'new_dose_origin': 'explicit operator profile, not conversion of 80%',
        'inputs': DATA, 'code_sha256': {path.relative_to(ROOT).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in [Path(__file__), ROOT / 'chaosgen/advisor/lab_cpu_profile.py',
                         ROOT / 'chaosgen/advisor/scenario_generator.py', ROOT / 'chaosgen/advisor/compiler.py',
                         ROOT / 'chaosgen/schemas/faults.py']}})
    save('pre-execution-sha256.json', {'revision-inputs.json': hashlib.sha256((OUTPUT / 'revision-inputs.json').read_bytes()).hexdigest()})
    rows = []
    for row in DATA['saved_replies']:
        summary, hypotheses, audits = replay(row['summary'], row['advice'])
        assert [hyp.model_dump(mode='json') for hyp in hypotheses] == ([row['before_hypothesis']] if row['before_hypothesis'] else [])
        generator = ScenarioGenerator(lab_cpu_profile=PROFILE)
        generator.evidence_contexts = contexts_from_audits(hypotheses, [summary], audits)
        compiler = SnapshotCompiler(generator, DATA['inventory'])
        record = {'case': row['case'], 'hypotheses': [hyp.model_dump(mode='json') for hyp in hypotheses],
                  'before': 'SKIPPED_LOW_CONFIDENCE' if hypotheses else 'NO_HYPOTHESIS'}
        if hypotheses:
            hypothesis = hypotheses[0]
            snapshot = compiler._snapshot_for(hypothesis, None)
            scenarios = generator.generate(hypotheses, {hypothesis.target_hint: snapshot.target()})
            assert len(scenarios) == 1
            contract = validate_lab_cpu_experiment(scenarios[0], backend=BACKEND)
            result, ready = compiler.compile_one(hypothesis)
            assert result.status.value == 'requires_setup' and ready is None
            record.update(after='OFFLINE_CONTRACT_VALID', contract=contract,
                scenario=scenarios[0].model_dump(mode='json'), native_compile=result.model_dump(mode='json'),
                actual_live_readiness='REQUIRES_SETUP; helper bridge and admission missing')
        else:
            assert generator.generate(hypotheses) == []
            record['after'] = 'NO_HYPOTHESIS'
        rows.append(record)

    summary, hypotheses, audits = replay(DATA['weak_summary'], DATA['weak_advice'])
    generator = ScenarioGenerator(lab_cpu_profile=PROFILE)
    generator.evidence_contexts = contexts_from_audits(hypotheses, [summary], audits)
    assert hypotheses and generator.generate(hypotheses) == []
    reason = generator.eligibility_rejections[fingerprint(hypotheses[0])]
    assert reason == 'NO_OBSERVED_SLO_IMPACT_FOR_CPU_LATENCY_PROFILE'
    rows.append({'case': 'weak-evidence', 'before': 'NEW_PREDECLARED_NEGATIVE; not in original run',
                 'after': 'NOT_ELIGIBLE_NO_SCENARIO', 'reason': reason})

    for case in DATA['original_cases']:
        if case['expected'] == 'UNRESOLVED_TARGET':
            compiler = SnapshotCompiler(ScenarioGenerator(lab_cpu_profile=PROFILE), case['inventory'])
            result, scenario = compiler.compile_one(FaultHypothesis.model_validate(case['hypothesis']))
            assert result.status.value == 'unresolved_target' and scenario is None
            rows.append({'case': case['name'], 'before': 'UNRESOLVED_TARGET', 'after': 'UNRESOLVED_TARGET',
                         'native_compile': result.model_dump(mode='json')})
    high = next(case for case in DATA['original_cases'] if case['name'] == 'synthetic-high-confidence-mapper')
    hypothesis = FaultHypothesis.model_validate(high['hypothesis'])
    legacy = ScenarioGenerator()
    scenario = legacy.generate([hypothesis])[0]
    assert scenario.faults[0].cpu_percent == 80 and scenario.faults[0].duration == '30s'
    try:
        validate_lab_cpu_experiment(scenario, backend=BACKEND)
    except ValueError as exc:
        assert str(exc) == 'UNSUPPORTED_DOSE_MAPPING'
    else:
        raise AssertionError('80% must remain rejected')
    rows.append({'case': 'legacy-80-percent', 'before': 'UNSUPPORTED_DOSE_MAPPING',
                 'after': 'UNSUPPORTED_DOSE_MAPPING', 'unchanged_scenario': scenario.model_dump(mode='json')})
    low = next(case for case in DATA['original_cases'] if case['name'] == 'synthetic-low-confidence')
    assert legacy.confidence_threshold == 0.6 and legacy.generate([FaultHypothesis.model_validate(low['hypothesis'])]) == []
    rows.append({'case': 'legacy-confidence-0.5', 'before': 'SKIPPED_LOW_CONFIDENCE', 'after': 'SKIPPED_LOW_CONFIDENCE'})
    save('comparison.json', {'label': 'OFFLINE AFTER COMPARISON; no execution or live readiness',
        'rows': rows, 'api_calls': 0, 'credential_access': False, 'lab_access': False,
        'faults_executed': 0, 'denied_operations': DENIED, 'before_modified': False})
    print(json.dumps({'rows': len(rows), 'stress_contract_valid': 3, 'healthy_empty': 3,
                      'weak_rejected': True, 'legacy_80_rejected': True, 'output': str(OUTPUT)}))


if __name__ == '__main__':
    if OUTPUT.exists():
        raise SystemExit('Existing after result; preserve it and declare another revision before rerunning')
    OUTPUT.mkdir()
    sys.addaudithook(guard)
    try:
        run()
    except Exception as exc:
        save('stopped.json', {'status': 'STOPPED', 'exception_type': type(exc).__name__, 'no_automatic_retry': True})
        raise
    finally:
        save('sha256.json', {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                            for path in sorted(OUTPUT.iterdir()) if path.is_file()})
