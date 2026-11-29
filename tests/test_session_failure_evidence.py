"""Fake failures retain their cause and duplicate targets do not duplicate health I/O."""
import importlib.util
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
from urllib.error import URLError

import pytest

from chaosgen.lab import counted_executor as c
from chaosgen.lab.counted_session import CountedSession
from tests.test_counted_session import cells, Clock, FakeExecutor


def test_session_retains_timeout_operation_without_command_arguments(tmp_path):
    class Executor(FakeExecutor):
        def observe(self, selected):
            raise subprocess.TimeoutExpired(['ssh', 'synthetic-host', 'synthetic-private-argument'], 4)
    clock = Clock(); runner = CountedSession('gate-c', cells(), tmp_path/'run', clock=clock)
    with pytest.raises(subprocess.TimeoutExpired): runner.run(Executor(clock), owner_approved=True)
    record = json.loads((runner.directory/'session.json').read_bytes())
    assert record['command_executable'] == 'ssh' and record['timeout_seconds'] == 4
    assert record['failed_phase'] == 'PRE_CALM' and record['phase'] == 'STOPPED_NO_RESUME'
    assert 'synthetic-private-argument' not in (runner.directory/'session.json').read_text()


@pytest.mark.parametrize('message, expected', [
    ('Frontend reset or scrape gap', 'Frontend reset or scrape gap'),
    ('synthetic-private-payload', 'UNCLASSIFIED'),
])
def test_session_records_safe_reason_and_source_without_exception_payload(tmp_path, message, expected):
    path = Path(__file__).resolve().parents[1]/'chaosgen/lab/error_safety.py'
    namespace = {}
    exec(compile('def check(message):\n    raise ValueError(message)\n', str(path), 'exec'), namespace)
    class Executor(FakeExecutor):
        def observe(self, selected):
            namespace['check'](message)
    clock = Clock(); runner = CountedSession('gate-c', cells(), tmp_path/'run', clock=clock)
    with pytest.raises(ValueError): runner.run(Executor(clock), owner_approved=True)
    text = (runner.directory/'session.json').read_text()
    state = json.loads(text)
    assert state['diagnostic']['reason'] == expected
    assert state['diagnostic']['source_frames'][-1] == {
        'source': 'chaosgen/lab/error_safety.py', 'function': 'check', 'line': 2}
    assert 'synthetic-private-payload' not in text
    assert state['phase'] == 'STOPPED_NO_RESUME'
    assert all(cell['status'] == 'NOT_RUN' for cell in state['cells'])


def test_final_export_error_cannot_mask_primary_session_failure(tmp_path, monkeypatch):
    path = Path(__file__).resolve().parents[1]/'scripts/lab_session_owner.py'
    spec = importlib.util.spec_from_file_location('owner_failure_test', path)
    owner = importlib.util.module_from_spec(spec); spec.loader.exec_module(owner)
    output = tmp_path/'run'
    pack = {'mode': 'rehearsal', 'cells': [], 'evidence_directory': str(output), 'session_id': 'synthetic'}
    monkeypatch.setattr(owner, 'reviewed_pack', lambda *a: pack)
    def run(executor, owner_approved):
        output.mkdir(); raise subprocess.TimeoutExpired(['ssh'], 4)
    monkeypatch.setattr(owner, 'RehearsalSession', lambda *a: SimpleNamespace(run=run))
    monkeypatch.setattr(owner, 'CountedExecutor', lambda *a: SimpleNamespace(control=None))
    def export(*args): raise URLError('synthetic export outage')
    monkeypatch.setattr(owner, 'export_session', export)
    alerts = []  # the real alert spawns a Windows MessageBox
    monkeypatch.setattr(owner, 'notify_stop', alerts.append)
    monkeypatch.setattr(owner.sys, 'argv', ['owner', '--pack', str(tmp_path/'pack.json'), '--sha256', '0'*64,
        '--owner-approved', '--owner', 'synthetic', '--until', '2099-01-01T00:00:00+00:00'])
    with pytest.raises(subprocess.TimeoutExpired): owner.main()
    failure = json.loads((output/'session-failure.json').read_bytes())
    assert failure['exception_type'] == 'TimeoutExpired'
    assert failure['diagnostic']['reason'] == 'UNCLASSIFIED'
    assert not (output/'owner-receipt.json').exists()
    assert alerts == [output]


def test_counted_observation_reads_each_service_once(monkeypatch):
    executor = c.CountedExecutor.__new__(c.CountedExecutor)
    executor.path, executor.digest, executor.review = None, None, {'mode': 'gate-c'}
    executor.require_approval = lambda: None
    executor.baselines, executor.bindings = {}, {}
    calls = []
    def snapshot(identity, worker, intervals):
        calls.append(identity['service']); return {'target': {'service': identity['service']}}
    executor.control = SimpleNamespace(scrape_intervals=lambda: {}, snapshot=snapshot,
        healthy=lambda *a: True, workers_clear=lambda: True,
        kubectl=lambda *a: {'data': {'phase': 'idle', 'episode': '', 'worker': ''}}, LOCK='synthetic')
    monkeypatch.setattr(c, 'reviewed_pack', lambda *a: {})
    result = executor.observe(cells())
    assert len(calls) == len(set(calls)) == 4 and len(result['observations']) == 4
    assert result['passed'] is True


def test_scheduler_observation_records_inventory_outside_fault(monkeypatch):
    executor = c.CountedExecutor.__new__(c.CountedExecutor)
    executor.path, executor.digest, executor.review = None, None, {'mode': 'gate-c'}
    executor.require_approval = lambda: None
    executor.baselines, executor.bindings = {}, {}
    executor.control = SimpleNamespace(scrape_intervals=lambda: {},
        snapshot=lambda identity, worker, intervals: {'target': {'service': identity['service']},
            'error_counts': {'slow': {'sources': [{'series_sha256': 'fixed', 'status': '500'}]}}},
        healthy=lambda *a: True, workers_clear=lambda: True,
        kubectl=lambda *a: {'data': {'phase': 'idle', 'episode': '', 'worker': ''}},
        LOCK='synthetic', _frontend_series_inventory={})
    monkeypatch.setattr(c, 'reviewed_pack', lambda *a: {})
    assert executor.observe(cells())['passed'] is True
    assert executor.control._frontend_series_inventory == {'fixed': '500'}
