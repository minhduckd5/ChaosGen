"""Fake-clock recovery attestation never stages or repeats a fault."""
import importlib.util
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest


@pytest.mark.parametrize('fail', [False, True])
def test_recovery_requires_fresh_observation_and_preserves_failed_original(tmp_path, monkeypatch, fail):
    source = Path(__file__).resolve().parents[1]/'scripts/attest_lab_recovery.py'
    spec = importlib.util.spec_from_file_location('recovery_test', source)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    monkeypatch.setattr(module, 'ROOT', tmp_path)
    trial = tmp_path/'scratch/trial'; cell = trial/'memory-qualification-attempt-01'; cell.mkdir(parents=True)
    state = {'phase': 'STOPPED_NO_RESUME', 'cells': [{'status': 'EXECUTED'}]}
    (trial/'session.json').write_text(json.dumps(state)); original = (trial/'session.json').read_bytes()
    label = {'episode': 'synthetic', 'counted': False, 'kind': 'memory', 'dose': 'full', 'pod_uid': 'synthetic',
             'onset_monotonic': 0, 'removed_monotonic': 120, 'removed_utc': '2026-10-31T02:00:00+00:00'}
    (cell/'actual-label.json').write_text(json.dumps(label))
    (cell/'controller-receipt.json').write_text(json.dumps(dict.fromkeys(['completed', 'cleanup_confirmed', 'global_lock_released'], True)))
    (cell/'binding.json').write_text(json.dumps({'identity': {'service': 'recommendationservice', 'pod_uid': 'synthetic'}, 'baseline_target': {}}))
    ticks = [0]; calls = []
    monkeypatch.setattr(module, 'time', SimpleNamespace(time=lambda: 1793420000+ticks[0],
        monotonic=lambda: ticks[0], sleep=lambda seconds: ticks.__setitem__(0, ticks[0]+seconds)))
    def snapshot(*args):
        calls.append('snapshot')
        if fail: raise subprocess.TimeoutExpired(['kubectl', 'synthetic-sensitive-arg'], 2)
        return {'signals': {'errors': 0}}
    control = SimpleNamespace(workers_clear=lambda: True, scrape_intervals=lambda: {'source': 30},
        snapshot=snapshot, healthy=lambda *a: True, LOCK='synthetic',
        kubectl=lambda *a: {'data': {'phase': 'idle', 'episode': '', 'worker': ''}})
    first = SimpleNamespace(calm_history=lambda *a: {'validated_minute_snapshots': 31})
    monkeypatch.setattr(module, 'CpuPilotExecutor', lambda: SimpleNamespace(control=control, first=first, clock=lambda *a: calls.append('clock')))
    monkeypatch.setattr(module, 'install', lambda *a: None)
    output = tmp_path/'scratch/recovery'
    monkeypatch.setattr(module.sys, 'argv', ['recovery', '--approved', '--owner', 'synthetic',
        '--until', '2099-01-01T00:00:00+00:00', '--trial', str(trial), '--output', str(output)])
    if fail:
        with pytest.raises(subprocess.TimeoutExpired): module.main()
        result = json.loads((output/'result.json').read_bytes())
        assert result['status'] == 'FAILED_NO_RETRY' and calls == ['snapshot']
        assert result['failed_stage'] == 'target_frontend_snapshot' and result['command_executable'] == 'kubectl'
        assert 'synthetic-sensitive-arg' not in (output/'result.json').read_text()
    else:
        assert module.main() == 0
        result = json.loads((output/'result.json').read_bytes())
        assert result['status'] == 'COMPLETE' and result['elapsed_seconds'] >= 1320
        assert result['fresh_thirty_minute_history_validated'] and 'clock' in calls
    assert not result['original_trial_qualified'] and result['faults_injected'] == 0
    assert (trial/'session.json').read_bytes() == original
