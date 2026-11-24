"""One owner-approved CPU pilot; source inspection/import never connects."""
import hashlib
import json
import math
from pathlib import Path
import re
import shlex
import subprocess
import time
import uuid

from chaosgen.lab.approved_bridge import Bridge, REHEARSED, ROOT, READ_ONLY_PROBE, RehearsedExecutor, pin, write
from chaosgen.lab.clock_alignment import CONTRACT, evaluate, qualify_transport, query

SOURCES = tuple(REHEARSED) + ('chaosgen/lab/approved_bridge.py', 'chaosgen/lab/clock_alignment.py',
                            'chaosgen/lab/cpu_pilot.py', 'scripts/lab_cpu_pilot_owner.py')
IDENTITY_FIELDS = {'episode', 'service', 'kind', 'target_cgroup', 'duration_seconds', 'cpu_limit_cores',
                   'memory_limit_bytes', 'pod_uid', 'container_id', 'scope', 'namespace', 'dose'}


def validate_binding(binding, episode):
    identity, request, limits = (binding[key] for key in ('identity', 'request', 'limits'))
    if set(identity) != IDENTITY_FIELDS or {key: value for key, value in request.items()
            if key not in {'app_pid', 'app_start_ticks'}} != identity:
        raise ValueError('Closed identity and exact resolved PID binding required')
    expected = {'episode': episode, 'service': 'recommendationservice', 'namespace': 'default',
                'kind': 'cpu', 'dose': 'low', 'duration_seconds': 30, 'cpu_limit_cores': .2, 'scope': 'pod'}
    if any(identity.get(key) != value for key, value in expected.items()):
        raise ValueError('Only recommendationservice low CPU 0.01 core/30 s is supported')
    if str(uuid.UUID(identity['pod_uid'])) != identity['pod_uid'] or not re.fullmatch('[0-9a-f]{64}', identity['container_id']):
        raise ValueError('Canonical Pod/container identity required')
    cgroup = '/sys/fs/cgroup/kubepods.slice/kubepods-burstable.slice/kubepods-burstable-pod' + identity['pod_uid'].replace('-', '_') + '.slice'
    memory = identity['memory_limit_bytes']
    if (identity['target_cgroup'] != cgroup or type(memory) is not int or not 64*2**20 <= memory <= 512*2**20
            or any(type(request.get(key)) is not int or request[key] <= 0 for key in ('app_pid', 'app_start_ticks'))
            or limits.get('cpu_quota_us') != 1000 or limits.get('memory_budget_bytes') != math.floor(.05*memory)
            or type(limits.get('target_inode')) is not int or limits['target_inode'] <= 0):
        raise ValueError('Exact capacity, kernel quota and target inode required')
    baseline = binding['baseline_target']
    if (baseline['uid'] != identity['pod_uid'] or baseline['container_id'] != identity['container_id']
            or baseline['ready'] is not True or baseline['oom'] is not False
            or type(baseline['restarts']) is not int or baseline['restarts'] < 0):
        raise ValueError('Healthy target baseline required')
    return identity


def checked_pack(path, sha256):
    path = Path(path)
    if pin(path) != sha256:
        raise ValueError('Reviewed CPU pilot pack changed')
    pack = json.loads(path.read_bytes())
    if (pack['schema'] != 'lab-cpu-pilot-review/1' or str(uuid.UUID(pack['run_id'])) != pack['run_id']
            or pack['service'] != 'recommendationservice' or pack['worker'] != 'k3s-worker1'
            or pack['cpu_cores'] != .01 or pack['duration_seconds'] != 30
            or pack['clock_contract'] != CONTRACT['version'] or pack['binding_policy'] != 'resolve-once-before-approval'):
        raise ValueError('Reviewed CPU scope differs')
    if set(pack['source_sha256']) != set(SOURCES):
        raise ValueError('Closed runtime source pins required')
    for name, expected in pack['source_sha256'].items():
        source = (ROOT/name).resolve()
        if not source.is_relative_to(ROOT) or pin(source) != expected or name in REHEARSED and expected != REHEARSED[name]:
            raise ValueError('Runtime source pin changed')
    paths = [Path(pack[key]).resolve() for key in ('preflight_directory', 'run_directory', 'observer_directory')]
    if len(set(paths)) != 3 or any(p.parent != path.parent.resolve() or p.is_symlink() for p in paths):
        raise ValueError('Three distinct local episode evidence directories required')
    binding_path = Path(pack['preflight_directory'])/'binding.json'
    if binding_path.exists():
        binding = json.loads(binding_path.read_bytes())
        identity = validate_binding(binding, pack['run_id'])
        approval_path = Path(pack['run_directory'])/'approval.json'
        if approval_path.exists() and json.loads(approval_path.read_bytes()).get('binding_sha256') != pin(binding_path):
            raise ValueError('Approved target binding changed')
        pack['gate_b'] = {'identity': identity, 'node': pack['worker']}
        pack['binding'] = binding
    return pack


class CpuPilot(Bridge):
    """Reuse approval/lease/atomic evidence primitives without changing the r8 bridge."""
    check_pack = staticmethod(checked_pack)
    validate_binding = staticmethod(validate_binding)

    def completion_ok(self, receipt, observed):
        return receipt.get('completed') is True

    def __init__(self, path, sha256):
        self.pack_path, self.sha256 = Path(path), sha256
        self.pack = self.check_pack(path, sha256)
        self.directory = Path(self.pack['run_directory'])

    def preflight(self, executor):
        directory = Path(self.pack['preflight_directory'])
        directory.mkdir(exist_ok=False)
        result = {'run_id': self.pack['run_id'], 'pack_sha256': self.sha256, 'passed': False, 'remote_read_only': True}
        try:
            binding = executor.qualify(self.pack, directory)
            self.validate_binding(binding, self.pack['run_id'])
            write(directory/'binding.json', binding)
            result.update(passed=True, binding_sha256=pin(directory/'binding.json'))
        except Exception as exc:
            result['exception_type'] = type(exc).__name__
            raise
        finally:
            result.update(finished_unix=time.time(), finished_monotonic=time.monotonic(), operator_utc_status='uncorrected')
            write(directory/'result.json', result)
        return result

    def require_preflight(self, now):
        super().require_preflight(now)
        result = json.loads((Path(self.pack['preflight_directory'])/'result.json').read_bytes())
        elapsed = time.monotonic()-result['finished_monotonic']
        if not 0 <= elapsed <= 60 or abs((now-result['finished_unix'])-elapsed) > .1:
            raise ValueError('Stale preflight or local wall/monotonic step')

    def approve(self, owner, *, now=None):
        self.pack = self.check_pack(self.pack_path, self.sha256)
        if 'binding' not in self.pack:
            raise ValueError('Read-only target binding must precede approval')
        super().approve(owner, now=now)
        path = self.directory/'approval.json'
        approval = json.loads(path.read_bytes())
        approval.update(binding_sha256=pin(Path(self.pack['preflight_directory'])/'binding.json'),
                        expires_monotonic=time.monotonic()+7200, clock_contract=CONTRACT['version'])
        write(path, approval)

    def require_observer(self):
        super().require_observer()
        ready = json.loads((Path(self.pack['observer_directory'])/'ready.json').read_bytes())
        if (ready.get('binding_sha256') != pin(Path(self.pack['preflight_directory'])/'binding.json')
                or not 0 <= time.monotonic()-ready['updated_monotonic'] <= 5):
            raise ValueError('Observer binding/monotonic lease differs')

    def start(self, executor):
        self.pack = self.check_pack(self.pack_path, self.sha256)
        approval = json.loads((self.directory/'approval.json').read_bytes())
        if (approval['run_id'] != self.pack['run_id'] or approval['pack_sha256'] != self.sha256
                or time.time() >= approval['expires_unix'] or time.monotonic() >= approval['expires_monotonic']):
            raise ValueError('Approval invalid or expired')
        self.require_preflight(time.time())
        self.require_observer()
        with (self.directory/'started.json').open('x', encoding='utf-8') as stream:
            json.dump({'run_id': self.pack['run_id'], 'approval': approval}, stream)
        try:
            if self.cancelled():
                write(self.directory/'state.json', {'phase': 'CANCELLED_BEFORE_ARM', 'run_id': self.pack['run_id']})
                return
            write(self.directory/'state.json', {'phase': 'ADMISSION', 'run_id': self.pack['run_id']})
            executor.prepare(self.pack, self.directory, self.cancelled)
            self.check_pack(self.pack_path, self.sha256)
            self.require_observer()
            if self.cancelled() or time.monotonic() >= approval['expires_monotonic'] or time.time() >= approval['expires_unix']:
                raise ValueError('Cancelled or expired before arm')
            write(self.directory/'state.json', {'phase': 'EXECUTING', 'run_id': self.pack['run_id']})
            receipt = executor.run(self.pack, self.directory)
            write(self.directory/'controller-receipt.json', receipt)
            if receipt.get('episode') != self.pack['run_id'] or not receipt.get('cleanup_confirmed') or not receipt.get('global_lock_released'):
                write(self.directory/'state.json', {'phase': 'UNCERTAIN_CLEANUP', 'run_id': self.pack['run_id'], 'receipt': receipt})
                return
            write(self.directory/'state.json', {'phase': 'RECOVERY', 'run_id': self.pack['run_id']})
            recovery = executor.recover(self.pack, self.directory)
            write(self.directory/'recovery.json', recovery)
            observer = Path(self.pack['observer_directory'])/'result.json'
            deadline = time.monotonic()+4
            while not observer.exists() and time.monotonic() < deadline:
                time.sleep(.1)
            observed = json.loads(observer.read_bytes()) if observer.exists() else {}
            success = (self.completion_ok(receipt, observed) and receipt.get('target_readback', {}).get('target_identity_unchanged') is True
                       and recovery.get('passed') is True and observed.get('passed') is True
                       and observed.get('run_id') == self.pack['run_id'] and observed.get('pack_sha256') == self.sha256
                       and observed.get('binding_sha256') == approval['binding_sha256'] and not self.cancelled())
            write(self.directory/'state.json', {'phase': 'COMPLETE' if success else 'FAILED_QUALIFICATION',
                                               'run_id': self.pack['run_id'], 'receipt': receipt})
        except BaseException as exc:
            write(self.directory/'state.json', {'phase': 'FAILED_RECONCILE', 'run_id': self.pack['run_id'], 'exception_type': type(exc).__name__})
            raise


STAGE = r'''
import hashlib,json,subprocess,sys
from pathlib import Path
p=json.loads(sys.stdin.buffer.read(65537));i=p['identity'];h=Path('/opt/chaosgen-lab/lab_resource_guard.py')
if h.is_symlink() or h.stat().st_uid!=0 or h.stat().st_mode&0o077:raise ValueError('Helper ownership differs')
src=h.read_bytes()
if hashlib.sha256(src).hexdigest()!=p['helper_sha256']:raise ValueError('Helper source differs')
if (i['service']!='recommendationservice' or i['namespace']!='default' or i['kind']!='cpu'
    or i['dose']!='low' or i['duration_seconds']!=30 or i['cpu_limit_cores']!=.2):raise ValueError('CPU pilot scope differs')
ns={'__name__':'cpu_pilot_stage','__file__':str(h)};exec(compile(src,str(h),'exec'),ns)
request,limits=ns['resolve_identity'](i)
if request!=p['request'] or limits!=p['limits'] or limits['cpu_quota_us']!=1000:raise ValueError('Preapproved target drift')
for parent in (ns['STATE'],ns['STATE']/'identities'):
    if parent.is_symlink() or not parent.is_dir() or parent.stat().st_uid!=0 or parent.stat().st_mode&0o077:raise ValueError('Unsafe installed identity directory')
path=ns['STATE']/'identities'/(i['episode']+'.json')
if path.exists() or (ns['STATE']/i['episode']).exists():raise ValueError('Episode already staged or used')
fd=__import__('os').open(path,__import__('os').O_WRONLY|__import__('os').O_CREAT|__import__('os').O_EXCL,0o600)
with __import__('os').fdopen(fd,'w') as stream:json.dump(i,stream);stream.flush();__import__('os').fsync(stream.fileno())
if path.stat().st_uid!=0 or path.stat().st_mode&0o077:raise ValueError('Identity ownership/mode differs')
print(json.dumps({'request':request,'limits':limits,'identity_staged':True}))
'''


class CpuPilotExecutor(RehearsedExecutor):
    stage_source = STAGE

    def parse_discovered(self, text, pack):
        return parse_target(text, pack['run_id'])

    def discover(self, pack):
        projection = ('{range .items[*]}{.metadata.name}{"|"}{.metadata.uid}{"|"}{.spec.nodeName}{"|"}'
                      '{range .spec.containers[*]}{.name}{","}{.resources.limits.cpu}{","}{.resources.limits.memory}{";"}{end}{"|"}'
                      '{range .status.containerStatuses[*]}{.name}{","}{.containerID}{","}{.ready}{","}{.restartCount}{","}{.state.terminated.reason}{";"}{end}{"\\n"}{end}')
        result = subprocess.run(['kubectl', '--context', 'default', '--namespace', 'default', 'get', 'pods',
                                 '-l', 'app='+pack['service'], '-o', 'jsonpath='+projection], capture_output=True, timeout=2)
        if result.returncode or len(result.stdout) > 4096:
            raise ValueError('Target metadata unavailable')
        return self.parse_discovered(result.stdout.decode(), pack)

    def clock(self, directory):
        wall, began = time.time(), time.monotonic()
        body = self.control.get_json('/api/v1/query', {'query': query(), 'timeout': '1s'})
        elapsed, ended = time.monotonic()-began, time.time()
        result = qualify_transport(evaluate(body), elapsed)
        result['operator_clock_metadata'] = {'operator_start_unix': wall, 'operator_end_unix': ended,
                                            'absolute_offset_gated': False, 'operator_utc_status': 'uncorrected'}
        if result['passed']:
            server_now = body['data']['result'][0]['value'][0]
            result['operator_clock_metadata'].update(laptop_minus_prometheus_seconds=(wall+ended)/2-server_now,
                                                     estimate_uncertainty_seconds=max(elapsed, ended-wall)/2+.005)
        if abs((ended-wall)-elapsed) > .1:
            result.update(passed=False, status='UNKNOWN')
            result['reasons'].append('Local wall/monotonic step during clock request')
        write(directory/'clock-response.json', body)
        write(directory/'clock-result.json', result)
        if not result['passed']:
            raise ValueError('Source clock alignment is not qualified')

    def qualify(self, pack, directory):
        identity = self.discover(pack)
        write(directory/'discovered-identity.json', identity)
        self.clock(directory)
        history = self.first.calm_history(identity, pack['worker'], self.control.scrape_intervals())
        write(directory/'history.json', history)
        lock = self.control.kubectl('get', 'configmap', self.control.LOCK, '-o', 'json')
        write(directory/'lock.json', lock)
        if lock['data'] != {'phase': 'idle', 'episode': '', 'worker': ''}:
            raise ValueError('Global lock is occupied')
        selected, failures = None, []
        for worker, host in self.control.HOSTS.items():
            try:
                value = self.control.command(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
                        '-o', 'ConnectTimeout=2', 'vagrant@'+host, 'sudo -n python3 -I -S -B -c '+shlex.quote(READ_ONLY_PROBE)],
                        payload={'identity': identity if worker == pack['worker'] else None,
                                 'helper_sha256': REHEARSED['scripts/lab_resource_guard.py']}, timeout=8)
                write(directory/(worker+'-readback.json'), value)
                if value['ntp_synchronized'] is not True or any(not row['stopped'] or row['fault_scope_present'] for row in value['inventory']):
                    raise ValueError('Worker synchronization or clear-state check failed')
                if worker == pack['worker']:
                    selected = value['qualification']
            except Exception as exc:
                failures.append({'worker': worker, 'exception_type': type(exc).__name__})
        write(directory/'workers-summary.json', {'passed': not failures, 'failures': failures})
        if failures:
            raise ValueError('Worker qualification failed; both readbacks attempted without retries')
        return {'identity': identity, 'request': selected['request'], 'limits': selected['limits'],
                'baseline_target': history['latest']['target']}

    def prepare(self, pack, directory, cancelled):
        before = directory/'before-stage'
        before.mkdir()
        current = self.qualify(pack, before)
        if current != pack['binding']:
            raise ValueError('Fresh target/PID/capacity/inode/restart differs from approval')
        write(directory/'admission-history.json', json.loads((before/'history.json').read_bytes()))
        if cancelled():
            return
        staged = self.control.command(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
                 '-o', 'ConnectTimeout=2', 'vagrant@'+self.control.HOSTS[pack['worker']],
                 'sudo -n python3 -I -S -B -c '+shlex.quote(self.stage_source)],
                 payload={**current, 'helper_sha256': REHEARSED['scripts/lab_resource_guard.py']}, timeout=8)
        write(directory/'node-stage.json', staged)
        if staged.get('request') != current['request'] or staged.get('limits') != current['limits'] or staged.get('identity_staged') is not True:
            raise ValueError('Staged target differs')
        after = directory/'prearm-clock'
        after.mkdir()
        self.clock(after)

    def run(self, pack, directory):
        identity = pack['binding']['identity']
        receipt = self.control.execute(identity, pack['worker'], directory/'control')
        if receipt.get('cleanup_confirmed'):
            status = self.control.remote(pack['worker'], 'status', '--episode', pack['run_id'])
            write(directory/'final-helper-status.json', status)
            if status['state']['request'] != pack['binding']['request']:
                raise ValueError('Final target binding differs')
            label = self.first.labels(identity, status)
            label.update(schema='lab-actual-fault-label/2', clock_contract=CONTRACT['version'])
            write(directory/'actual-fault-label.json', label)
        return receipt

    def recover(self, pack, directory):
        recovery = super().recover(pack, directory)
        lock = self.control.kubectl('get', 'configmap', self.control.LOCK, '-o', 'json')
        clear = self.control.workers_clear()
        target = self.control.verify_recorded_target(pack['worker'], pack['binding']['identity'], pack['binding']['request'])
        postcheck = {'lock': lock, 'workers_clear': clear, 'target': target,
                     'passed': clear and lock['data'] == {'phase': 'idle', 'episode': '', 'worker': ''}
                     and target.get('target_identity_unchanged') is True}
        write(directory/'postcheck.json', postcheck)
        if not postcheck['passed']:
            raise ValueError('Current cleanup/lock/target postcheck failed')
        return recovery


def parse_target(text, episode, *, service='recommendationservice', worker='k3s-worker1', kind='cpu'):
    expected_worker = worker
    rows = text.strip().splitlines()
    if len(rows) != 1:
        raise ValueError('Exactly one target Pod required')
    name, uid, worker, containers, statuses = rows[0].split('|')
    definitions = [row.split(',') for row in containers.split(';') if row]
    states = [row.split(',') for row in statuses.split(';') if row]
    if (worker != expected_worker or not name.startswith(service+'-')
            or len(definitions) != 1 or len(states) != 1 or definitions[0][0] != states[0][0]
            or states[0][2] != 'true' or states[0][4] == 'OOMKilled'):
        raise ValueError('Single healthy target on worker1 required')
    cpu, memory = definitions[0][1:]
    if cpu not in {'200m', '0.2'}:
        raise ValueError('Actual CPU capacity must be 0.2 core; no dose lowering')
    match = re.fullmatch(r'([1-9][0-9]*)(Ki|Mi|Gi)?', memory)
    if not match or not states[0][1].startswith('containerd://'):
        raise ValueError('Explicit bounded memory and containerd identity required')
    amount = int(match[1])*{None: 1, 'Ki': 2**10, 'Mi': 2**20, 'Gi': 2**30}[match[2]]
    if not 64*2**20 <= amount <= 512*2**20:
        raise ValueError('Memory capacity outside helper envelope')
    return {'episode': episode, 'service': service, 'namespace': 'default', 'scope': 'pod',
            'kind': kind, 'dose': 'low', 'duration_seconds': 30, 'cpu_limit_cores': .2,
            'memory_limit_bytes': amount, 'pod_uid': uid, 'container_id': states[0][1].removeprefix('containerd://'),
            'target_cgroup': '/sys/fs/cgroup/kubepods.slice/kubepods-burstable.slice/kubepods-burstable-pod'+uid.replace('-', '_')+'.slice'}


def observe(pilot, executor):
    pack = pilot.pack
    approval = json.loads((pilot.directory/'approval.json').read_bytes())
    directory = Path(pack['observer_directory'])
    directory.mkdir(exist_ok=False)
    result = {'run_id': pack['run_id'], 'pack_sha256': pilot.sha256, 'binding_sha256': approval['binding_sha256'],
              'passed': False, 'stop_attempted': False}
    announced, deadline, onset = False, time.monotonic()+180, None
    try:
        while time.monotonic() < deadline:
            checked_pack(pilot.pack_path, pilot.sha256)
            write(directory/'ready.json', {**result, 'phase': 'OBSERVING', 'updated_unix': time.time(),
                                           'updated_monotonic': time.monotonic()})
            if not announced:
                print('Observer ready: '+pack['run_id']+'; status-only, no early stop', flush=True)
                announced = True
            state = json.loads((pilot.directory/'state.json').read_bytes())
            if state['phase'] in {'FAILED_RECONCILE', 'CANCELLED_BEFORE_ARM', 'UNCERTAIN_CLEANUP'}:
                raise ValueError('Owner stopped before verified normal removal')
            if state['phase'] in {'EXECUTING', 'RECOVERY'}:
                status = executor.control.remote(pack['worker'], 'status', '--episode', pack['run_id'])
                if status.get('started'):
                    if status['state']['request'] != pack['binding']['request']:
                        raise ValueError('Observed target binding differs')
                    if onset is not None and onset != status['started_info']:
                        raise ValueError('Onset receipt changed')
                    onset = status['started_info']
                    write(directory/'latest-helper-status.json', status)
                if status.get('stopped'):
                    stopped = status['stopped']
                    if (onset is None or stopped.get('episode') != pack['run_id'] or stopped['reason'] != 'duration_expired' or stopped['owned_workers_remaining'] is not False
                            or not 29 <= stopped['removed_monotonic']-onset['onset_monotonic'] <= 35):
                        raise ValueError('Independent normal-removal receipt unqualified')
                    result.update(passed=True, onset=onset, removal=stopped)
                    return result
            time.sleep(.25)
        raise ValueError('Observer deadline expired; no retry')
    except BaseException as exc:
        result['exception_type'] = type(exc).__name__
        raise
    finally:
        write(directory/'result.json', result)
        write(directory/'ready.json', {**result, 'phase': 'STOPPED', 'updated_unix': time.time(),
                                       'updated_monotonic': time.monotonic()})
