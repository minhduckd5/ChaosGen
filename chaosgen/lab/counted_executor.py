"""Explicitly approved serial study executor; imports and review validation are offline."""
import copy
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import shlex
import time
import uuid

from chaosgen.lab import cpu_pilot as cpu
from chaosgen.lab.memory_pilot import MEMORY_READ, kernel_memory_cap, validate_child_caps
from chaosgen.lab.counted_admission import identity_hash, load_rehearsed, staging_design, validate_cells, validate_label
from chaosgen.lab.counted_session import CountedSession
from chaosgen.lab import error_safety

ERROR_POLICY_VERSION = 'lab-counter-error-safety/7'
WRAPPER_COUNTER_CHECKS = {'phases': ['admission', 'pre_arm'], 'attempts': 1,
    'require_expected_series': True, 'require_observed_5xx_series': True}

SOURCES = cpu.SOURCES + ('chaosgen/lab/memory_pilot.py', 'chaosgen/lab/counted_admission.py',
    'chaosgen/lab/counted_session.py', 'chaosgen/lab/counted_executor.py', 'chaosgen/lab/telemetry_export.py',
    'chaosgen/lab/error_safety.py', 'scripts/lab_session_owner.py', 'scripts/launch_frozen_lab_session.py',
    'chaosgen/lab/recovery_observer.py', 'chaosgen/lab/stop_alert.py')


def rehearsal_cells(session, cells):
    if session != 'rehearsal' or len(cells) != 2:
        raise ValueError('Separate closed two-cell rehearsal required')
    guard = load_rehearsed('lab_resource_guard')
    expected = [('recommendationservice', 'k3s-worker1', 'cpu'), ('shippingservice', 'k3s-worker2', 'memory')]
    episodes = set()
    for index, (cell, (service, worker, kind)) in enumerate(zip(cells, expected)):
        identity = cell['identity']
        guard.validate_request({**identity, 'app_pid': 2, 'app_start_ticks': 1})
        if (set(cell) != {'slot', 'worker', 'identity'} or cell['slot'] != f'rehearsal-attempt-{index+1:02d}'
                or cell['worker'] != worker or identity['service'] != service or identity['kind'] != kind
                or identity['dose'] != 'low' or identity['duration_seconds'] != 30
                or identity.get('namespace') != 'default' or identity['scope'] != 'pod'
                or identity['episode'] in episodes):
            raise ValueError('Rehearsal target/dose/order differs')
        episodes.add(identity['episode'])
    return cells


def rehearsal_label(identity, label):
    if (label['counted'] is not False or label['schema'] != 'lab-actual-fault-label/2'
            or label.get('clock_contract') != 'lab-source-clock/2'
            or any(label[k] != identity[k] for k in ('episode', 'service', 'pod_uid', 'kind', 'dose'))):
        raise ValueError('Uncounted rehearsal label differs')
    elapsed = label['removed_monotonic']-label['onset_monotonic']
    stamps = [datetime.fromisoformat(label[k]) for k in ('onset_utc', 'removed_utc')]
    if (any(x.utcoffset() != timezone.utc.utcoffset(x) for x in stamps)
            or not 29 <= elapsed <= 35 or abs((stamps[1]-stamps[0]).total_seconds()-elapsed) > 1):
        raise ValueError('Rehearsal duration/UTC inconsistent')
    return label


class RehearsalSession(CountedSession):
    validate_input = staticmethod(rehearsal_cells)
    validate_actual_label = staticmethod(rehearsal_label)


def qualification_cells(session, cells):
    if session != 'memory-qualification' or len(cells) != 1:
        raise ValueError('Separate single-cell memory qualification required')
    cell = cells[0]; identity = cell['identity']
    load_rehearsed('lab_resource_guard').validate_request({**identity, 'app_pid': 2, 'app_start_ticks': 1})
    if (set(cell) != {'slot', 'worker', 'identity'} or cell['slot'] != 'memory-qualification-attempt-01'
            or cell['worker'] != 'k3s-worker1' or identity['service'] != 'recommendationservice'
            or identity['kind'] != 'memory' or identity['dose'] != 'full' or identity['duration_seconds'] != 120
            or identity.get('namespace') != 'default' or identity['scope'] != 'pod'
            or identity['target_cgroup'] != '/sys/fs/cgroup/kubepods.slice/kubepods-burstable.slice/kubepods-burstable-pod'+identity['pod_uid'].replace('-', '_')+'.slice'):
        raise ValueError('Memory qualification identity/dose/order differs')
    return cells


def qualification_label(identity, label):
    if label['counted'] is not False or label['schema'] != 'lab-actual-fault-label/2':
        raise ValueError('Qualification must remain uncounted with worker-clock labels')
    validate_label(identity, {**label, 'counted': True})
    return label


class MemoryQualificationSession(CountedSession):
    validate_input = staticmethod(qualification_cells)
    validate_actual_label = staticmethod(qualification_label)


def reviewed_pack(path, digest):
    path = Path(path)
    if cpu.pin(path) != digest:
        raise ValueError('Session review changed')
    pack = json.loads(path.read_bytes())
    if (pack['schema'] != 'lab-owner-session/1' or pack['mode'] not in {'rehearsal', 'memory-qualification', 'gate-c', 'gate-d', 'gate-c-amended7'}
            or str(uuid.UUID(pack['session_id'])) != pack['session_id']
            or pack['clock_contract'] != 'lab-source-clock/2' or set(pack['source_sha256']) != set(SOURCES)):
        raise ValueError('Closed session contract/pins required')
    validator = {'rehearsal': rehearsal_cells, 'memory-qualification': qualification_cells}.get(pack['mode'], validate_cells)
    validator(pack['mode'], pack['cells'])
    for name, expected in pack['source_sha256'].items():
        if cpu.pin(cpu.ROOT/name) != expected or name in cpu.REHEARSED and expected != cpu.REHEARSED[name]:
            raise ValueError('Session source drift')
    directory = Path(pack['evidence_directory'])
    if directory.is_symlink() or directory.resolve().parent != path.resolve().parent:
        raise ValueError('Local exclusive session evidence directory required')
    if pack['mode'] != 'rehearsal':
        ref = pack['error_policy']; source = (cpu.ROOT/ref['path']).resolve()
        if not source.is_relative_to(cpu.ROOT) or cpu.pin(source) != ref['sha256']:
            raise ValueError('Explicit prospective error-policy pin required')
        policy = json.loads(source.read_bytes())
        if (policy['version'] != ERROR_POLICY_VERSION or policy['counter_calculation_version'] != error_safety.VERSION
                or policy['status'] != 'ACCEPTED_PROSPECTIVE'
                or policy['implementation_sha256'] != cpu.pin(cpu.ROOT/'chaosgen/lab/error_safety.py')
                or policy['wrapper_implementation_sha256'] != cpu.pin(cpu.ROOT/'chaosgen/lab/counted_executor.py')
                or policy.get('wrapper_counter_checks') != WRAPPER_COUNTER_CHECKS):
            raise ValueError('Prospective safety implementation/policy differs')
        if policy.get('post_removal_policy') != {'attempts': 3, 'api_timeout_seconds': 5,
                'outer_timeout_seconds': 8, 'max_gap_episodes': 2,
                'max_gap_seconds': 30, 'max_total_gap_seconds': 60}:
            raise ValueError('Explicit post-removal observation policy required')
    if pack['mode'] == 'gate-c-amended7':
        ref = pack['amendment']; path = (cpu.ROOT/ref['path']).resolve()
        if not path.is_relative_to(cpu.ROOT) or cpu.pin(path) != ref['sha256']:
            raise ValueError('Prospective seven-cell amendment must be pinned')
        amendment = json.loads(path.read_bytes())
        if (amendment['schema'] != 'lab-gate-c-amendment/1' or amendment['mode'] != pack['mode']
                or amendment['original_cells'] != 8 or amendment['executable_cells'] != 7
                or amendment['omitted_slot'] != 'gate-c-attempt-06'
                or amendment['omission_status'] != 'UNAVAILABLE_BEFORE_COUNTED_DATA'
                or amendment['doses_changed'] is not False):
            raise ValueError('Closed seven-cell amendment differs')
    if pack['mode'] in {'gate-c', 'gate-d', 'gate-c-amended7'}:
        freeze = pack['freeze']
        if (freeze['fixed_baseline'] is not True or freeze['heldout_used_for_selection'] is not False
                or freeze['gates_preapproved'] is not False):
            raise ValueError('Frozen fixed-model design required before counted faults')
        if datetime.fromisoformat(freeze['anchor']).tzinfo is None:
            raise ValueError('Timezone-aware actual counted anchor required')
        if set(freeze['files']) != {'bundle_manifest', 'bundle_artifact', 'recipe', 'exclusions', 'splits', 'label_schema', 'fit_admission'}:
            raise ValueError('Complete freeze evidence required')
        for record in freeze['files'].values():
            source = (cpu.ROOT/record['path']).resolve()
            if not source.is_relative_to(cpu.ROOT) or cpu.pin(source) != record['sha256']:
                raise ValueError('Frozen artifact changed or absent')
        if freeze['files']['label_schema']['path'] != 'docs/lab-counted-label-schema-v2-20261030.json':
            raise ValueError('Prospective counted clock/label schema must be frozen explicitly')
        inventory = []
        for service in {c['identity']['service'] for c in pack['cells']}:
            cell = next(c for c in pack['cells'] if c['identity']['service'] == service)
            inventory.append({**cell['identity'], 'worker': cell['worker']})
        fit = json.loads((cpu.ROOT/freeze['files']['fit_admission']['path']).read_bytes())
        design = staging_design(pack['mode'], pack['cells'], fit, inventory)
        if any(row['saved_fit_status'] != 'ADMITTED_FIT_RULE_ONLY' for row in design['rows']):
            raise ValueError('Every counted dose needs frozen fit-only admission')
    return pack


SESSION_MEMORY_READ = MEMORY_READ


SESSION_STAGE = cpu.STAGE.replace(
    "i['service']!='recommendationservice' or i['namespace']!='default' or i['kind']!='cpu'\n    or i['dose']!='low' or i['duration_seconds']!=30 or i['cpu_limit_cores']!=.2",
    "i['service'] not in {'recommendationservice','paymentservice','productcatalogservice','shippingservice'} or i['namespace']!='default' or i['kind'] not in {'cpu','memory'}\n    or i['dose'] not in {'low','full'} or i['duration_seconds'] not in {30,120}").replace(
    " or limits['cpu_quota_us']!=1000", '')
assert SESSION_STAGE != cpu.STAGE and "i['kind']!='cpu'" not in SESSION_STAGE


class CountedExecutor(cpu.CpuPilotExecutor):
    """Controller alone claims/releases the lock; this adapter never unlocks."""
    def __init__(self, path, digest):
        super().__init__()
        self.path, self.digest = Path(path), digest
        self.review = reviewed_pack(path, digest)
        self.bindings, self.statuses, self.baselines = {}, {}, {}
        self.observed_caps = set()
        self.guard = load_rehearsed('lab_resource_guard')
        self.owner_approval = None
        self.post_removal_policy = bool(self.review.get('error_policy'))
        if 'error_policy' in self.review:
            error_safety.install(self.control, self.first)

    def require_approval(self):
        value = self.owner_approval
        if (not value or not value['owner'].strip() or value['pack_sha256'] != self.digest
                or datetime.fromisoformat(value['until']) <= datetime.now(timezone.utc)):
            raise PermissionError('Current named owner approval required')
        path = Path(self.review['evidence_directory'])/'approval.json'
        if not path.exists():
            cpu.write(path, value)
        elif json.loads(path.read_bytes()) != value:
            raise ValueError('Owner approval changed')

    def discover(self, pack):
        return copy.deepcopy(pack['cell']['identity'])

    def cell_pack(self, cell):
        if cell not in self.review['cells']:
            raise ValueError('Cell outside reviewed session')
        return {'run_id': cell['identity']['episode'], 'service': cell['identity']['service'],
                'worker': cell['worker'], 'cell': cell}

    def cancelled(self):
        directory = Path(self.review['evidence_directory'])
        return (directory/'cancel.json').exists() or (directory.parent/'launch-cancel.json').exists()

    def memory_snapshot(self, cell, directory, binding):
        value = self.control.command(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
            '-o', 'ConnectTimeout=2', 'vagrant@'+self.control.HOSTS[cell['worker']],
            'sudo -n python3 -I -S -B -c '+shlex.quote(SESSION_MEMORY_READ)],
            payload={'identity': cell['identity'], 'helper_sha256': cpu.REHEARSED['scripts/lab_resource_guard.py']}, timeout=4)
        cpu.write(directory/'memory.json', value)
        identity, limits = cell['identity'], binding['limits']
        page = value['worker_page_size_bytes']
        kernel_memory_cap(limits['memory_budget_bytes'], page)
        if (value['request'] != binding['request'] or value['limits'] != limits
                or identity['memory_limit_bytes'] % page or value['page_size_source'] != 'worker os.sysconf(SC_PAGE_SIZE)'
                or type(value['current']) is not int or value['current'] < 0
                or value['current']+limits['memory_budget_bytes'] > .8*identity['memory_limit_bytes']
                or identity['kind'] == 'memory' and limits['payload_bytes'] <= 0):
            raise ValueError('Current session memory/capacity/headroom differs')
        if value.get('child_caps') is not None:
            validate_child_caps(limits, value['child_caps'], page)
            self.observed_caps.add(identity['episode'])
        return {'worker_page_size_bytes': page, 'baseline_memory_events': value['events']}

    def qualify_cell(self, cell, directory):
        binding = super().qualify(self.cell_pack(cell), directory)
        expected = self.guard.dose_limits(cell['identity']['cpu_limit_cores'], cell['identity']['memory_limit_bytes'], cell['identity']['dose'])
        if (binding['identity'] != cell['identity'] or {k: v for k, v in binding['limits'].items() if k != 'target_inode'} != expected):
            raise ValueError('Frozen identity/dose differs')
        if binding['baseline_target'] != self.baselines.setdefault(cell['identity']['service'], binding['baseline_target']):
            raise ValueError('Target restart/readiness baseline changed')
        return {**binding, **self.memory_snapshot(cell, directory, binding)}

    def admit(self, cell, directory):
        self.require_approval()
        reviewed_pack(self.path, self.digest)
        binding = self.qualify_cell(cell, directory)
        self.check_frontend_counters(directory, 'admission')
        self.bindings[cell['identity']['episode']] = binding
        self.baselines[cell['identity']['service']] = binding['baseline_target']
        cpu.write(directory/'binding.json', binding)
        return {'passed': True, 'identity_sha256': identity_hash(cell['identity']), 'binding_sha256': cpu.pin(directory/'binding.json')}

    def check_frontend_counters(self, directory, phase):
        """One read before dispatch; never changes the armed observation path."""
        if 'error_policy' not in self.review:
            return
        if phase not in WRAPPER_COUNTER_CHECKS['phases']:
            raise ValueError('Unsupported frontend admission phase')
        began = time.monotonic()
        evidence = {'phase': phase, 'attempts': 1, 'passed': False}
        try:
            expected = self.control._frontend_series_inventory
            if not expected or not any(status.startswith('5') for status in expected.values()):
                raise ValueError('Expected frontend counter inventory unavailable')
            tick = time.time()
            series, _ = error_safety.fetch(self.control, tick-390, tick)
            current = {s['series_sha256']: s['status'] for s in series}
            evidence.update(missing_series_sha256=sorted(set(expected)-set(current)),
                observed_series=len(current), five_xx_series_observed=any(s.startswith('5') for s in current.values()))
            if evidence['missing_series_sha256'] or not evidence['five_xx_series_observed']:
                raise ValueError('Required frontend counter series missing')
            counters = error_safety.counts(series, tick)
            error_safety.require_safe(counters)
            evidence.update(passed=True, error_counts=counters)
            self.control._frontend_series_inventory.update(current)
        except Exception as exc:
            evidence['exception_type'] = type(exc).__name__
            raise
        finally:
            evidence['elapsed_seconds'] = time.monotonic()-began
            cpu.write(Path(directory)/(phase+'-frontend-counters.json'), evidence)

    def execute(self, identity, worker, output):
        self.require_approval()
        if (datetime.fromisoformat(self.owner_approval['until'])-datetime.now(timezone.utc)).total_seconds() < identity['duration_seconds']+60:
            raise ValueError('Owner window cannot cover fault and removal confirmation')
        reviewed_pack(self.path, self.digest)
        cell = next(c for c in self.review['cells'] if c['identity'] == identity and c['worker'] == worker)
        before = Path(output).parent/'before-arm'
        before.mkdir(exist_ok=False)
        binding = self.qualify_cell(cell, before)
        if binding != self.bindings[identity['episode']]:
            raise ValueError('Approved binding drift before stage')
        if self.cancelled():
            raise ValueError('Session cancelled before stage')
        staged = self.control.command(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
            '-o', 'ConnectTimeout=2', 'vagrant@'+self.control.HOSTS[worker],
            'sudo -n python3 -I -S -B -c '+shlex.quote(SESSION_STAGE)],
            payload={**binding, 'helper_sha256': cpu.REHEARSED['scripts/lab_resource_guard.py']}, timeout=8)
        cpu.write(before/'staged.json', staged)
        if staged['request'] != binding['request'] or staged['limits'] != binding['limits']:
            raise ValueError('Staged target changed')
        prearm_clock = before/'prearm-clock'
        prearm_clock.mkdir()
        self.clock(prearm_clock)
        self.check_frontend_counters(before, 'pre_arm')
        if self.cancelled():
            raise ValueError('Session cancelled before arm; staged identity retained, no reuse')
        # The controller retains lock/heartbeat/cleanup ownership; the observer only reads or stops its exact episode.
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.control.execute, identity, worker, output)
            try:
                while not future.done():
                    self.require_approval()
                    check = before/'runtime'/str(time.monotonic_ns())
                    check.mkdir(parents=True)
                    current = self.memory_snapshot(cell, check, binding)
                    if current != {k: binding[k] for k in current}:
                        raise ValueError('Runtime target OOM/page-size drift')
                    if self.cancelled():
                        raise ValueError('Session cancelled during execution')
                    time.sleep(.25)
            except BaseException:
                self.control.remote(worker, 'stop', '--episode', identity['episode'])
                future.result()
                raise
            receipt = future.result()
        if receipt.get('cleanup_confirmed') is True:
            status = self.control.remote(worker, 'status', '--episode', identity['episode'])
            cpu.write(Path(output).parent/'final-helper-status.json', status)
            self.statuses[identity['episode']] = status
        return receipt

    def labels(self, cell, receipt):
        identity, binding = cell['identity'], self.bindings[cell['identity']['episode']]
        status = self.statuses[identity['episode']]
        if (identity['episode'] not in self.observed_caps
                or status['state']['request'] != binding['request'] or status['started_info']['actual_cap'] != binding['limits']
                or status['stopped']['owned_workers_remaining'] is not False or status['stopped']['reason'] != 'duration_expired'):
            raise ValueError('Session removal/target differs')
        metrics = status['stopped']['kernel_metrics']
        cap = validate_child_caps(binding['limits'], metrics, binding['worker_page_size_bytes'], swap_required=False)
        events = dict(row.split() for row in metrics['memory.events'].splitlines())
        if any(int(events[k]) != 0 for k in ('oom', 'oom_kill')):
            raise ValueError('Child OOM during session')
        if identity['kind'] == 'memory' and not binding['limits']['payload_bytes'] <= int(metrics['memory.peak']) <= cap:
            raise ValueError('Memory payload/peak proof unavailable')
        directory = Path(self.review['evidence_directory'])/cell['slot']/'after-removal'
        directory.mkdir()
        current = self.memory_snapshot(cell, directory, binding)
        if current != {k: binding[k] for k in current}:
            raise ValueError('Target OOM/page-size changed')
        if (not self.control.workers_clear() or self.control.kubectl('get', 'configmap', self.control.LOCK, '-o', 'json')['data']
                != {'phase': 'idle', 'episode': '', 'worker': ''}):
            raise ValueError('Cleanup/lock not currently clear')
        label = self.first.labels(identity, status)
        label.update(schema='lab-actual-fault-label/2', clock_contract='lab-source-clock/2',
                     kind=identity['kind'], dose=identity['dose'], counted=self.review['mode'] in {'gate-c', 'gate-d', 'gate-c-amended7'})
        validator = {'rehearsal': rehearsal_label, 'memory-qualification': qualification_label}.get(self.review['mode'], validate_label)
        return validator(identity, label)

    def observe(self, cells):
        self.require_approval()
        reviewed_pack(self.path, self.digest)
        intervals = self.control.scrape_intervals()
        observations = []
        for cell in {cell['identity']['service']: cell for cell in cells}.values():
            identity = cell['identity']
            observation = self.control.snapshot(identity, cell['worker'], intervals)
            baseline = self.baselines.setdefault(identity['service'], observation['target'])
            try:
                self.control.healthy(observation, time.time(), identity, baseline)
            except Exception as exc:
                cpu.write(Path(self.review['evidence_directory'])/'failed-health.json',
                          {'service': identity['service'], 'observation': observation, 'exception_type': type(exc).__name__})
                raise
            if hasattr(self.control, '_frontend_series_inventory') and not getattr(self.control, '_post_removal_observation', False):
                # Capture expected series only during non-fault scheduler observations.
                self.control._frontend_series_inventory.update({s['series_sha256']: s['status']
                    for s in observation['error_counts']['slow']['sources']})
            observations.append({'service': identity['service'], **observation})
        if not self.control.workers_clear():
            raise ValueError('Unexpected active worker during session observations')
        lock = self.control.kubectl('get', 'configmap', self.control.LOCK, '-o', 'json')
        if lock['data'] != {'phase': 'idle', 'episode': '', 'worker': ''}:
            raise ValueError('Session observation requires a currently idle global lock')
        for cell in cells:
            binding = self.bindings.get(cell['identity']['episode'])
            if binding is not None:
                directory = Path(self.review['evidence_directory'])/'memory-monitor'/str(time.monotonic_ns())
                directory.mkdir(parents=True)
                current = self.memory_snapshot(cell, directory, binding)
                if current != {k: binding[k] for k in current}:
                    raise ValueError('Target OOM/page-size changed during follow-up')
        return {'passed': True, 'operator_utc_uncorrected': datetime.now(timezone.utc).isoformat(),
                'services': len(self.baselines), 'lock': lock['data'], 'workers_clear': True,
                'observations': observations}
