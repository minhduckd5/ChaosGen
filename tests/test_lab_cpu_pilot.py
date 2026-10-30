"""Generated identities, local journals and fake executors only; no lab access."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace
import time
import uuid

import pytest

from chaosgen.lab import cpu_pilot as p
from tests.test_lab_clock_alignment import fixture as clock_fixture


def binding(episode):
    uid, cid = str(uuid.uuid4()), 'a'*64
    identity = {'episode': episode, 'service': 'recommendationservice', 'namespace': 'default',
                'kind': 'cpu', 'dose': 'low', 'duration_seconds': 30, 'cpu_limit_cores': .2,
                'memory_limit_bytes': 128*2**20, 'scope': 'pod', 'pod_uid': uid, 'container_id': cid,
                'target_cgroup': '/sys/fs/cgroup/kubepods.slice/kubepods-burstable.slice/kubepods-burstable-pod'+uid.replace('-', '_')+'.slice'}
    return {'identity': identity, 'request': {**identity, 'app_pid': 10, 'app_start_ticks': 100},
            'limits': {'cpu_quota_us': 1000, 'memory_budget_bytes': 6710886, 'payload_bytes': 2516582, 'target_inode': 1000},
            'baseline_target': {'uid': uid, 'container_id': cid, 'ready': True, 'restarts': 0, 'oom': False}}


def make_pilot(tmp_path):
    pack = {'schema': 'lab-cpu-pilot-review/1', 'run_id': str(uuid.uuid4()), 'service': 'recommendationservice',
            'worker': 'k3s-worker1', 'cpu_cores': .01, 'duration_seconds': 30,
            'clock_contract': p.CONTRACT['version'], 'binding_policy': 'resolve-once-before-approval',
            'source_sha256': {name: p.pin(p.ROOT/name) for name in p.SOURCES},
            **{key+'_directory': str(tmp_path/key) for key in ('preflight', 'run', 'observer')}}
    path = tmp_path/'review.json'
    path.write_text(json.dumps(pack), encoding='utf-8')
    return p.CpuPilot(path, p.pin(path)), binding(pack['run_id'])


class FakeExecutor:
    def __init__(self, target):
        self.target, self.executions, self.recoveries = target, 0, 0
        self.qualified, self.clean, self.observed, self.cancel = True, True, True, False

    def qualify(self, pack, directory):
        if not self.qualified:
            raise ValueError('SYNTHETIC admission failed')
        return copy.deepcopy(self.target)

    def prepare(self, pack, directory, cancelled):
        if self.cancel:
            p.write(directory/'cancel.json', {'run_id': pack['run_id']})

    def run(self, pack, directory):
        self.executions += 1
        approval = json.loads((directory/'approval.json').read_bytes())
        p.write(Path(pack['observer_directory'])/'result.json',
                {'passed': self.observed, 'run_id': pack['run_id'],
                 'pack_sha256': approval['pack_sha256'], 'binding_sha256': approval['binding_sha256']})
        return {'episode': pack['run_id'], 'completed': True, 'cleanup_confirmed': self.clean,
                'global_lock_released': self.clean, 'target_readback': {'target_identity_unchanged': True}}

    def recover(self, pack, directory):
        self.recoveries += 1
        return {'passed': True, 'elapsed_seconds': 420, 'observations': ['SYNTHETIC_ONLY']}


def ready(pilot):
    directory = Path(pilot.pack['observer_directory'])
    directory.mkdir()
    p.write(directory/'ready.json', {'phase': 'OBSERVING', 'run_id': pilot.pack['run_id'],
            'pack_sha256': pilot.sha256, 'binding_sha256': p.pin(Path(pilot.pack['preflight_directory'])/'binding.json'),
            'updated_unix': time.time(), 'updated_monotonic': time.monotonic()})


def approved(tmp_path):
    pilot, target = make_pilot(tmp_path)
    executor = FakeExecutor(target)
    pilot.preflight(executor)
    pilot.approve('SYNTHETIC_OWNER')
    ready(pilot)
    return pilot, executor


def test_success_saves_one_execution_and_recovery(tmp_path):
    pilot, executor = approved(tmp_path)
    pilot.start(executor)
    assert json.loads((pilot.directory/'state.json').read_bytes())['phase'] == 'COMPLETE'
    assert executor.executions == executor.recoveries == 1
    with pytest.raises(FileExistsError):
        pilot.start(executor)
    assert executor.executions == 1


def test_failed_preflight_cannot_approve_or_overwrite_evidence(tmp_path):
    pilot, target = make_pilot(tmp_path)
    executor = FakeExecutor(target)
    executor.qualified = False
    with pytest.raises(ValueError):
        pilot.preflight(executor)
    assert not json.loads((Path(pilot.pack['preflight_directory'])/'result.json').read_bytes())['passed']
    with pytest.raises(ValueError):
        pilot.approve('SYNTHETIC_OWNER')
    with pytest.raises(FileExistsError):
        pilot.preflight(executor)
    assert not pilot.directory.exists()


@pytest.mark.parametrize('field,value', [('service','shippingservice'),('worker','k3s-worker2'),('cpu_cores',.02),('duration_seconds',120)])
def test_other_scope_cannot_reuse_cpu_pack(tmp_path, field, value):
    pilot, _ = make_pilot(tmp_path)
    pack = json.loads(pilot.pack_path.read_bytes())
    pack[field] = value
    pilot.pack_path.write_text(json.dumps(pack))
    with pytest.raises(ValueError):
        p.CpuPilot(pilot.pack_path, p.pin(pilot.pack_path))


def test_mutated_binding_after_approval_stops_before_dispatch(tmp_path):
    pilot, executor = approved(tmp_path)
    path = Path(pilot.pack['preflight_directory'])/'binding.json'
    value = json.loads(path.read_bytes())
    value['request']['app_pid'] = 11
    p.write(path, value)
    with pytest.raises(ValueError):
        pilot.start(executor)
    assert executor.executions == 0


def test_missing_or_stale_observer_does_not_consume_start(tmp_path):
    pilot, executor = approved(tmp_path)
    lease = Path(pilot.pack['observer_directory'])/'ready.json'
    value = json.loads(lease.read_bytes())
    value['updated_monotonic'] -= 10
    p.write(lease, value)
    with pytest.raises(ValueError):
        pilot.start(executor)
    assert not (pilot.directory/'started.json').exists()
    assert executor.executions == 0


def test_cancel_during_admission_prevents_execute(tmp_path):
    pilot, executor = approved(tmp_path)
    executor.cancel = True
    with pytest.raises(ValueError):
        pilot.start(executor)
    assert executor.executions == 0
    assert (pilot.directory/'started.json').exists()


def test_uncertain_cleanup_never_declares_completion_or_recovery(tmp_path):
    pilot, executor = approved(tmp_path)
    executor.clean = False
    pilot.start(executor)
    assert json.loads((pilot.directory/'state.json').read_bytes())['phase'] == 'UNCERTAIN_CLEANUP'
    assert executor.executions == 1 and executor.recoveries == 0


def test_failed_observation_still_recovers_but_is_not_success(tmp_path):
    pilot, executor = approved(tmp_path)
    executor.observed = False
    pilot.start(executor)
    assert json.loads((pilot.directory/'state.json').read_bytes())['phase'] == 'FAILED_QUALIFICATION'
    assert executor.recoveries == 1


@pytest.mark.parametrize('field', ['app_pid','limits','baseline_target'])
def test_live_drift_is_rejected_before_staging(tmp_path, field):
    pilot, executor = approved(tmp_path)
    live = copy.deepcopy(pilot.pack['binding'])
    if field == 'app_pid':
        live['request']['app_pid'] += 1
    elif field == 'limits':
        live['limits']['target_inode'] += 1
    else:
        live['baseline_target']['restarts'] += 1
    transport = object.__new__(p.CpuPilotExecutor)
    transport.qualify = lambda pack, directory: live
    with pytest.raises(ValueError, match='differs from approval'):
        transport.prepare(pilot.pack, pilot.directory, lambda: False)


def test_clock_probe_is_inside_preflight_and_preserves_failed_response(tmp_path):
    pilot, target = make_pilot(tmp_path)
    transport = object.__new__(p.CpuPilotExecutor)
    transport.discover = lambda pack: target['identity']
    body = clock_fixture()
    body['data']['result'] = []
    transport.control = SimpleNamespace(get_json=lambda *args: body)
    with pytest.raises(ValueError, match='alignment'):
        pilot.preflight(transport)
    directory = Path(pilot.pack['preflight_directory'])
    assert (directory/'clock-response.json').exists()
    assert not json.loads((directory/'result.json').read_bytes())['passed']
    assert not (directory/'binding.json').exists()


def test_preflight_clock_records_but_does_not_gate_laptop_offset(tmp_path):
    transport = object.__new__(p.CpuPilotExecutor)
    transport.control = SimpleNamespace(get_json=lambda *args: clock_fixture())
    transport.clock(tmp_path)
    result = json.loads((tmp_path/'clock-result.json').read_bytes())
    assert result['passed']
    assert result['operator_clock_metadata']['absolute_offset_gated'] is False
    assert abs(result['operator_clock_metadata']['laptop_minus_prometheus_seconds']) > 100


def test_target_metadata_is_narrow_and_closed(tmp_path):
    pilot, target = make_pilot(tmp_path)
    identity = target['identity']
    line = ('recommendationservice-SYNTHETIC|'+identity['pod_uid']+'|k3s-worker1|server,200m,128Mi;|'
            'server,containerd://'+identity['container_id']+',true,0,;')
    assert p.parse_target(line, pilot.pack['run_id']) == identity
    for bad in (line.replace('200m','100m'), line.replace('k3s-worker1','k3s-worker2'), line+'\n'+line,
                line.replace(',true,',',false,'), line.replace('128Mi','bad')):
        with pytest.raises(ValueError):
            p.parse_target(bad, pilot.pack['run_id'])


def test_rehearsed_source_bytes_stay_pinned():
    assert all(p.pin(p.ROOT/name) == expected for name,expected in p.REHEARSED.items())


@pytest.mark.parametrize('reason', ['duration_expired', 'owner_stop'])
def test_independent_observer_accepts_only_normal_expiry(tmp_path, monkeypatch, reason):
    pilot, target = make_pilot(tmp_path)
    pilot.preflight(FakeExecutor(target))
    pilot.approve('SYNTHETIC_OWNER')
    p.write(pilot.directory/'state.json', {'phase': 'EXECUTING', 'run_id': pilot.pack['run_id']})
    onset = {'onset_monotonic': 100., 'onset_utc': '2026-10-30T00:00:00+00:00'}
    statuses = iter([{'started': False, 'stopped': None},
                     {'started': True, 'started_info': onset, 'state': {'request': target['request']}, 'stopped': None},
                     {'started': True, 'started_info': onset, 'state': {'request': target['request']},
                      'stopped': {'episode': pilot.pack['run_id'], 'reason': reason,
                                  'removed_monotonic': 130., 'owned_workers_remaining': False}}])
    calls = []
    def remote(*args):
        calls.append(args)
        return next(statuses)
    timer = SimpleNamespace(tick=1000., time=time.time)
    timer.monotonic = lambda: timer.tick
    timer.sleep = lambda seconds: setattr(timer, 'tick', timer.tick+seconds)
    monkeypatch.setattr(p, 'time', timer)
    executor = SimpleNamespace(control=SimpleNamespace(remote=remote))
    if reason == 'duration_expired':
        assert p.observe(pilot, executor)['passed'] is True
    else:
        with pytest.raises(ValueError):
            p.observe(pilot, executor)
    result = json.loads((Path(pilot.pack['observer_directory'])/'result.json').read_bytes())
    assert result['passed'] is (reason == 'duration_expired')
    assert not result['stop_attempted']
    assert all(args[1] == 'status' for args in calls)


def test_expired_approval_stops_before_consuming_start(tmp_path):
    pilot, executor = approved(tmp_path)
    path = pilot.directory/'approval.json'
    value = json.loads(path.read_bytes())
    value['expires_monotonic'] = time.monotonic()-1
    p.write(path, value)
    with pytest.raises(ValueError):
        pilot.start(executor)
    assert executor.executions == 0 and not (pilot.directory/'started.json').exists()


def test_cancel_before_arm_does_not_dispatch(tmp_path):
    pilot, executor = approved(tmp_path)
    p.write(pilot.directory/'cancel.json', {'run_id': pilot.pack['run_id']})
    pilot.start(executor)
    assert executor.executions == 0
    assert json.loads((pilot.directory/'state.json').read_bytes())['phase'] == 'CANCELLED_BEFORE_ARM'
