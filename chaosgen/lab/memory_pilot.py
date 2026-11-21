"""Closed memory pilots around the unchanged controller; importing never connects."""
from datetime import datetime, timezone
import copy
import json
import math
from pathlib import Path
import shlex
import subprocess
import time
import uuid

from chaosgen.lab import cpu_pilot as cpu

PROFILES = {'shippingservice': ('k3s-worker2', 'owner_stop'),
            'recommendationservice': ('k3s-worker1', 'duration_expired')}
SOURCES = cpu.SOURCES + ('chaosgen/lab/memory_pilot.py', 'scripts/lab_memory_pilot_owner.py')


def kernel_memory_cap(budget, page_size):
    if (type(budget) is not int or type(page_size) is not int or page_size <= 0
            or page_size & (page_size-1) or budget < page_size):
        raise ValueError('Positive budget and measured power-of-two worker page size required')
    return budget//page_size*page_size


def validate_child_caps(limits, caps, page_size, *, swap_required=True, cpu_bandwidth=None):
    expected = kernel_memory_cap(limits['memory_budget_bytes'], page_size)
    expected_cpu = (limits['cpu_quota_us'], 100000) if cpu_bandwidth is None else cpu_bandwidth
    if (int(caps['memory.max']) != expected or int(caps['memory.max']) > limits['memory_budget_bytes']
            or tuple(int(v) for v in caps['cpu.max'].split()) != expected_cpu
            or swap_required and int(caps['memory.swap.max']) != 0):
        raise ValueError('Kernel memory/CPU/no-swap cap differs')
    return expected


def headroom(memory, current, limits):
    budget = math.floor(.05*memory)
    if (type(current) is not int or current < 0 or limits['memory_budget_bytes'] != budget
            or limits['payload_bytes'] != budget-4*2**20 or limits['payload_bytes'] <= 0
            or current+budget > .8*memory):
        raise ValueError('Unsafe memory payload/headroom; no dose change or retry')


def validate_binding(binding, episode):
    identity = binding['identity']
    if identity['service'] not in PROFILES or identity['kind'] != 'memory':
        raise ValueError('Closed memory profile required')
    normalized = copy.deepcopy(binding)
    for key in ('identity', 'request'):
        normalized[key].update(service='recommendationservice', kind='cpu')
    cpu.validate_binding(normalized, episode)
    headroom(identity['memory_limit_bytes'], 0, binding['limits'])
    page_size = binding['worker_page_size_bytes']
    kernel_memory_cap(binding['limits']['memory_budget_bytes'], page_size)
    if identity['memory_limit_bytes'] % page_size:
        raise ValueError('Pod limit not page-aligned; unchanged helper must not reinterpret capacity')
    events = binding['baseline_memory_events']
    if set(events) != {'oom', 'oom_kill'} or any(type(v) is not int or v < 0 for v in events.values()):
        raise ValueError('Explicit target OOM baseline required')
    return identity


def checked_pack(path, sha256):
    path = Path(path)
    if cpu.pin(path) != sha256:
        raise ValueError('Reviewed memory pack changed')
    pack = json.loads(path.read_bytes())
    if (pack['schema'] != 'lab-memory-pilot-review/1' or str(uuid.UUID(pack['run_id'])) != pack['run_id']
            or PROFILES.get(pack['service']) != (pack['worker'], pack['termination'])
            or pack['dose'] != 'low' or pack['duration_seconds'] != 30
            or pack['clock_contract'] != cpu.CONTRACT['version']
            or pack['binding_policy'] != 'resolve-once-before-approval'
            or set(pack['source_sha256']) != set(SOURCES)):
        raise ValueError('Closed memory scope/pins required')
    for name, expected in pack['source_sha256'].items():
        if cpu.pin(cpu.ROOT/name) != expected or name in cpu.REHEARSED and expected != cpu.REHEARSED[name]:
            raise ValueError('Runtime source drift')
    paths = [Path(pack[k]).resolve() for k in ('preflight_directory', 'run_directory', 'observer_directory')]
    if len(set(paths)) != 3 or any(p.parent != path.resolve().parent or p.is_symlink() for p in paths):
        raise ValueError('Separate local evidence directories required')
    binding_path = paths[0]/'binding.json'
    if binding_path.exists():
        binding = json.loads(binding_path.read_bytes())
        identity = validate_binding(binding, pack['run_id'])
        if identity['service'] != pack['service']:
            raise ValueError('Approved service differs')
        approval_path = paths[1]/'approval.json'
        if approval_path.exists() and json.loads(approval_path.read_bytes())['binding_sha256'] != cpu.pin(binding_path):
            raise ValueError('Approved binding changed')
        pack.update(binding=binding, gate_b={'identity': identity, 'node': pack['worker']})
    return pack


class MemoryPilot(cpu.CpuPilot):
    check_pack = staticmethod(checked_pack)
    validate_binding = staticmethod(validate_binding)

    def approve(self, owner, *, now=None):
        self.require_preflight(time.time())
        report = json.loads((Path(self.pack['preflight_directory'])/'memory.json').read_bytes())
        if not 0 <= time.monotonic()-report['collected_monotonic'] <= 10:
            raise ValueError('Memory headroom receipt stale before approval')
        return super().approve(owner, now=now)

    def completion_ok(self, receipt, observed):
        expected = self.pack['termination']
        return (receipt.get('completed') is (expected == 'duration_expired')
                and receipt.get('stop_receipt', {}).get('reason') == expected
                and observed.get('termination') == expected
                and (expected != 'owner_stop' or receipt.get('abort_reason') == 'ValueError: Episode ended early or without normal expiry'))


MEMORY_READ = r'''
import hashlib,json,os,sys,time
from pathlib import Path
p=json.load(sys.stdin);h=Path('/opt/chaosgen-lab/lab_resource_guard.py')
if h.is_symlink() or h.stat().st_uid!=0 or h.stat().st_mode&0o077:raise ValueError('Unsafe helper')
src=h.read_bytes()
if hashlib.sha256(src).hexdigest()!=p['helper_sha256']:raise ValueError('Helper drift')
ns={'__name__':'memory_check','__file__':str(h)};exec(compile(src,str(h),'exec'),ns)
request,limits=ns['resolve_identity'](p['identity'])
target=Path(request['target_cgroup']);events=dict(row.split() for row in (target/'memory.events').read_text().splitlines())
child=target/('chaosgen-fault-'+request['episode'])
def read_caps(child,started):
 if not started or not child.exists():return None
 try:return {k:(child/k).read_text().strip() for k in ('memory.max','memory.swap.max','cpu.max')}
 except FileNotFoundError:
  if child.exists():raise
caps=read_caps(child,(ns['STATE']/request['episode']/'started.json').exists())
print(json.dumps({'request':request,'limits':limits,'child_caps':caps,'current':int((target/'memory.current').read_text()),
 'worker_page_size_bytes':os.sysconf('SC_PAGE_SIZE'),'page_size_source':'worker os.sysconf(SC_PAGE_SIZE)',
 'events':{k:int(events[k]) for k in ('oom','oom_kill')},'worker_utc':time.time()}))
'''

MEMORY_STAGE = cpu.STAGE.replace(
    "i['service']!='recommendationservice' or i['namespace']!='default' or i['kind']!='cpu'",
    "i['service'] not in {'shippingservice','recommendationservice'} or i['namespace']!='default' or i['kind']!='memory'")
# Pinned stage template retains secure exclusive installation; only the closed profile changes.
assert MEMORY_STAGE != cpu.STAGE and "i['kind']!='cpu'" not in MEMORY_STAGE


class MemoryExecutor(cpu.CpuPilotExecutor):
    stage_source = MEMORY_STAGE

    def observer_remote(self, pack, action, directory):
        if action not in {'status', 'stop'}:
            raise ValueError('Independent observer permits status/stop only')
        stamp = str(time.monotonic_ns())+'-'+action
        try:
            result = subprocess.run(self.control.ssh_args(pack['worker'], action, '--episode', pack['run_id']),
                                    capture_output=True, timeout=4)
        except subprocess.TimeoutExpired as exc:
            (directory/(stamp+'.stdout')).write_bytes(exc.stdout or b'')
            (directory/(stamp+'.stderr')).write_bytes(exc.stderr or b'')
            raise
        (directory/(stamp+'.stdout')).write_bytes(result.stdout)
        (directory/(stamp+'.stderr')).write_bytes(result.stderr)
        if result.returncode:
            raise ValueError('Independent helper command failed; no retry')
        return json.loads(result.stdout) if action == 'status' else None

    def parse_discovered(self, text, pack):
        return cpu.parse_target(text, pack['run_id'], service=pack['service'], worker=pack['worker'], kind='memory')

    def memory_read(self, pack, directory):
        identity = pack['binding']['identity'] if 'binding' in pack else self.discover(pack)
        value = self.control.command(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
            '-o', 'ConnectTimeout=2', 'vagrant@'+self.control.HOSTS[pack['worker']],
            'sudo -n python3 -I -S -B -c '+shlex.quote(MEMORY_READ)],
            payload={'identity': identity, 'helper_sha256': cpu.REHEARSED['scripts/lab_resource_guard.py']}, timeout=4)
        value['collected_monotonic'] = time.monotonic()
        cpu.write(directory/'memory.json', value)
        headroom(identity['memory_limit_bytes'], value['current'], value['limits'])
        page_size = value['worker_page_size_bytes']
        kernel_memory_cap(value['limits']['memory_budget_bytes'], page_size)
        if (value['page_size_source'] != 'worker os.sysconf(SC_PAGE_SIZE)'
                or identity['memory_limit_bytes'] % page_size
                or 'worker_page_size_bytes' in pack.get('binding', {})
                and page_size != pack['binding']['worker_page_size_bytes']):
            raise ValueError('Worker page-size receipt/capacity differs')
        if value.get('child_caps') is not None:
            validate_child_caps(value['limits'], value['child_caps'], page_size)
        return value

    def qualify(self, pack, directory):
        binding = super().qualify(pack, directory)
        value = self.memory_read({**pack, 'binding': binding}, directory)
        if value['request'] != binding['request'] or value['limits'] != binding['limits']:
            raise ValueError('Memory read target drift')
        return {**binding, 'baseline_memory_events': value['events'], 'worker_page_size_bytes': value['worker_page_size_bytes']}

    def prepare(self, pack, directory, cancelled):
        super().prepare(pack, directory, cancelled)
        if cancelled():
            return
        check = directory/'prearm-memory'
        check.mkdir()
        value = self.memory_read(pack, check)
        if (value['request'] != pack['binding']['request'] or value['limits'] != pack['binding']['limits']
                or value['events'] != pack['binding']['baseline_memory_events']):
            raise ValueError('Memory admission changed before arm')

    def run(self, pack, directory):
        receipt = self.control.execute(pack['binding']['identity'], pack['worker'], directory/'control')
        if receipt.get('cleanup_confirmed'):
            status = self.control.remote(pack['worker'], 'status', '--episode', pack['run_id'])
            cpu.write(directory/'final-helper-status.json', status)
            validate_removal(pack, status)
            value = self.memory_read(pack, directory)
            if (value['events'] != pack['binding']['baseline_memory_events']
                    or value['request'] != pack['binding']['request'] or value['limits'] != pack['binding']['limits']):
                raise ValueError('Target OOM counters or binding changed')
            label = self.first.labels(pack['binding']['identity'], status)
            label.update(kind='memory', schema='lab-actual-fault-label/2', clock_contract=cpu.CONTRACT['version'])
            cpu.write(directory/'actual-fault-label.json', label)
        return receipt

    def recover(self, pack, directory):
        recovery = super().recover(pack, directory)
        value = self.memory_read(pack, directory)
        if (value['events'] != pack['binding']['baseline_memory_events']
                or value['request'] != pack['binding']['request'] or value['limits'] != pack['binding']['limits']):
            raise ValueError('Target OOM counters/binding changed during recovery')
        return recovery


def validate_removal(pack, status):
    binding, stopped, onset = pack['binding'], status['stopped'], status['started_info']
    limits = binding['limits']
    if (status['state']['request'] != binding['request'] or onset['actual_cap'] != limits
            or stopped['episode'] != pack['run_id'] or stopped['owned_workers_remaining'] is not False
            or stopped['reason'] != pack['termination']):
        raise ValueError('Memory target/cap/termination differs')
    metrics = stopped['kernel_metrics']
    events = dict(row.split() for row in metrics['memory.events'].splitlines())
    actual_cap = validate_child_caps(limits, metrics, binding['worker_page_size_bytes'], swap_required=False)
    if (any(int(events[k]) != 0 for k in ('oom', 'oom_kill'))
            or not limits['payload_bytes'] <= int(metrics['memory.peak']) <= actual_cap):
        raise ValueError('Child memory cap/payload/OOM proof failed')
    duration = stopped['removed_monotonic']-onset['onset_monotonic']
    wall = (datetime.fromisoformat(stopped['removed_utc'])-datetime.fromisoformat(onset['onset_utc'])).total_seconds()
    if (any(datetime.fromisoformat(t).utcoffset() != timezone.utc.utcoffset(None) for t in (onset['onset_utc'], stopped['removed_utc']))
            or abs(wall-duration) > 1 or not (0 < duration <= 35)
            or pack['termination'] == 'duration_expired' and not 29 <= duration <= 35):
        raise ValueError('Memory label/timing invalid')


def observe(pilot, executor):
    pack = pilot.pack
    directory = Path(pack['observer_directory'])
    directory.mkdir(exist_ok=False)
    approval = json.loads((pilot.directory/'approval.json').read_bytes())
    result = {'run_id': pack['run_id'], 'pack_sha256': pilot.sha256, 'binding_sha256': approval['binding_sha256'],
              'termination': pack['termination'], 'passed': False, 'stop_attempted': False, 'kernel_caps_observed': False}
    announced = False
    deadline, first_seen, last_negative, onset_lower, onset = time.monotonic()+180, None, None, None, None
    try:
        while time.monotonic() < deadline:
            checked_pack(pilot.pack_path, pilot.sha256)
            cpu.write(directory/'ready.json', {**result, 'phase': 'OBSERVING', 'updated_unix': time.time(), 'updated_monotonic': time.monotonic()})
            if not announced:
                print('Observer heartbeat ready: '+pack['run_id'], flush=True)
                announced = True
            state = json.loads((pilot.directory/'state.json').read_bytes())['phase']
            if state in {'FAILED_RECONCILE', 'CANCELLED_BEFORE_ARM', 'UNCERTAIN_CLEANUP'}:
                raise ValueError('Owner failed before verified removal')
            if state in {'EXECUTING', 'RECOVERY'}:
                began = time.monotonic()
                status = executor.observer_remote(pack, 'status', directory)
                cpu.write(directory/'latest-helper-status.json', status)
                if status.get('started'):
                    memory = executor.memory_read(pack, directory)
                    cpu.write(directory/('memory-check-'+str(time.monotonic_ns())+'.json'), memory)
                    if memory.get('child_caps') is not None:
                        result['kernel_caps_observed'] = True
                    if memory['request'] != pack['binding']['request'] or memory['events'] != pack['binding']['baseline_memory_events']:
                        raise ValueError('Target memory/PID/OOM drift')
                    if status['state']['request'] != pack['binding']['request'] or onset is not None and onset != status['started_info']:
                        raise ValueError('Observed onset/target drift')
                    onset = status['started_info']
                    if first_seen is None:
                        first_seen, onset_lower = time.monotonic(), last_negative
                else:
                    last_negative = began
                if status.get('stopped'):
                    validate_removal(pack, status)
                    if not result['kernel_caps_observed']:
                        raise ValueError('Runtime child caps were not observed')
                    if pack['termination'] == 'owner_stop':
                        raise ValueError('Expired/removed before deliberate owner stop')
                    result.update(passed=True, onset=onset, removal=status['stopped'])
                    return result
                if first_seen is not None and pack['termination'] == 'owner_stop' and time.monotonic()-first_seen >= 10:
                    requested = time.monotonic()
                    result.update(stop_attempted=True, observation_relative_request_seconds=requested-first_seen,
                        onset_relative_lower_seconds=requested-first_seen,
                        onset_relative_upper_seconds=None if onset_lower is None else requested-onset_lower)
                    cpu.write(directory/'stop-dispatch.json', result)
                    executor.observer_remote(pack, 'stop', directory)
                    after = executor.observer_remote(pack, 'status', directory)
                    elapsed = time.monotonic()-requested
                    cpu.write(directory/'after-stop.json', after)
                    validate_removal(pack, after)
                    if (not result['kernel_caps_observed'] or after['started_info'] != onset or onset_lower is None
                            or not 9 <= requested-first_seen <= 12 or elapsed > 30):
                        raise ValueError('Stop/onset bound unqualified; >=60 s is failure')
                    result.update(passed=True, removal_upper_bound_seconds=elapsed, onset=onset, removal=after['stopped'])
                    return result
            time.sleep(.25)
        raise ValueError('Observer timeout; no retry')
    except BaseException as exc:
        result.update(exception_type=type(exc).__name__, outcome='UNKNOWN; reconcile, no retry')
        raise
    finally:
        cpu.write(directory/'result.json', result)
        cpu.write(directory/'ready.json', {**result, 'phase': 'STOPPED', 'updated_unix': time.time(), 'updated_monotonic': time.monotonic()})
