"""Eight synthetic cells, fake time and fake single-fault executor; no lab I/O."""
import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import uuid
from types import SimpleNamespace

import pytest

from chaosgen.lab.counted_admission import (
    SERVICES, counted_label, identity_hash, load_rehearsed, staging_design, validate_cells, validate_label,
)
from chaosgen.lab.counted_session import CountedSession
from chaosgen.lab.recovery_observer import InventoryReadTimeout, TransientReadError


def cells(session='gate-c'):
    rows = []
    for index, service in enumerate(SERVICES):
        pod = str(uuid.uuid5(uuid.NAMESPACE_DNS, 'synthetic-pod-' + service))
        for kind in ('cpu', 'memory'):
            full = (index < 2) == (session == 'gate-c')
            rows.append({'slot': f'{session}-attempt-{len(rows)+1:02d}',
                'worker': 'k3s-worker1' if index < 2 else 'k3s-worker2', 'identity': {
                    'episode': str(uuid.uuid5(uuid.NAMESPACE_DNS, 'synthetic-' + session + service + kind)),
                    'service': service, 'kind': kind, 'namespace': 'default', 'dose': 'full' if full else 'low',
                    'duration_seconds': 120, 'cpu_limit_cores': .2, 'memory_limit_bytes': 128 * 2**20,
                    'pod_uid': pod, 'container_id': str(index + 1) * 64, 'scope': 'pod',
                    'target_cgroup': '/sys/fs/cgroup/kubepods.slice/kubepods-burstable.slice/kubepods-burstable-pod'
                                     + pod.replace('-', '_') + '.slice'}})
    return rows


class Clock:
    def __init__(self): self.value = 0.
    def monotonic(self): return self.value
    def sleep(self, seconds): self.value += seconds


def test_frontend_followup_counts_full_window_after_inventory_retry(tmp_path):
    clock = Clock()
    session = CountedSession('gate-c', cells(), tmp_path, clock=clock)
    inventory_calls = 0

    def workers_clear():
        nonlocal inventory_calls
        inventory_calls += 1
        if inventory_calls == 2:
            clock.sleep(8)
            raise InventoryReadTimeout('Worker inventory read timed out')
        return True

    control = SimpleNamespace(command=lambda *args: None, get_json=lambda *args: None,
                              workers_clear=workers_clear, LOCK='synthetic',
                              kubectl=lambda *args: {'data': {'phase': 'idle', 'episode': '', 'worker': ''}})
    executor = SimpleNamespace(control=control, post_removal_policy=True, retry_inventory=True,
                               observe=lambda _: {'passed': True})
    result = session.observe(executor, tmp_path, 'FOLLOWUP', 900)
    assert clock.monotonic() == 920
    assert result['gaps'] == []


class FakeExecutor:
    def __init__(self, clock, fail=None):
        self.clock, self.fail, self.starts, self.active = clock, fail, [], False

    def observe(self, all_cells):
        assert len(all_cells) == 8 and not self.active
        return {'passed': not (self.fail == 'health' and self.starts), 'label': 'SYNTHETIC'}

    def admit(self, cell, directory):
        if self.fail == 'cancel':
            (directory.parent / 'cancel.json').write_text('{}')
        return {'passed': self.fail != 'admission', 'identity_sha256': identity_hash(cell['identity'])}

    def execute(self, identity, worker, output):
        assert not self.active
        state = json.loads((output.parent.parent / 'session.json').read_text())
        assert next(row for row in state['cells'] if row['episode'] == identity['episode'])['status'] == 'RUNNING'
        self.active = True
        self.starts.append((identity['episode'], self.clock.monotonic()))
        if self.fail == 'execute': raise RuntimeError('synthetic uncertain execute')
        self.clock.sleep(120)
        self.active = False
        return {'episode': identity['episode'], 'completed': True,
                'cleanup_confirmed': self.fail != 'cleanup', 'global_lock_released': True}

    def labels(self, cell, receipt):
        identity = cell['identity']; start = self.starts[-1][1]
        stamp = lambda value: datetime.fromtimestamp(1793190000 + value, timezone.utc).isoformat()
        return {'schema': 'lab-actual-fault-label/1', **{k: identity[k] for k in
                ('episode', 'service', 'pod_uid', 'kind', 'dose')}, 'counted': True,
                'onset_utc': stamp(start), 'removed_utc': stamp(start+120),
                'onset_monotonic': start, 'removed_monotonic': start+120}


def test_serial_eight_faults_spacing_followup_and_final_recovery(tmp_path):
    clock = Clock(); executor = FakeExecutor(clock)
    runner = CountedSession('gate-c', cells(), tmp_path/'session', clock=clock)
    state = runner.run(executor, owner_approved=True)
    assert state['phase'] == 'COMPLETE' and len(executor.starts) == 8
    assert all(row['status'] == 'COMPLETE' for row in state['cells'])
    assert all(b[1] - a[1] >= 1200 for a, b in zip(executor.starts, executor.starts[1:]))
    for cell in runner.cells:
        directory = runner.directory/cell['slot']
        for phase, duration in [('PRE_CALM', 420), ('FOLLOWUP', 900)]:
            progress = json.loads((directory/(phase+'-progress.json')).read_text())
            assert progress['elapsed_seconds'] >= duration
        assert json.loads((directory/'actual-label.json').read_text())['counted'] is True
    assert json.loads((runner.directory/'FINAL_RECOVERY-progress.json').read_text())['elapsed_seconds'] >= 420


def test_pre_calm_metadata_failure_is_saved_before_any_dispatch(tmp_path, monkeypatch):
    from chaosgen.lab import error_safety

    clock = Clock()
    executor = FakeExecutor(clock)
    runner = CountedSession('gate-c', cells(), tmp_path/'session', clock=clock)
    control = SimpleNamespace(
        healthy=lambda *a: None, health_query=lambda _: 'synthetic',
        get_json=lambda *a: {'status': 'success', 'data': {'resultType': 'vector', 'result': []}},
    )
    error_safety.install(control, SimpleNamespace())
    monkeypatch.setattr(error_safety.subprocess, 'run', lambda *a, **kw: SimpleNamespace(
        returncode=8, stdout=b'', stderr=b'private payload'))
    executor.observe = lambda rows: control.snapshot(rows[0]['identity'], rows[0]['worker'], {})

    with pytest.raises(ValueError, match='category=unclassified'):
        runner.run(executor, owner_approved=True)

    receipt = (runner.directory/'session.json').read_text()
    state = json.loads(receipt)
    assert state['phase'] == 'STOPPED_NO_RESUME' and state['failed_phase'] == 'PRE_CALM'
    assert not executor.starts and all(cell['status'] == 'NOT_RUN' for cell in state['cells'])
    metadata = state['diagnostic']['metadata_failure']
    assert metadata['category'] == 'unclassified' and metadata['returncode'] == 8
    assert metadata['elapsed_seconds'] >= 0 and 'private payload' not in receipt


def test_post_removal_transient_produces_gap_label_then_next_cell(tmp_path):
    clock = Clock(); executor = FakeExecutor(clock); runner = CountedSession('gate-c', cells(), tmp_path/'session', clock=clock)
    executor.post_removal_policy = True
    executor.control = SimpleNamespace(get_json=lambda *a: None, command=lambda *a, **k: {},
        workers_clear=lambda: True, kubectl=lambda *a: {'data': {'phase': 'idle', 'episode': '', 'worker': ''}}, LOCK='synthetic')
    observe = executor.observe; first = [True]
    def transient_once(all_cells):
        if runner.state['phase'] == 'FOLLOWUP' and first[0]:
            first[0] = False; clock.sleep(1); raise TransientReadError('metadata_process_timeout')
        return observe(all_cells)
    executor.observe = transient_once
    state = runner.run(executor, owner_approved=True)
    assert state['phase'] == 'COMPLETE_WITH_GAP' and len(executor.starts) == 8
    assert state['cells'][0]['status'] == 'COMPLETE_WITH_GAP'
    assert len(state['cells'][0]['followup_gaps']['gaps']) == 1
    assert all(row['status'] == 'COMPLETE' for row in state['cells'][1:])


def test_post_removal_overlong_gap_stops_before_next_cell(tmp_path):
    clock = Clock(); executor = FakeExecutor(clock); runner = CountedSession('gate-c', cells(), tmp_path/'session', clock=clock)
    executor.post_removal_policy = True
    executor.control = SimpleNamespace(get_json=lambda *a: None, command=lambda *a, **k: {},
        workers_clear=lambda: True, kubectl=lambda *a: {'data': {'phase': 'idle', 'episode': '', 'worker': ''}}, LOCK='synthetic')
    observe = executor.observe
    def overlong(all_cells):
        if runner.state['phase'] == 'FOLLOWUP':
            clock.sleep(31); raise TransientReadError('metadata_process_timeout')
        return observe(all_cells)
    executor.observe = overlong
    with pytest.raises(ValueError, match='gap budget exceeded'): runner.run(executor, owner_approved=True)
    state = json.loads((runner.directory/'session.json').read_bytes())
    assert state['phase'] == 'STOPPED_NO_RESUME' and len(executor.starts) == 1
    assert state['cells'][0]['status'] == 'EXECUTED'
    assert all(row['status'] == 'NOT_RUN' for row in state['cells'][1:])


@pytest.mark.parametrize('failure,started,status', [
    ('admission', 0, 'NOT_RUN'), ('cancel', 0, 'NOT_RUN'), ('execute', 1, 'UNKNOWN'),
    ('cleanup', 1, 'UNKNOWN'), ('health', 1, 'EXECUTED'),
])
def test_failure_cancels_remaining_preserves_evidence_and_never_resumes(tmp_path, failure, started, status):
    clock = Clock(); executor = FakeExecutor(clock, failure); output = tmp_path/'session'
    runner = CountedSession('gate-c', cells(), output, clock=clock)
    with pytest.raises((ValueError, RuntimeError)): runner.run(executor, owner_approved=True)
    state = json.loads((output/'session.json').read_text())
    assert state['phase'] == 'STOPPED_NO_RESUME' and len(executor.starts) == started
    assert state['cells'][0]['status'] == status
    assert all(row['status'] == 'NOT_RUN' for row in state['cells'][1:])
    if failure == 'cleanup': assert (output/cells()[0]['slot']/'controller-receipt.json').exists()
    original = (output/'session.json').read_bytes()
    with pytest.raises(FileExistsError):
        CountedSession('gate-c', cells(), output, clock=clock).run(executor, owner_approved=True)
    assert (output/'session.json').read_bytes() == original


def test_unapproved_session_never_creates_output(tmp_path):
    output = tmp_path/'session'
    with pytest.raises(PermissionError): CountedSession('gate-c', cells(), output).run(None)
    assert not output.exists()


def test_module_loader_rejects_unpinned_names_without_import():
    with pytest.raises(ValueError): load_rehearsed('../unreviewed')


def test_cancel_arriving_during_pre_dispatch_save_cannot_start_fault(tmp_path, monkeypatch):
    clock = Clock(); executor = FakeExecutor(clock)
    runner = CountedSession('gate-c', cells(), tmp_path/'session', clock=clock)
    save = runner.save
    def cancelling_save():
        save()
        if runner.state['phase'] == 'EXECUTING': (runner.directory/'cancel.json').write_text('{}')
    monkeypatch.setattr(runner, 'save', cancelling_save)
    with pytest.raises(ValueError): runner.run(executor, owner_approved=True)
    assert not executor.starts
    assert all(row['status'] == 'NOT_RUN' for row in runner.state['cells'])


@pytest.mark.parametrize('mutation', ['duplicate_episode', 'dose', 'duration', 'worker', 'scope', 'order'])
def test_closed_plan_rejects_drift(mutation):
    plan = cells()
    if mutation == 'duplicate_episode': plan[-1]['identity']['episode'] = plan[0]['identity']['episode']
    elif mutation == 'dose': plan[0]['identity']['dose'] = 'low'
    elif mutation == 'duration': plan[0]['identity']['duration_seconds'] = 30
    elif mutation == 'worker': plan[0]['worker'] = 'k3s-worker2'
    elif mutation == 'scope': plan[0]['identity']['scope'] = 'container'
    else: plan.reverse()
    with pytest.raises(ValueError): validate_cells('gate-c', plan)


def admission_inputs(session='gate-c'):
    plan = cells(session); guard = load_rehearsed('lab_resource_guard')
    from chaosgen.lab.approved_bridge import REHEARSED
    fit = {'helper_source_sha256': REHEARSED['scripts/lab_resource_guard.py'], 'services': {}}
    inventory = []
    for cell in plan[::2]:
        identity = cell['identity']; profiles = {}
        inventory.append({**identity, 'worker': cell['worker']})
        for dose in ('full', 'low'):
            limits = guard.dose_limits(.2, 128*2**20, dose)
            profiles[dose] = {'limits': limits, 'cells': {kind: {
                'status': 'ADMITTED_FIT_RULE_ONLY', 'reasons': [], 'headroom_passed': True,
                'bounded_dose': limits['cpu_quota_us']/100000 if kind == 'cpu' else limits['payload_bytes']}
                for kind in ('cpu', 'memory')}}
        fit['services'][identity['service']] = {'capacity': {'cpu_limit_cores': .2, 'memory_limit_bytes': 128*2**20},
                                               'profiles': profiles}
    return plan, fit, inventory


@pytest.mark.parametrize('session', ['gate-c', 'gate-d'])
def test_multi_service_staging_design_is_offline_and_never_runtime_admission(session):
    plan, fit, inventory = admission_inputs(session)
    design = staging_design(session, plan, fit, inventory)
    assert not design['live_ready'] and not design['network_accessed']
    assert len({row['identity_file'] for row in design['rows']}) == 8
    assert all(row['runtime_status'] == 'UNKNOWN' for row in design['rows'])


@pytest.mark.parametrize('mutation', ['missing', 'ambiguous', 'capacity', 'dose_mapping', 'dose_amount'])
def test_staging_design_rejects_bad_inventory_or_mapping(mutation):
    plan, fit, inventory = admission_inputs()
    if mutation == 'missing': inventory.pop()
    elif mutation == 'ambiguous': inventory[-1] = copy.deepcopy(inventory[0])
    elif mutation == 'capacity': inventory[0]['cpu_limit_cores'] = .5
    elif mutation == 'dose_mapping': fit['services'][SERVICES[0]]['profiles']['full']['limits']['cpu_quota_us'] = 1
    else: fit['services'][SERVICES[0]]['profiles']['full']['cells']['cpu']['bounded_dose'] = .001
    with pytest.raises(ValueError): staging_design('gate-c', plan, fit, inventory)


def test_unavailable_cell_is_retained_without_dose_lowering_or_substitute():
    plan, fit, inventory = admission_inputs()
    cell = fit['services'][SERVICES[0]]['profiles']['full']['cells']['memory']
    cell.update(status='UNAVAILABLE', reasons=['SYNTHETIC_NOT_OBSERVABLE'])
    design = staging_design('gate-c', plan, fit, inventory)
    assert design['rows'][1]['saved_fit_status'] == 'UNAVAILABLE'
    assert design['rows'][1]['identity']['dose'] == 'full'


def test_zero_memory_payload_cannot_be_admitted_by_a_positive_saved_flag():
    plan, fit, inventory = admission_inputs()
    guard = load_rehearsed('lab_resource_guard')
    for cell in plan[4:6]: cell['identity']['memory_limit_bytes'] = 64*2**20
    inventory[2]['memory_limit_bytes'] = 64*2**20
    row = fit['services'][SERVICES[2]]; row['capacity']['memory_limit_bytes'] = 64*2**20
    for dose, profile in row['profiles'].items():
        limits = guard.dose_limits(.2, 64*2**20, dose); profile['limits'] = limits
        for kind in ('cpu', 'memory'):
            profile['cells'][kind]['bounded_dose'] = limits['cpu_quota_us']/100000 if kind == 'cpu' else limits['payload_bytes']
    design = staging_design('gate-c', plan, fit, inventory)
    assert design['rows'][5]['saved_fit_status'] == 'UNAVAILABLE'


def test_counted_memory_label_reuses_first_light_validation_without_hardcoded_kind():
    identity = cells()[-1]['identity']
    status = {'state': {'request': {**identity, 'app_pid': 2, 'app_start_ticks': 1}},
              'started_info': {'onset_utc': '2026-10-29T00:00:00+00:00', 'onset_monotonic': 100},
              'stopped': {'episode': identity['episode'], 'owned_workers_remaining': False,
                          'reason': 'duration_expired', 'removed_utc': '2026-10-29T00:02:00+00:00', 'removed_monotonic': 220}}
    label = counted_label(identity, status)
    assert label['kind'] == 'memory' and label['counted'] is True
    status['state']['request']['container_id'] = 'f'*64
    with pytest.raises(ValueError): counted_label(identity, status)


@pytest.mark.parametrize('field,value', [('counted', False), ('kind', 'memory'),
    ('removed_monotonic', float('nan')), ('removed_utc', '2026-10-29T00:02:00+07:00')])
def test_label_rejects_mismatch_or_invalid_time(field, value):
    clock = Clock(); executor = FakeExecutor(clock); identity = cells()[0]['identity']
    executor.starts = [(identity['episode'], 0)]
    label = executor.labels(cells()[0], {}); label[field] = value
    with pytest.raises(ValueError): validate_label(identity, label)
