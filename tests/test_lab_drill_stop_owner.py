"""Synthetic clocks and helper transport only; no SSH or credential access."""
import copy
from datetime import datetime, timezone
import importlib.util
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
import sys

import pytest


@pytest.fixture
def module():
    path = Path(__file__).resolve().parents[1] / 'scripts/lab_drill_stop_owner.py'
    spec = importlib.util.spec_from_file_location('independent_stop_test', path)
    result = importlib.util.module_from_spec(spec); spec.loader.exec_module(result)
    return result


def status(module):
    identity = {'episode': module.EPISODE, 'service': 'synthetic-shipping'}
    return {'state': {'request': identity}, 'started': True, 'stopped': None,
            'started_info': {'onset_utc': datetime.fromtimestamp(1000, timezone.utc).isoformat()}}


@pytest.mark.parametrize('duration,reason,expected', [(2, 'owner_stop', 'REMOVAL_TARGET_MET'),
    (31, 'owner_stop', 'MISSED_30_SECOND_TARGET'), (60, 'owner_stop', 'FAIL_GE_60_SECONDS'),
    (2, 'duration_expired', 'UNKNOWN')])
def test_polls_onset_then_single_stop_and_classifies(module, monkeypatch, duration, reason, expected):
    before = status(module); pack = {'gate_b': {'identity': before['state']['request']}}
    clock, calls = [1008.0], []
    monkeypatch.setattr(module.time, 'time', lambda: clock[0])
    monkeypatch.setattr(module.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(module.time, 'sleep', lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    def call(action):
        calls.append(action)
        if action == 'stop': clock[0] += duration; return None
        result = copy.deepcopy(before)
        if 'stop' in calls:
            result['stopped'] = {'episode': module.EPISODE, 'reason': reason, 'owned_workers_remaining': False}
        return result
    report = {}
    passed = module.measure(pack, call, report)
    assert calls.count('stop') == 1
    assert report['onset_relative_request_seconds'] == 10
    assert report['removal_result'] == expected
    assert passed is (expected == 'REMOVAL_TARGET_MET')
    assert report['overall_drill_pass'] is False


def test_drift_or_already_stopped_never_sends_stop(module):
    before = status(module)
    for drift in (True, False):
        record = copy.deepcopy(before)
        if drift: record['state']['request']['service'] = 'wrong-target'
        else: record['stopped'] = {'reason': 'duration_expired'}
        calls = []
        with pytest.raises(ValueError):
            module.measure({'gate_b': {'identity': before['state']['request']}},
                lambda action: calls.append(action) or record, {})
        assert calls == ['status']


def test_native_output_preserved_before_parse_failure(module, monkeypatch, tmp_path):
    monkeypatch.setattr(module.subprocess, 'run', lambda *args, **kwargs:
                        SimpleNamespace(returncode=0, stdout=b'{malformed', stderr=b''))
    with pytest.raises(json.JSONDecodeError): module.remote('status', tmp_path)
    assert next(tmp_path.glob('*.stdout')).read_bytes() == b'{malformed'


def test_timeout_preserves_partial_status_and_is_not_retried(module, monkeypatch, tmp_path):
    calls = []
    def run(*args, **kwargs):
        calls.append(True)
        raise subprocess.TimeoutExpired('synthetic-ssh', 4, output=b'partial')
    monkeypatch.setattr(module.subprocess, 'run', run)
    with pytest.raises(subprocess.TimeoutExpired): module.remote('status', tmp_path)
    assert calls == [True]
    assert next(tmp_path.glob('*.stdout')).read_bytes() == b'partial'


def test_post_stop_parse_error_still_saves_unknown_measurement(module, monkeypatch, tmp_path):
    monkeypatch.setattr(module, 'checked_pack', lambda: {})
    monkeypatch.setattr(module, 'OUTPUT', tmp_path / 'owner-results')
    monkeypatch.setattr(sys, 'argv', ['stop-owner', '--owner-run'])
    def measure(pack, call, report, ready=None):
        report.update(stop_attempted=True, stop_requested_utc='2026-10-28T00:00:00+00:00')
        raise json.JSONDecodeError('synthetic post-stop parse failure', '', 0)
    monkeypatch.setattr(module, 'measure', measure)
    assert module.main() == 2
    report = json.loads((module.OUTPUT / 'owner-stop-measurement.json').read_text())
    assert report['stop_attempted'] is True and report['removal_result'] == 'UNKNOWN'
    assert report['overall_drill_pass'] is False


def test_default_preflight_never_calls_remote(module, monkeypatch):
    monkeypatch.setattr(module, 'checked_pack', lambda: {})
    monkeypatch.setattr(sys, 'argv', ['stop-owner'])
    monkeypatch.setattr(module, 'remote', lambda *args: pytest.fail('preflight cannot connect'))
    assert module.main() == 0


def test_fresh_attempt_arguments_and_observer_heartbeat(module, monkeypatch, tmp_path):
    output = tmp_path / 'new-observer'
    monkeypatch.setattr(module, 'checked_pack', lambda: {'observer_directory': str(output)})
    monkeypatch.setattr(sys, 'argv', ['stop-owner', '--owner-run', '--pack', str(tmp_path / 'pack.json'),
        '--sha256', 'synthetic-pin', '--episode', '753bf0f7-ae21-4a22-b430-0772a86a0d5b', '--output', str(output)])
    def measure(pack, call, report, ready):
        ready()
        value = json.loads((output / 'ready.json').read_text())
        assert value['phase'] == 'OBSERVING' and value['pack_sha256'] == 'synthetic-pin'
        assert value['run_id'] == '753bf0f7-ae21-4a22-b430-0772a86a0d5b'
        return False
    monkeypatch.setattr(module, 'measure', measure)
    assert module.main() == 2
    assert json.loads((output / 'ready.json').read_text())['phase'] == 'STOPPED'
