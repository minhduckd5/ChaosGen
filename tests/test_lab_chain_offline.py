"""Bridge uses a fake executor; detector uses explicit fake scores, no training."""
import json
import threading
import time
import uuid

import numpy as np
import pandas as pd
import pytest
from pathlib import Path

from chaosgen.advisor.lab_cpu_profile import profile_fault
from chaosgen.advisor.lab_replay_adapter import LabReplayAdapter
from chaosgen.evaluation.lab_model_selection import CANDIDATES, select_candidate
from chaosgen.lab.approved_bridge import Bridge, REHEARSED, checked_pack, pin
from chaosgen.ml import lab_local_bundle as lab
from chaosgen.schemas.faults import ChaosExperiment, TargetSpec, TargetType


def create_bridge(tmp_path):
    episode = str(uuid.uuid4())
    scenario = ChaosExperiment(name='synthetic-owner-run', target=TargetSpec(
        type=TargetType.POD, name='shippingservice', namespace='default', selector={'app': 'shippingservice'}),
        faults=[profile_fault()])
    pack = {'run_id': episode, 'run_directory': str(tmp_path / 'run'),
            'scenario': scenario.model_dump(mode='json'), 'source_sha256': REHEARSED,
            'gate_b': {'node': 'k3s-worker2', 'identity': {'episode': episode, 'service': 'shippingservice',
             'namespace': 'default', 'kind': 'cpu', 'dose': 'low', 'duration_seconds': 30,
             'cpu_limit_cores': 0.2, 'memory_limit_bytes': 134217728}}}
    path = tmp_path / 'pack.json'; path.write_text(json.dumps(pack))
    return Bridge(path, pin(path), tmp_path / 'run')


class FakeExecutor:
    def __init__(self, wait=False, bad_receipt=False):
        self.runs, self.wait, self.bad_receipt = 0, wait, bad_receipt
        self.entered, self.stop = threading.Event(), threading.Event()

    def prepare(self, pack, directory, cancelled):
        pass

    def run(self, pack, directory):
        self.runs += 1; self.entered.set()
        if self.wait:
            assert self.stop.wait(3)
        return {'episode': str(uuid.uuid4()) if self.bad_receipt else pack['run_id'],
                'completed': not self.stop.is_set(), 'cleanup_confirmed': True, 'global_lock_released': True}

    def recover(self, pack, directory):
        return {'passed': True, 'synthetic': True, 'elapsed_seconds': 420}

    def halt(self, pack, directory):
        self.stop.set()
        return {'confirmed': True, 'synthetic': True}


def test_bridge_approval_expiry_and_pack_tamper(tmp_path):
    bridge = create_bridge(tmp_path)
    executor = FakeExecutor()
    with pytest.raises(FileNotFoundError):
        bridge.start(executor)
    bridge.approve('synthetic-owner', now=time.time() - 8000)
    with pytest.raises(ValueError):
        bridge.start(executor)
    assert executor.runs == 0
    bridge.pack_path.write_text(bridge.pack_path.read_text() + ' ')
    with pytest.raises(ValueError):
        checked_pack(bridge.pack_path, bridge.sha256)


def test_bridge_same_run_mapping_no_repeat(tmp_path):
    bridge = create_bridge(tmp_path); executor = FakeExecutor()
    bridge.approve('synthetic-owner'); bridge.start(executor)
    state = json.loads((bridge.directory / 'state.json').read_text())
    assert state['phase'] == 'COMPLETE' and state['run_id'] == bridge.pack['run_id']
    with pytest.raises(ValueError):
        bridge.start(executor)
    assert executor.runs == 1


def test_independent_halt_and_prearm_cancel(tmp_path):
    bridge = create_bridge(tmp_path); executor = FakeExecutor(wait=True)
    bridge.approve('synthetic-owner')
    errors = []
    def start():
        try: bridge.start(executor)
        except Exception as exc: errors.append(type(exc).__name__)
    worker = threading.Thread(target=start); worker.start()
    assert executor.entered.wait(3)
    independent = Bridge(bridge.pack_path, bridge.sha256, bridge.directory)
    assert independent.halt(executor)['confirmed']
    worker.join(3)
    assert not worker.is_alive() and not errors
    assert json.loads((bridge.directory / 'state.json').read_text())['phase'] == 'HALTED'


def test_cancel_before_start_never_executes(tmp_path):
    bridge = create_bridge(tmp_path); executor = FakeExecutor()
    bridge.approve('synthetic-owner'); bridge.halt(executor); bridge.start(executor)
    assert executor.runs == 0


def test_wrong_receipt_fails_closed(tmp_path):
    bridge = create_bridge(tmp_path); bridge.approve('synthetic-owner')
    with pytest.raises(ValueError): bridge.start(FakeExecutor(bad_receipt=True))
    assert json.loads((bridge.directory / 'state.json').read_text())['phase'] == 'FAILED_RECONCILE'


def test_uncertain_cleanup_never_recovers_or_unlocks(tmp_path):
    class Uncertain(FakeExecutor):
        def run(self, pack, directory):
            return {'episode': pack['run_id'], 'completed': False,
                    'cleanup_confirmed': False, 'global_lock_released': False}
        def recover(self, pack, directory):
            raise AssertionError('Uncertain cleanup cannot be treated as recovery')
    bridge = create_bridge(tmp_path); bridge.approve('synthetic-owner'); bridge.start(Uncertain())
    assert json.loads((bridge.directory / 'state.json').read_text())['phase'] == 'UNCERTAIN_CLEANUP'


def test_extra_measurement_file_does_not_change_run_binding(tmp_path):
    bridge = create_bridge(tmp_path); bridge.approve('synthetic-owner')
    (bridge.directory / 'owner-stop-measurement.json').write_text('{"synthetic": true}')
    reopened = Bridge(bridge.pack_path, bridge.sha256, bridge.directory)
    executor = FakeExecutor(); reopened.start(executor)
    assert executor.runs == 1
    assert json.loads((bridge.directory / 'state.json').read_text())['phase'] == 'COMPLETE'


@pytest.mark.parametrize('failures,winerror,expected_calls', [(2, 5, 3), (8, 5, 4), (2, 32, 1)])
def test_atomic_state_write_retries_only_bounded_winerror5(tmp_path, monkeypatch, failures, winerror, expected_calls):
    from chaosgen.lab import approved_bridge as module
    path = tmp_path / 'state.json'; path.write_text('{"old": true}')
    original, calls, waits = Path.replace, [], []
    def replace(source, target):
        calls.append(source)
        assert json.loads(path.read_text()) == {'old': True}
        if len(calls) <= failures:
            error = PermissionError('synthetic rename denial'); error.winerror = winerror
            raise error
        return original(source, target)
    monkeypatch.setattr(Path, 'replace', replace)
    monkeypatch.setattr(module.time, 'sleep', waits.append)
    if failures >= expected_calls:
        with pytest.raises(PermissionError): module.write(path, {'new': True})
        assert json.loads(path.read_text()) == {'old': True}
    else:
        module.write(path, {'new': True})
        assert json.loads(path.read_text()) == {'new': True}
    assert len(calls) == expected_calls
    assert len(waits) == expected_calls - 1


def test_failed_admission_write_never_executes(tmp_path, monkeypatch):
    from chaosgen.lab import approved_bridge as module
    bridge = create_bridge(tmp_path); bridge.approve('synthetic-owner'); executor = FakeExecutor()
    original = Path.replace
    def replace(source, target):
        if json.loads(source.read_text()).get('phase') == 'ADMISSION':
            error = PermissionError('synthetic rename denial'); error.winerror = 5
            raise error
        return original(source, target)
    monkeypatch.setattr(Path, 'replace', replace)
    monkeypatch.setattr(module.time, 'sleep', lambda seconds: None)
    with pytest.raises(PermissionError): bridge.start(executor)
    assert executor.runs == 0
    assert json.loads((bridge.directory / 'state.json').read_text())['phase'] == 'FAILED_RECONCILE'


@pytest.mark.parametrize('owner', [False, True])
def test_one_advice_runner_never_executes_fault_or_retries(tmp_path, monkeypatch, owner):
    import importlib.util
    import sys
    import types
    import httpx
    import openai
    from chaosgen.lab.approved_bridge import ROOT, write
    spec = importlib.util.spec_from_file_location('single_advice_test', ROOT / 'scripts/lab_one_advice_owner.py')
    runner = importlib.util.module_from_spec(spec); spec.loader.exec_module(runner)
    calls = []
    class Client:
        def __init__(self, **kwargs):
            assert kwargs.get('max_retries', 0) == 0
        def __enter__(self): return self
        def __exit__(self, *args): pass
    module = types.SimpleNamespace(base=types.SimpleNamespace(write_json=write, update_manifest=lambda path: None),
        execute=lambda client, output, rules, cases, sensitive: calls.append(len(cases)) or [{'classification': 'PROVIDER_ERROR'}])
    monkeypatch.setattr(runner, 'REVIEW', tmp_path)
    monkeypatch.setattr(runner, 'load', lambda: (module, {}, [('one',)]))
    monkeypatch.setattr(sys, 'argv', ['single-advice'] + (['--owner-run'] if owner else []))
    credentials = []
    fake_secrets = types.ModuleType('chaosgen.config.secrets')
    fake_secrets.load_secrets = lambda: credentials.append(True) or {'OPENAI_API_KEY': 'synthetic-only-key'}
    monkeypatch.setitem(sys.modules, 'chaosgen.config.secrets', fake_secrets)
    monkeypatch.setattr(httpx, 'Client', Client)
    monkeypatch.setattr(httpx, 'HTTPTransport', lambda **kwargs: None)
    monkeypatch.setattr(openai, 'OpenAI', Client)
    assert runner.main() == (2 if owner else 0)
    assert calls == ([1] if owner else [])
    assert credentials == ([True] if owner else [])
    if owner:
        with pytest.raises(ValueError, match='Existing attempt'): runner.main()
        assert calls == [1]
        assert json.loads((tmp_path / 'live-ai-owner-results/finished.json').read_text())['fault_authorized'] is False


def test_cancel_during_admission_does_not_arm(tmp_path):
    bridge = create_bridge(tmp_path)
    class CancelAdmission(FakeExecutor):
        def prepare(self, pack, directory, cancelled):
            bridge.halt(self)
    executor = CancelAdmission(); bridge.approve('synthetic-owner'); bridge.start(executor)
    assert executor.runs == 0
    assert json.loads((bridge.directory / 'state.json').read_text())['phase'] == 'CANCELLED_BEFORE_ARM'


def test_wrong_run_directory_is_rejected(tmp_path):
    bridge = create_bridge(tmp_path); bridge.approve('synthetic-owner')
    (bridge.directory / 'state.json').write_text(json.dumps({'run_id': str(uuid.uuid4())}))
    with pytest.raises(ValueError): Bridge(bridge.pack_path, bridge.sha256, bridge.directory)


def test_alternate_directory_cannot_approve_same_pack(tmp_path):
    bridge = create_bridge(tmp_path)
    with pytest.raises(ValueError): Bridge(bridge.pack_path, bridge.sha256, tmp_path / 'other-run')


def test_missing_local_state_still_attempts_stop_without_false_confirmation(tmp_path):
    from types import SimpleNamespace
    from chaosgen.lab.approved_bridge import RehearsedExecutor
    bridge = create_bridge(tmp_path)
    executor = object.__new__(RehearsedExecutor)
    calls = []
    def remote(node, action, *args):
        calls.append(action)
        return {'started': True, 'stopped': None}
    executor.control = SimpleNamespace(remote=remote)
    ticks = iter([0, 0, 61])
    # Run one status/stop iteration, then expire confirmation deadline.
    with pytest.MonkeyPatch.context() as patcher:
        patcher.setattr('chaosgen.lab.approved_bridge.time.monotonic', lambda: next(ticks))
        patcher.setattr('chaosgen.lab.approved_bridge.time.sleep', lambda seconds: None)
        result = bridge.halt(executor)
    assert calls == ['status', 'stop']
    assert not result['confirmed'] and result['reconciliation_required']


def test_backup_is_verified_and_not_overwritten(tmp_path):
    from scripts.archive_lab_chain import archive
    source = tmp_path / 'synthetic-evidence'; source.mkdir()
    (source / 'receipt.json').write_text('{"synthetic":true}')
    destination = tmp_path / 'backup'
    assert archive(source, destination)['verified']
    with pytest.raises(ValueError): archive(source, destination)


def test_real_adapter_delegates_unchanged_controller_once(tmp_path):
    from types import SimpleNamespace
    from chaosgen.lab.approved_bridge import RehearsedExecutor
    bridge = create_bridge(tmp_path)
    calls = []
    executor = object.__new__(RehearsedExecutor)
    def execute(identity, node, output):
        calls.append((identity, node, output))
        return {'episode': identity['episode'], 'cleanup_confirmed': False}
    executor.control = SimpleNamespace(execute=execute)
    assert executor.run(bridge.pack, tmp_path)['episode'] == bridge.pack['run_id']
    assert len(calls) == 1 and calls[0][0] == bridge.pack['gate_b']['identity']


def test_independent_real_halt_uses_exact_episode_and_waits_for_receipt(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from chaosgen.lab.approved_bridge import RehearsedExecutor, write
    bridge = create_bridge(tmp_path); bridge.approve('synthetic-owner')
    write(bridge.directory / 'state.json', {'run_id': bridge.pack['run_id'], 'phase': 'ARMING'})
    calls = []
    def remote(node, action, *args):
        calls.append((node, action, args))
        if action == 'stop':
            write(bridge.directory / 'state.json', {'run_id': bridge.pack['run_id'], 'phase': 'RECOVERY',
                  'receipt': {'cleanup_confirmed': True, 'global_lock_released': True}})
            return {}
        return {'started': True, 'stopped': None}
    executor = object.__new__(RehearsedExecutor); executor.control = SimpleNamespace(remote=remote)
    monkeypatch.setattr('chaosgen.lab.approved_bridge.time.sleep', lambda seconds: None)
    result = bridge.halt(executor)
    assert result['confirmed']
    assert [action for node, action, args in calls] == ['status', 'stop']
    assert all(args == ('--episode', bridge.pack['run_id']) for node, action, args in calls)


def test_halt_network_failure_keeps_durable_cancel(tmp_path):
    bridge = create_bridge(tmp_path); bridge.approve('synthetic-owner')
    from chaosgen.lab.approved_bridge import write
    write(bridge.directory / 'state.json', {'run_id': bridge.pack['run_id'], 'phase': 'ARMING'})
    class FailedStop(FakeExecutor):
        def halt(self, pack, directory):
            raise RuntimeError('synthetic partition')
    with pytest.raises(RuntimeError): bridge.halt(FailedStop())
    assert bridge.cancelled()
    assert not (bridge.directory / 'halt-receipt.json').exists()


@pytest.mark.parametrize('phase,expected', [('COMPLETE', 0), ('UNCERTAIN_CLEANUP', 2), ('HALTED', 2)])
def test_owner_cli_never_reports_uncertain_run_as_success(tmp_path, monkeypatch, phase, expected):
    from scripts import lab_chain_owner as cli
    from chaosgen.lab import approved_bridge as module
    class FakeBridge:
        def __init__(self, *args): pass
        def start(self, executor):
            (tmp_path / 'state.json').write_text(json.dumps({'phase': phase}))
    monkeypatch.setattr(module, 'Bridge', FakeBridge)
    monkeypatch.setattr(module, 'RehearsedExecutor', lambda: None)
    monkeypatch.setattr(module, 'checked_pack', lambda *args: {'run_id': 'synthetic'})
    monkeypatch.setattr('sys.argv', ['lab_chain_owner.py', 'start', '--pack', 'synthetic',
                        '--sha256', 'synthetic', '--run-directory', str(tmp_path), '--owner-approved'])
    assert cli.main() == expected


def test_owner_cli_unconfirmed_halt_is_failure(tmp_path, monkeypatch):
    from scripts import lab_chain_owner as cli
    from chaosgen.lab import approved_bridge as module
    class FakeBridge:
        def __init__(self, *args): pass
        def halt(self, executor): return {'confirmed': False}
    monkeypatch.setattr(module, 'Bridge', FakeBridge)
    monkeypatch.setattr(module, 'RehearsedExecutor', lambda: None)
    monkeypatch.setattr(module, 'checked_pack', lambda *args: {'run_id': 'synthetic'})
    monkeypatch.setattr('sys.argv', ['lab_chain_owner.py', 'halt', '--pack', 'synthetic',
                        '--sha256', 'synthetic', '--run-directory', str(tmp_path), '--owner-approved'])
    assert cli.main() == 2


def test_seven_channel_adapter_and_missing_input(monkeypatch):
    raw = pd.DataFrame(np.ones((8, 7)), columns=lab.CHANNELS,
                       index=pd.date_range('2026-10-01', periods=8, freq='60s', tz='UTC'))
    calls = []
    def score(bundle, frame, **kwargs):
        calls.append(tuple(frame.columns))
        return pd.DataFrame({'status': ['SCOREABLE'] * 8, 'isolation_forest': [2.0] * 8,
                             'isolation_forest__alarm': [True] * 8}, index=raw.index)
    monkeypatch.setattr(lab, 'score', score)
    adapter = LabReplayAdapter({'models': {'isolation_forest': None},
        'thresholds': {'isolation_forest': {'value': 1.0}}}, manifest_sha256='synthetic')
    result = adapter.infer(raw, service='shippingservice', binding={})
    assert result['summary']['service_name'] == 'shippingservice'
    assert len(result['summary']['evidence']['resource_channels']) == 7
    assert calls == [lab.COLUMNS]
    other = adapter.infer(raw, service='recommendationservice', binding={})
    assert result['summary']['source_cluster_id'] != other['summary']['source_cluster_id']
    with pytest.raises(ValueError): adapter.infer(raw.iloc[:, :1], service='shippingservice', binding={})
    assert len(calls) == 2


def test_selection_keeps_current_without_evidence_and_rejects_holdout():
    assert select_candidate([])['action'] == 'KEEP_CURRENT'
    records = [{'candidate': name, 'split': 'final', 'episode_ids': []} for name in CANDIDATES]
    with pytest.raises(ValueError): select_candidate(records)


def test_selection_requires_same_cohort_and_never_promotes():
    records = [{'candidate': name, 'split': 'validation', 'episode_ids': [str(n) for n in range(8)],
                'cpu_episodes': 4, 'memory_episodes': 4, 'clean_bins': 120, 'event_f1': 0.5 + index * 0.1,
                'coverage': 1.0, 'row_false_alarm_ratio': 0.01, 'median_delay_seconds': 60}
               for index, name in enumerate(CANDIDATES)]
    assert select_candidate(records)['promotion_authorized'] is False
    records[0]['episode_ids'][0] = 'other'
    with pytest.raises(ValueError): select_candidate(records)
