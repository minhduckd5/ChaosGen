"""Synthetic memory admission, stop/expiry qualification and refusal evidence."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace
import time
import uuid

import pytest

from chaosgen.lab import memory_pilot as m
from tests.test_lab_cpu_pilot import binding, FakeExecutor, ready


def fixture(tmp_path, service='recommendationservice'):
    worker, termination = m.PROFILES[service]
    pack = {'schema': 'lab-memory-pilot-review/1', 'run_id': str(uuid.uuid4()), 'service': service,
        'worker': worker, 'termination': termination, 'dose': 'low', 'duration_seconds': 30,
        'clock_contract': m.cpu.CONTRACT['version'], 'binding_policy': 'resolve-once-before-approval',
        'source_sha256': {name: m.cpu.pin(m.cpu.ROOT/name) for name in m.SOURCES},
        **{k+'_directory': str(tmp_path/k) for k in ('preflight', 'run', 'observer')}}
    path = tmp_path/'pack.json'
    path.write_text(json.dumps(pack))
    target = binding(pack['run_id'])
    for key in ('identity', 'request'):
        target[key].update(service=service, kind='memory')
    target['baseline_memory_events'] = {'oom': 0, 'oom_kill': 0}
    return m.MemoryPilot(path, m.cpu.pin(path)), target


class Executor(FakeExecutor):
    def qualify(self, pack, directory):
        value = super().qualify(pack, directory)
        m.cpu.write(directory/'memory.json', {'collected_monotonic': time.monotonic()})
        return value

    def run(self, pack, directory):
        receipt = super().run(pack, directory)
        path = Path(pack['observer_directory'])/'result.json'
        observed = json.loads(path.read_bytes())
        observed['termination'] = pack['termination']
        m.cpu.write(path, observed)
        receipt['completed'] = pack['termination'] == 'duration_expired'
        receipt['stop_receipt'] = {'reason': pack['termination']}
        if not receipt['completed']:
            receipt['abort_reason'] = 'ValueError: Episode ended early or without normal expiry'
        return receipt


@pytest.mark.parametrize('service', list(m.PROFILES))
def test_one_shot_owner_flow_with_expected_termination(tmp_path, service):
    pilot, target = fixture(tmp_path, service)
    executor = Executor(target)
    pilot.preflight(executor)
    pilot.approve('SYNTHETIC_OWNER')
    ready(pilot)
    pilot.start(executor)
    assert json.loads((pilot.directory/'state.json').read_bytes())['phase'] == 'COMPLETE'
    assert executor.executions == executor.recoveries == 1
    with pytest.raises(FileExistsError):
        pilot.start(executor)


@pytest.mark.parametrize('change', ['payload', 'over_headroom', 'missing_current', 'negative_current'])
def test_payload_and_full_budget_headroom_refuse(change):
    memory = 128*2**20
    limits = {'memory_budget_bytes': 6710886, 'payload_bytes': 2516582}
    current = 0
    if change == 'payload':
        limits['payload_bytes'] = 0
    elif change == 'over_headroom':
        current = int(.8*memory)-limits['memory_budget_bytes']+1
    elif change == 'missing_current':
        current = None
    else:
        current = -1
    with pytest.raises(ValueError):
        m.headroom(memory, current, limits)


def test_small_budget_has_no_positive_payload():
    with pytest.raises(ValueError):
        m.headroom(64*2**20, 0, {'memory_budget_bytes': 3355443, 'payload_bytes': 0})


def test_stale_headroom_receipt_blocks_approval(tmp_path):
    pilot, target = fixture(tmp_path)
    pilot.preflight(Executor(target))
    m.cpu.write(Path(pilot.pack['preflight_directory'])/'memory.json', {'collected_monotonic': time.monotonic()-11})
    with pytest.raises(ValueError):
        pilot.approve('SYNTHETIC_OWNER')
    assert not pilot.directory.exists()


def status(pack):
    return {'started': True, 'state': {'request': pack['binding']['request']},
        'started_info': {'actual_cap': pack['binding']['limits'], 'onset_monotonic': 10., 'onset_utc': '2026-10-30T09:00:00+00:00'},
        'stopped': {'episode': pack['run_id'], 'reason': pack['termination'], 'owned_workers_remaining': False,
            'removed_monotonic': 40., 'removed_utc': '2026-10-30T09:00:30+00:00',
            'kernel_metrics': {'memory.max': str(pack['binding']['limits']['memory_budget_bytes']),
                'memory.peak': str(pack['binding']['limits']['payload_bytes']+1), 'memory.events': 'oom 0\noom_kill 0'}}}


@pytest.mark.parametrize('change', ['wrong_reason', 'oom', 'bad_cap', 'no_payload', 'wrong_kind', 'pid', 'remaining', 'wall_step', 'bad_utc'])
def test_invalid_memory_removal_cannot_pass(tmp_path, change):
    pilot, target = fixture(tmp_path)
    pack = {**pilot.pack, 'binding': target}
    value = copy.deepcopy(status(pack))
    if change == 'wrong_reason': value['stopped']['reason'] = 'owner_stop'
    elif change == 'oom': value['stopped']['kernel_metrics']['memory.events'] = 'oom 1\noom_kill 0'
    elif change == 'bad_cap': value['stopped']['kernel_metrics']['memory.max'] = '1'
    elif change == 'no_payload': value['stopped']['kernel_metrics']['memory.peak'] = '1'
    elif change == 'wrong_kind': value['state']['request']['kind'] = 'cpu'
    elif change == 'pid': value['state']['request']['app_pid'] += 1
    elif change == 'remaining': value['stopped']['owned_workers_remaining'] = True
    elif change == 'wall_step': value['stopped']['removed_utc'] = '2026-10-30T09:00:35+00:00'
    else: value['stopped']['removed_utc'] = '2026-10-30T16:00:30+07:00'
    with pytest.raises(ValueError):
        m.validate_removal(pack, value)


@pytest.mark.parametrize('service', list(m.PROFILES))
def test_memory_discovery_accepts_only_declared_worker(tmp_path, service):
    pilot, _ = fixture(tmp_path, service)
    uid = str(uuid.uuid4())
    line = f'{service}-synthetic|{uid}|{pilot.pack["worker"]}|app,200m,128Mi;|app,containerd://'+('a'*64)+',true,0,;'
    executor = object.__new__(m.MemoryExecutor)
    assert executor.parse_discovered(line, pilot.pack)['kind'] == 'memory'
    with pytest.raises(ValueError):
        executor.parse_discovered(line.replace(pilot.pack['worker'], 'wrong-worker'), pilot.pack)


def test_memory_stage_is_complete_and_closed():
    compile(m.MEMORY_STAGE, '<memory-stage>', 'exec')
    compile(m.MEMORY_READ, '<memory-read>', 'exec')
    assert "i['kind']!='memory'" in m.MEMORY_STAGE
    assert 'O_EXCL' in m.MEMORY_STAGE
    assert 'resolve_identity' in m.MEMORY_STAGE


@pytest.mark.parametrize('service', list(m.PROFILES))
def test_observer_uses_exact_stop_or_expiry_without_retries(tmp_path, monkeypatch, service):
    pilot, target = fixture(tmp_path, service)
    pilot.preflight(Executor(target))
    pilot.approve('SYNTHETIC_OWNER')
    m.cpu.write(pilot.directory/'state.json', {'phase': 'EXECUTING'})
    timer = SimpleNamespace(tick=time.monotonic())
    monkeypatch.setattr(m.time, 'monotonic', lambda: timer.tick)
    monkeypatch.setattr(m.time, 'sleep', lambda seconds: setattr(timer, 'tick', timer.tick+seconds))
    calls = []
    final = status(pilot.pack)
    def remote(pack, action, directory):
        calls.append(action)
        if action == 'stop':
            return None
        if calls.count('status') == 1:
            return {'started': False, 'stopped': None}
        if service == 'recommendationservice' or 'stop' in calls:
            return final
        return {**final, 'stopped': None}
    executor = SimpleNamespace(observer_remote=remote,
        memory_read=lambda pack, directory: {'request': target['request'], 'events': target['baseline_memory_events']})
    result = m.observe(pilot, executor)
    assert result['passed'] is True
    assert calls.count('stop') == (1 if service == 'shippingservice' else 0)


def test_early_stop_does_not_mask_unrelated_controller_abort(tmp_path):
    pilot, _ = fixture(tmp_path, 'shippingservice')
    receipt = {'completed': False, 'stop_receipt': {'reason': 'owner_stop'}, 'abort_reason': 'ValueError: unhealthy'}
    assert not pilot.completion_ok(receipt, {'termination': 'owner_stop'})


def test_observer_saves_native_bytes_before_parse_error(tmp_path, monkeypatch):
    pilot, _ = fixture(tmp_path)
    executor = object.__new__(m.MemoryExecutor)
    executor.control = SimpleNamespace(ssh_args=lambda *args: ['SYNTHETIC_NO_NETWORK'])
    monkeypatch.setattr(m.subprocess, 'run', lambda *a, **k: SimpleNamespace(returncode=0, stdout=b'not-json', stderr=b'synthetic'))
    with pytest.raises(json.JSONDecodeError):
        executor.observer_remote(pilot.pack, 'status', tmp_path)
    assert [p.read_bytes() for p in tmp_path.glob('*-status.stdout')] == [b'not-json']


def test_memory_read_rejects_wrong_swap_cap(tmp_path):
    pilot, target = fixture(tmp_path)
    executor = object.__new__(m.MemoryExecutor)
    value = {'request': target['request'], 'limits': target['limits'], 'current': 0,
        'events': target['baseline_memory_events'],
        'child_caps': {'memory.max': str(target['limits']['memory_budget_bytes']), 'memory.swap.max': 'max'}}
    executor.control = SimpleNamespace(HOSTS={pilot.pack['worker']: 'SYNTHETIC_HOST'}, command=lambda *a, **k: value)
    with pytest.raises(ValueError):
        executor.memory_read({**pilot.pack, 'binding': target}, tmp_path)


def test_uncertain_memory_cleanup_blocks_recovery(tmp_path):
    pilot, target = fixture(tmp_path)
    executor = Executor(target)
    executor.clean = False
    pilot.preflight(executor)
    pilot.approve('SYNTHETIC_OWNER')
    ready(pilot)
    pilot.start(executor)
    assert json.loads((pilot.directory/'state.json').read_bytes())['phase'] == 'UNCERTAIN_CLEANUP'
    assert executor.recoveries == 0
