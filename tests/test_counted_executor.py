"""Closed rehearsal, source/freeze refusals and real executor readback guards; no lab access."""
import copy
from datetime import datetime, timezone
import json
from pathlib import Path
from types import SimpleNamespace
import uuid

import pytest

from chaosgen.lab import counted_executor as c
from tests.test_counted_session import admission_inputs, cells, Clock, FakeExecutor


def two_cells():
    original = cells()
    selected = [copy.deepcopy(original[0]), copy.deepcopy(original[7])]
    for index, cell in enumerate(selected):
        cell['slot'] = f'rehearsal-attempt-{index+1:02d}'
        cell['identity'].update(duration_seconds=30, dose='low')
    return selected


class Executor:
    def __init__(self, clock, failure=None):
        self.clock, self.failure, self.starts = clock, failure, []

    def observe(self, cells):
        assert len(cells) == 2
        return {'passed': not (self.failure == 'health' and self.starts)}

    def admit(self, cell, directory):
        return {'passed': self.failure != 'admission', 'identity_sha256': c.identity_hash(cell['identity'])}

    def execute(self, identity, worker, output):
        self.starts.append(self.clock.monotonic())
        self.clock.sleep(30)
        return {'episode': identity['episode'], 'completed': True, 'cleanup_confirmed': self.failure != 'cleanup', 'global_lock_released': True}

    def labels(self, cell, receipt):
        identity = cell['identity']
        start = self.starts[-1]
        stamp = lambda tick: datetime.fromtimestamp(1793300000+tick, timezone.utc).isoformat()
        return {'schema': 'lab-actual-fault-label/2', 'clock_contract': 'lab-source-clock/2',
            **{k: identity[k] for k in ('episode', 'service', 'pod_uid', 'kind', 'dose')},
            'counted': False, 'onset_utc': stamp(start), 'removed_utc': stamp(start+30),
            'onset_monotonic': start, 'removed_monotonic': start+30}


def test_two_cell_mode_reuses_scheduler_and_keeps_counted_strict(tmp_path):
    clock = Clock(); executor = Executor(clock)
    result = c.RehearsalSession('rehearsal', two_cells(), tmp_path/'run', clock=clock).run(executor, owner_approved=True)
    assert result['phase'] == 'COMPLETE'
    assert executor.starts[1]-executor.starts[0] >= 1200
    with pytest.raises(ValueError):
        c.CountedSession('gate-c', two_cells(), tmp_path/'bad')
    assert all(row['status'] == 'COMPLETE' for row in result['cells'])


@pytest.mark.parametrize('failure', ['admission', 'health', 'cleanup'])
def test_failed_first_rehearsal_never_starts_second(tmp_path, failure):
    clock = Clock(); executor = Executor(clock, failure)
    runner = c.RehearsalSession('rehearsal', two_cells(), tmp_path/'run', clock=clock)
    with pytest.raises(ValueError):
        runner.run(executor, owner_approved=True)
    state = json.loads((tmp_path/'run/session.json').read_bytes())
    assert len(executor.starts) <= 1 and state['cells'][1]['status'] == 'NOT_RUN'
    with pytest.raises(FileExistsError):
        runner.run(executor, owner_approved=True)


@pytest.mark.parametrize('key,value', [('kind','memory'), ('dose','full'), ('duration_seconds',120), ('service','paymentservice')])
def test_rehearsal_profile_cannot_expand(key, value):
    selected = two_cells()
    selected[0]['identity'][key] = value
    with pytest.raises(ValueError):
        c.rehearsal_cells('rehearsal', selected)


def make_pack(tmp_path):
    pack = {'schema': 'lab-owner-session/1', 'session_id': str(uuid.uuid4()), 'mode': 'rehearsal',
        'clock_contract': 'lab-source-clock/2', 'cells': two_cells(), 'evidence_directory': str(tmp_path/'run'),
        'source_sha256': {name: c.cpu.pin(c.cpu.ROOT/name) for name in c.SOURCES}}
    path = tmp_path/'pack.json'; path.write_text(json.dumps(pack))
    return path, c.cpu.pin(path), pack


def cpu_demo_cells():
    cell = cells()[0]
    cell['slot'] = 'cpu-demo-attempt-01'
    return [cell]


@pytest.mark.parametrize('field,value', [
    ('service', 'paymentservice'), ('kind', 'memory'), ('namespace', 'other'),
    ('scope', 'container'), ('dose', 'low'), ('duration_seconds', 30),
    ('cpu_limit_cores', .25), ('worker', 'k3s-worker2'), ('slot', 'gate-c-attempt-01'),
    ('target_cgroup', '/sys/fs/cgroup/other'), ('episode', 'not-a-uuid'),
    ('app_pid', 2), ('second_cell', None),
])
def test_cpu_demo_refuses_scope_expansion(field, value):
    plan = cpu_demo_cells()
    if field == 'second_cell':
        plan.append(copy.deepcopy(plan[0]))
    elif field in {'worker', 'slot'}:
        plan[0][field] = value
    else:
        plan[0]['identity'][field] = value
    with pytest.raises(ValueError):
        c.cpu_demo_cells(c.CPU_DEMO_MODE, plan)


def test_shipping_cpu_demo_accepts_only_worker2_at_low_dose():
    cell = next(cell for cell in cells() if cell['identity']['service'] == 'shippingservice'
                and cell['identity']['kind'] == 'cpu')
    cell['slot'] = 'cpu-demo-attempt-01'
    assert c.cpu_demo_cells(c.CPU_DEMO_MODE, [cell]) == [cell]
    with pytest.raises(ValueError):
        c.cpu_demo_cells(c.CPU_DEMO_MODE, [{**cell, 'worker': 'k3s-worker1'}])
    with pytest.raises(ValueError):
        c.cpu_demo_cells(c.CPU_DEMO_MODE, [{**cell, 'identity': {**cell['identity'], 'dose': 'full'}}])


def test_payment_cpu_demo_requires_worker1_low_dose_and_160_mib():
    cell = next(cell for cell in cells() if cell['identity']['service'] == 'paymentservice'
                and cell['identity']['kind'] == 'cpu')
    cell['slot'] = 'cpu-demo-attempt-01'
    cell['identity'].update(dose='low', memory_limit_bytes=160 * 2**20)
    assert c.cpu_demo_cells(c.CPU_DEMO_MODE, [cell]) == [cell]
    with pytest.raises(ValueError, match='160 MiB'):
        c.cpu_demo_cells(c.CPU_DEMO_MODE, [{**cell, 'identity': {**cell['identity'], 'memory_limit_bytes': 128 * 2**20}}])
    with pytest.raises(ValueError):
        c.cpu_demo_cells(c.CPU_DEMO_MODE, [{**cell, 'worker': 'k3s-worker2'}])
    with pytest.raises(ValueError):
        c.cpu_demo_cells(c.CPU_DEMO_MODE, [{**cell, 'identity': {**cell['identity'], 'dose': 'full'}}])


def test_cpu_demo_requires_frozen_fit_and_policy(tmp_path, monkeypatch):
    path, _, pack = make_pack(tmp_path)
    _, fit, _ = admission_inputs()
    root = tmp_path
    for name in c.SOURCES:
        target = root/name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((c.cpu.ROOT/name).read_bytes())
    monkeypatch.setattr(c.cpu, 'ROOT', root)

    def pinned(name, value):
        target = root/name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(value))
        return {'path': name, 'sha256': c.cpu.pin(target)}

    pack.update(mode=c.CPU_DEMO_MODE, cells=cpu_demo_cells(), error_policy=pinned('policy.json', {
        'version': c.ERROR_POLICY_VERSION, 'counter_calculation_version': c.error_safety.VERSION,
        'status': 'ACCEPTED_PROSPECTIVE', 'implementation_sha256': pack['source_sha256']['chaosgen/lab/error_safety.py'],
        'wrapper_implementation_sha256': pack['source_sha256']['chaosgen/lab/counted_executor.py'],
        'wrapper_counter_checks': c.WRAPPER_COUNTER_CHECKS,
        'post_removal_policy': {'attempts': 3, 'api_timeout_seconds': 5, 'outer_timeout_seconds': 8,
                                'max_gap_episodes': 2, 'max_gap_seconds': 30, 'max_total_gap_seconds': 60},
    }))
    def review():
        path.write_text(json.dumps(pack))
        return c.reviewed_pack(path, c.cpu.pin(path))

    with pytest.raises(KeyError, match='freeze'):
        review()
    files = {role: pinned(role+'.json', {}) for role in ('bundle_manifest', 'bundle_artifact', 'recipe', 'exclusions', 'splits')}
    files.update(label_schema=pinned('docs/lab-counted-label-schema-v2-20261030.json', {}),
                 fit_admission=pinned('fit.json', fit))
    pack['freeze'] = {'fixed_baseline': True, 'heldout_used_for_selection': False, 'gates_preapproved': False,
                      'anchor': '2099-01-01T00:00:00+00:00', 'files': files}
    assert review()['mode'] == c.CPU_DEMO_MODE
    fit['services']['recommendationservice']['profiles']['full']['cells']['cpu']['headroom_passed'] = False
    files['fit_admission'] = pinned('fit.json', fit)
    with pytest.raises(ValueError, match='fit-only admission'):
        review()
    pack['error_policy']['sha256'] = '0'*64
    with pytest.raises(ValueError, match='prospective error-policy pin'):
        review()


def test_cpu_demo_dispatches_once_and_records_uncounted_label(tmp_path):
    class DemoExecutor(FakeExecutor):
        def observe(self, all_cells):
            assert len(all_cells) == 1 and not self.active
            return {'passed': True}

        def labels(self, cell, receipt):
            return {**super().labels(cell, receipt), 'schema': 'lab-actual-fault-label/2',
                    'clock_contract': 'lab-source-clock/2', 'counted': False}

    clock = Clock()
    executor = DemoExecutor(clock)
    output = tmp_path/'run'
    runner = c.CpuDemoSession(c.CPU_DEMO_MODE, cpu_demo_cells(), output, clock=clock)
    assert runner.run(executor, owner_approved=True)['phase'] == 'COMPLETE'
    assert len(executor.starts) == 1
    label = json.loads((output/'cpu-demo-attempt-01/actual-label.json').read_text())
    assert label['counted'] is False
    with pytest.raises(ValueError):
        c.validate_label(runner.cells[0]['identity'], label)
    with pytest.raises(FileExistsError):
        runner.run(executor, owner_approved=True)


def cpu_chain_cells():
    by_service = {cell['identity']['service']: cell for cell in cells() if cell['identity']['kind'] == 'cpu'}
    chain = []
    for index, (service, worker) in enumerate(c.CPU_CHAIN_TARGETS, 1):
        cell = by_service[service]
        cell.update(worker=worker, slot=f'cpu-chain-attempt-{index:02d}')
        cell['identity']['dose'] = 'low'
        chain.append(cell)
    return chain


@pytest.mark.parametrize('fail', [None, 'execute'])
@pytest.mark.parametrize('count', [3, 5, 6])
def test_chain_finalizes_each_cell_and_stops_on_failure(tmp_path, fail, count):
    class ChainExecutor(FakeExecutor):
        def observe(self, all_cells):
            assert len(all_cells) == count and not self.active
            return {'passed': True}

        def admit(self, cell, directory):
            for prior in runner.cells[:len(self.starts)]:
                previous = runner.directory/prior['slot']
                assert (previous/'actual-label.json').exists()
                followup = json.loads((previous/'FOLLOWUP-progress.json').read_text())
                assert followup['elapsed_seconds'] >= 900
            return super().admit(cell, directory)

        def labels(self, cell, receipt):
            return {**super().labels(cell, receipt), 'schema': 'lab-actual-fault-label/2',
                    'clock_contract': 'lab-source-clock/2', 'counted': False}

    clock = Clock()
    executor = ChainExecutor(clock, fail=fail)
    if count == 5:
        chain = memory_chain_fixture()
        runner = c.MemoryChainSession(c.MEMORY_CHAIN_MODE, chain, tmp_path/'run', clock=clock)
    else:
        chain = cpu_chain_cells() if count == 3 else remaining_cpu_chain_cells()
        runner = c.CpuChainSession(c.CPU_CHAIN_MODE, chain, tmp_path/'run', clock=clock)
    if fail:
        with pytest.raises(RuntimeError, match='uncertain execute'):
            runner.run(executor, owner_approved=True)
        assert len(executor.starts) == 1
        assert [cell['status'] for cell in runner.state['cells']] == ['UNKNOWN']+['NOT_RUN']*(count-1)
    else:
        state = runner.run(executor, owner_approved=True)
        assert state['phase'] == 'COMPLETE' and len(executor.starts) == count
        for cell in runner.cells:
            label = json.loads((runner.directory/cell['slot']/'actual-label.json').read_text())
            assert label['counted'] is False


def test_cpu_chain_refuses_changed_order_or_duplicate_episode():
    chain = cpu_chain_cells()
    with pytest.raises(ValueError):
        c.cpu_chain_cells(c.CPU_CHAIN_MODE, list(reversed(chain)))
    chain[1]['identity']['episode'] = chain[0]['identity']['episode']
    with pytest.raises(ValueError, match='identities must be distinct'):
        c.cpu_chain_cells(c.CPU_CHAIN_MODE, chain)


def remaining_cpu_chain_cells():
    chain = []
    profiles = ((.125, 256), (.3, 300), (.2, 128), (.5, 192), (.4, 128), (.5, 704))
    for index, ((service, worker), (cpu, memory)) in enumerate(zip(c.CPU_CHAIN_REMAINING_TARGETS, profiles), 1):
        cell = cpu_demo_cells()[0]
        identity = cell['identity']
        pod = str(uuid.uuid4())
        identity.update(service=service, episode=str(uuid.uuid4()), pod_uid=pod,
                        container_id=f'{index:064x}', dose='low', duration_seconds=120,
                        cpu_limit_cores=cpu, memory_limit_bytes=memory*2**20,
                        target_cgroup='/sys/fs/cgroup/kubepods.slice/kubepods-burstable.slice/kubepods-burstable-pod'
                        +pod.replace('-', '_')+'.slice')
        chain.append({'identity':identity, 'worker':worker, 'slot':f'cpu-chain-attempt-{index:02d}'})
    return chain


def test_cpu_chain_accepts_only_complete_remaining_roster():
    chain = remaining_cpu_chain_cells()
    assert c.cpu_chain_cells(c.CPU_CHAIN_MODE, chain)==chain
    with pytest.raises(ValueError, match='roster'):
        c.cpu_chain_cells(c.CPU_CHAIN_MODE, chain[:-1])
    chain[-1]['identity']['memory_limit_bytes']=512*2**20
    with pytest.raises(ValueError, match='fixed low CPU'):
        c.cpu_chain_cells(c.CPU_CHAIN_MODE, chain)


def memory_chain_fixture():
    chain = []
    for index, (service, (worker, cpu, memory)) in enumerate(c.MEMORY_CHAIN_TARGETS.items(), 1):
        identity = dict(cpu_demo_cells()[0]['identity'])
        pod = str(uuid.uuid4())
        identity.update(service=service, kind='memory', episode=str(uuid.uuid4()), pod_uid=pod,
                        container_id=f'{index:064x}', dose='low', cpu_limit_cores=cpu,
                        memory_limit_bytes=memory*2**20,
                        target_cgroup='/sys/fs/cgroup/kubepods.slice/kubepods-burstable.slice/kubepods-burstable-pod'
                        +pod.replace('-', '_')+'.slice')
        chain.append({'worker':worker,'slot':f'{c.MEMORY_CHAIN_MODE}-attempt-{index:02d}','identity':identity})
    return chain


def test_memory_chain_rejects_reordered_roster_and_alternate_dose():
    chain = memory_chain_fixture()
    assert c.memory_chain_cells(c.MEMORY_CHAIN_MODE, chain)==chain
    with pytest.raises(ValueError, match='roster'):
        c.memory_chain_cells(c.MEMORY_CHAIN_MODE, list(reversed(chain)))
    chain[-1]['identity']['dose']='full'
    with pytest.raises(ValueError, match='dose'):
        c.memory_chain_cells(c.MEMORY_CHAIN_MODE, chain)


def test_locust_traffic_must_be_fresh_monotonic_and_advancing():
    initial = {'timestamp':100, 'requests':40, 'failures':1, 'users':10}
    assert c.validate_locust_traffic(initial, 102, None)==100
    assert c.validate_locust_traffic(dict(initial,timestamp=115), 116, (initial,100))==100
    advancing = dict(initial,timestamp=119,requests=42)
    assert c.validate_locust_traffic(advancing, 121, (initial,100))==119
    with pytest.raises(ValueError, match='stalled'):
        c.validate_locust_traffic(dict(initial,timestamp=121), 122, (initial,100))
    with pytest.raises(ValueError, match='reset'):
        c.validate_locust_traffic(dict(initial,timestamp=101,requests=39), 102, (initial,100))
    with pytest.raises(ValueError, match='stale'):
        c.validate_locust_traffic(initial, 121, None)


def test_review_checks_pins_and_gate_c_needs_real_freeze(tmp_path):
    path, digest, pack = make_pack(tmp_path)
    assert c.reviewed_pack(path, digest)['mode'] == 'rehearsal'
    pack['mode'], pack['cells'] = 'gate-c', cells()
    path.write_text(json.dumps(pack))
    with pytest.raises(KeyError):
        c.reviewed_pack(path, c.cpu.pin(path))
    pack['source_sha256'][c.SOURCES[0]] = '0'*64
    path.write_text(json.dumps(pack))
    with pytest.raises(ValueError):
        c.reviewed_pack(path, c.cpu.pin(path))


def test_counted_v2_label_preserves_legacy_and_requires_clock_contract():
    from tests.test_counted_session import FakeExecutor
    clock = Clock(); executor = FakeExecutor(clock)
    executor.starts = [('synthetic', 0)]
    label = executor.labels(cells()[0], {})
    assert c.validate_label(cells()[0]['identity'], label)
    label.update(schema='lab-actual-fault-label/2', clock_contract='lab-source-clock/2')
    assert c.validate_label(cells()[0]['identity'], label)
    label['clock_contract'] = 'wrong'
    with pytest.raises(ValueError):
        c.validate_label(cells()[0]['identity'], label)


def test_session_worker_scripts_are_complete():
    compile(c.SESSION_STAGE, '<session-stage>', 'exec')
    compile(c.SESSION_MEMORY_READ, '<session-memory-read>', 'exec')
    assert 'O_EXCL' in c.SESSION_STAGE
    assert "'started.json'" in c.SESSION_MEMORY_READ
    assert 'except FileNotFoundError' in c.SESSION_MEMORY_READ


def test_real_executor_refuses_dispatch_without_named_approval(tmp_path):
    executor = object.__new__(c.CountedExecutor)
    executor.owner_approval = None
    with pytest.raises(PermissionError):
        executor.execute(two_cells()[0]['identity'], 'k3s-worker1', tmp_path/'control')


def test_runtime_memory_checks_actual_caps_and_captures_witness(tmp_path):
    executor = object.__new__(c.CountedExecutor)
    cell = two_cells()[1]
    limits = {'cpu_quota_us': 1000, 'memory_budget_bytes': 6710886, 'payload_bytes': 2516582, 'target_inode': 10}
    binding = {'request': {**cell['identity'], 'app_pid': 2, 'app_start_ticks': 1}, 'limits': limits}
    value = {'request': binding['request'], 'limits': limits, 'worker_page_size_bytes': 4096,
        'page_size_source': 'worker os.sysconf(SC_PAGE_SIZE)', 'current': 10*2**20,
        'events': {'oom': 0, 'oom_kill': 0}, 'child_caps': {'cpu.max': '1000 100000', 'memory.max': '6709248', 'memory.swap.max': '0'}}
    executor.control = SimpleNamespace(HOSTS={'k3s-worker2': 'SYNTHETIC'}, command=lambda *a, **k: value)
    executor.observed_caps = set()
    executor.guard = c.load_rehearsed('lab_resource_guard')
    assert executor.memory_snapshot(cell, tmp_path, binding)['worker_page_size_bytes'] == 4096
    assert cell['identity']['episode'] in executor.observed_caps
    value['child_caps']['memory.max'] = '6713344'
    with pytest.raises(ValueError):
        executor.memory_snapshot(cell, tmp_path, binding)


@pytest.mark.parametrize('monitor_failure', [False, True])
def test_controller_keeps_execution_ownership_and_monitor_stops_exact_episode(tmp_path, monkeypatch, monitor_failure):
    import threading
    executor = object.__new__(c.CountedExecutor)
    cell = two_cells()[0]; identity = cell['identity']
    directory = tmp_path/'run'; directory.mkdir()
    (directory/cell['slot']).mkdir()
    binding = {'request': {**identity, 'app_pid': 2, 'app_start_ticks': 1},
        'limits': {'cpu_quota_us': 1000, 'memory_budget_bytes': 6710886, 'payload_bytes': 2516582, 'target_inode': 10},
        'worker_page_size_bytes': 4096, 'baseline_memory_events': {'oom': 0, 'oom_kill': 0}}
    executor.path, executor.digest = tmp_path/'review.json', 'SYNTHETIC_DIGEST'
    executor.review = {'cells': [cell], 'evidence_directory': str(directory)}
    executor.owner_approval = {'owner': 'SYNTHETIC_OWNER', 'pack_sha256': executor.digest, 'until': '2099-01-01T00:00:00+00:00'}
    executor.bindings, executor.statuses, executor.observed_caps = {identity['episode']: binding}, {}, set()
    def qualify(cell, directory):
        c.cpu.write(directory/'clock-result.json', {'phase':'PRE_STAGE'})
        return copy.deepcopy(binding)
    executor.qualify_cell = qualify
    executor.clock = lambda directory: c.cpu.write(directory/'clock-result.json', {'phase':'PRE_ARM'})
    monkeypatch.setattr(c, 'reviewed_pack', lambda *args: executor.review)
    calls = []
    executor.check_frontend_counters = lambda directory, phase: calls.append(phase)
    def execute(*args):
        calls.append('execute')
        threading.Event().wait(.1)
        return {'episode': identity['episode'], 'completed': True, 'cleanup_confirmed': True, 'global_lock_released': True}
    def remote(worker, action, *args):
        assert worker == cell['worker'] and args == ('--episode', identity['episode'])
        calls.append(action)
        return {'started': True}
    executor.control = SimpleNamespace(HOSTS={cell['worker']: 'SYNTHETIC_HOST'},
        command=lambda *args, **kwargs: {'request': binding['request'], 'limits': binding['limits']}, execute=execute, remote=remote)
    def monitor(*args):
        if monitor_failure:
            raise ValueError('SYNTHETIC cap drift')
        executor.observed_caps.add(identity['episode'])
        return {k: binding[k] for k in ('worker_page_size_bytes', 'baseline_memory_events')}
    executor.memory_snapshot = monitor
    output = directory/cell['slot']/'control'
    if monitor_failure:
        with pytest.raises(ValueError):
            executor.execute(identity, cell['worker'], output)
        assert calls.count('stop') == 1
    else:
        assert executor.execute(identity, cell['worker'], output)['completed'] is True
        assert 'stop' not in calls
    assert calls.count('execute') == 1
    assert calls.index('pre_arm') < calls.index('execute')
    before=directory/cell['slot']/'before-arm'
    assert json.loads((before/'clock-result.json').read_bytes())['phase']=='PRE_STAGE'
    assert json.loads((before/'prearm-clock/clock-result.json').read_bytes())['phase']=='PRE_ARM'


def test_export_saves_exact_queries_once_and_stops_on_first_error(tmp_path):
    from chaosgen.lab.telemetry_export import export_session, QUERIES
    calls=[]
    def get_json(path, params):
        calls.append(params['query'])
        role=next(k for k,v in QUERIES.items() if v==params['query'])
        metrics=['container_network_receive_bytes_total','container_network_transmit_bytes_total'] if role.startswith('network') else [
            'container_cpu_system_seconds_total','container_cpu_usage_seconds_total','container_cpu_user_seconds_total',
            'container_memory_usage_bytes','container_memory_working_set_bytes']
        rows=[{'metric':{'namespace':'default','pod':service+'-SYNTHETIC','source_metric':metric},'values':[[0,'1'],[60,'2']]}
              for service in ['recommendationservice','paymentservice','productcatalogservice','shippingservice'] for metric in metrics]
        return {'status':'success','data':{'resultType':'matrix','result':rows}}
    result=export_session(SimpleNamespace(get_json=get_json),tmp_path/'good',0,60)
    assert result['status']=='EXPORTED' and calls==list(QUERIES.values())
    calls.clear()
    def failing(path,params):
        calls.append(params['query'])
        raise TimeoutError('SYNTHETIC export failure')
    with pytest.raises(TimeoutError):
        export_session(SimpleNamespace(get_json=failing),tmp_path/'failed',0,60)
    assert len(calls)==1
    assert json.loads((tmp_path/'failed/failure.json').read_bytes())['retries']==0


def test_real_observer_records_idle_lock_and_refuses_foreign_holder(tmp_path,monkeypatch):
    executor=object.__new__(c.CountedExecutor)
    executor.path,executor.digest=tmp_path/'pack.json','SYNTHETIC'
    executor.review={'evidence_directory':str(tmp_path)}
    executor.owner_approval={'owner':'SYNTHETIC','pack_sha256':'SYNTHETIC','until':'2099-01-01T00:00:00+00:00'}
    executor.baselines,executor.bindings={},{}
    lock={'data':{'phase':'idle','episode':'','worker':''}}
    executor.control=SimpleNamespace(LOCK='SYNTHETIC_LOCK',scrape_intervals=lambda:{},
        snapshot=lambda *args:{'target':{'uid':'SYNTHETIC_UID'}},healthy=lambda *args:None,
        workers_clear=lambda:True,kubectl=lambda *args:lock)
    monkeypatch.setattr(c,'reviewed_pack',lambda *args:executor.review)
    result=executor.observe(two_cells())
    assert result['lock']['phase']=='idle'
    assert len(result['observations'])==2
    assert result['observations'][0]['service']=='recommendationservice'
    lock['data']['phase']='executing'
    with pytest.raises(ValueError):executor.observe(two_cells())
    lock['data']['phase']='idle'
    def unhealthy(*args):raise ValueError('SYNTHETIC SLI failure')
    executor.control.healthy=unhealthy
    with pytest.raises(ValueError):executor.observe(two_cells())
    assert json.loads((tmp_path/'failed-health.json').read_bytes())['observation']['target']['uid']=='SYNTHETIC_UID'


@pytest.mark.parametrize('case', ['healthy_zero', 'missing_expected', 'missing_5xx', 'empty',
    'empty_5xx_samples', 'reset', 'stale', 'timeout', 'unclassified'])
def test_wrapper_counter_admission_is_one_read_and_never_infers_missing_zero(tmp_path, monkeypatch, case):
    from tests.test_counter_error_safety import raw_body
    e = c.error_safety
    body = raw_body()
    for row in copy.deepcopy(body['data']['result']):
        row['metric']['http_response_status_code'] = '500'
        if row['metric']['sample_kind'] == 'count':
            row['values'] = [[tick, '0'] for tick, _ in row['values']]
        body['data']['result'].append(row)
    expected = {r['series_sha256']: r['status'] for r in e.decode(body)}
    if case == 'missing_expected': expected['a'*64] = '200'
    if case == 'missing_5xx': body['data']['result'] = body['data']['result'][:2]
    if case == 'empty': body['data']['result'] = []
    if case == 'empty_5xx_samples': body['data']['result'][-2]['values'] = []
    if case == 'reset': body['data']['result'][0]['values'][-1][1] = '0'
    if case == 'stale':
        for row in body['data']['result']:
            row['values'] = row['values'][:30]
    calls = []
    def query(*args):
        calls.append(args)
        if case == 'timeout': raise TimeoutError('SYNTHETIC timeout')
        if case == 'unclassified': raise ValueError('SYNTHETIC auth failure')
        return body
    executor = object.__new__(c.CountedExecutor)
    executor.review = {'error_policy': {}}
    executor.control = SimpleNamespace(_frontend_series_inventory=expected, get_json=query)
    monkeypatch.setattr(c.time, 'time', lambda: 630)
    if case == 'healthy_zero':
        executor.check_frontend_counters(tmp_path, 'admission')
    else:
        with pytest.raises((ValueError, TimeoutError)):
            executor.check_frontend_counters(tmp_path, 'admission')
    assert len(calls) == 1
    record = json.loads((tmp_path/'admission-frontend-counters.json').read_bytes())
    assert record['passed'] is (case == 'healthy_zero') and record['attempts'] == 1


def test_admission_counter_refusal_prevents_binding_acceptance(tmp_path, monkeypatch):
    executor = object.__new__(c.CountedExecutor)
    executor.review = {}; executor.path = tmp_path/'pack.json'; executor.digest = 'SYNTHETIC'
    executor.bindings = {}; executor.baselines = {}
    executor.require_approval = lambda: None
    monkeypatch.setattr(c, 'reviewed_pack', lambda *args: {})
    executor.qualify_cell = lambda *args: {'baseline_target': {}}
    def refuse(*args): raise ValueError('SYNTHETIC missing counter')
    executor.check_frontend_counters = refuse
    with pytest.raises(ValueError): executor.admit(two_cells()[0], tmp_path)
    assert executor.bindings == {} and not (tmp_path/'binding.json').exists()


def test_prearm_counter_refusal_never_dispatches_controller(tmp_path, monkeypatch):
    executor = object.__new__(c.CountedExecutor)
    cell = two_cells()[0]; identity = cell['identity']; directory = tmp_path/'cell'; directory.mkdir()
    binding = {'request': {}, 'limits': {}}
    executor.review = {'cells': [cell]}; executor.path = tmp_path/'pack.json'; executor.digest = 'SYNTHETIC'
    executor.owner_approval = {'until': '2099-01-01T00:00:00+00:00'}
    executor.require_approval = lambda: None; executor.cancelled = lambda: False
    executor.qualify_cell = lambda *args: binding; executor.bindings = {identity['episode']: binding}
    executor.clock = lambda *args: None; calls = []
    executor.control = SimpleNamespace(HOSTS={cell['worker']: 'SYNTHETIC'},
        command=lambda *args, **kwargs: calls.append('stage') or binding,
        execute=lambda *args: calls.append('DISPATCHED'))
    monkeypatch.setattr(c, 'reviewed_pack', lambda *args: executor.review)
    def refuse(*args): raise ValueError('SYNTHETIC missing 5xx support')
    executor.check_frontend_counters = refuse
    with pytest.raises(ValueError): executor.execute(identity, cell['worker'], directory/'control')
    assert calls == ['stage']
