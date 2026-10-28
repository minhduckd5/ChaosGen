"""Owner-run bridge; imports never connect. Rehearsed controller bytes stay intact."""
import hashlib
import importlib.util
import json
import math
import subprocess
from pathlib import Path
import time
import uuid

from chaosgen.advisor.lab_cpu_profile import BACKEND, validate_lab_cpu_experiment
from chaosgen.schemas.faults import ChaosExperiment

ROOT = Path(__file__).resolve().parents[2]
REHEARSED = {
    'scripts/lab_resource_guard.py': 'b464e799e235b60953fa52adbb4829ae923a96f6ae0b613eb4876cb85bd14e94',
    'scripts/lab_safety_control.py': '5dfc85acaab2f6052df638c77bdd2bfd04f2c4c660755003ca4416e7d84cf19d',
    'scripts/run_lab_first_light.py': 'cce32180fb9b291743b366d198bec93f2b495877785952490b5bfc13e3c1db0e',
}

READ_ONLY_PROBE = r'''
import hashlib,json,subprocess,sys,time
from pathlib import Path
p=json.load(sys.stdin);helper=Path('/opt/chaosgen-lab/lab_resource_guard.py')
if helper.is_symlink() or helper.stat().st_uid!=0 or helper.stat().st_mode&0o077:
    raise ValueError('Helper ownership/mode differs')
source=helper.read_bytes()
if hashlib.sha256(source).hexdigest()!=p['helper_sha256']:raise ValueError('Helper hash differs')
ns={'__name__':'readonly_probe','__file__':str(helper)};exec(compile(source,str(helper),'exec'),ns)
root=ns['STATE']
if root.is_symlink() or not root.is_dir() or root.stat().st_uid!=0 or root.stat().st_mode&0o077:
    raise ValueError('Existing secure state root required; no creation allowed')
rows=[]
for directory in sorted(root.iterdir()):
    state=directory/'state.json'
    if directory.is_dir() and state.exists():
        if directory.is_symlink() or state.is_symlink():raise ValueError('State alias denied')
        value=ns['read_json'](state);request=ns['validate_request'](value['request'])
        scope=Path(request['target_cgroup'])/('chaosgen-fault-'+request['episode'])
        if value['fault_cgroup']!=str(scope):raise ValueError('Owned scope differs')
        rows.append({'episode':request['episode'],'stopped':(directory/'stopped.json').exists(),
                     'fault_scope_present':scope.exists()})
identity=p.get('identity');qualified=None
if identity:
    if (root/'identities'/(identity['episode']+'.json')).exists() or (root/identity['episode']).exists():
        raise ValueError('Episode already staged or used')
    request,limits=ns['resolve_identity'](identity);qualified={'request':request,'limits':limits}
ntp=subprocess.run(['timedatectl','show','--property=NTPSynchronized','--value'],capture_output=True,timeout=2)
print(json.dumps({'inventory':rows,'qualification':qualified,'helper_sha256':p['helper_sha256'],
                  'ntp_synchronized':ntp.returncode==0 and ntp.stdout.strip()==b'yes',
                  'worker_unix_seconds':time.time(),'read_only':True}))
'''


def pin(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write(path, data):
    path = Path(path)
    temporary = path.with_name(path.name + '.' + str(uuid.uuid4()) + '.tmp')
    temporary.write_text(json.dumps(data, sort_keys=True, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    # Windows scanners/readers can briefly deny rename; never fall back to a partial write.
    for attempt in range(4):
        try:
            temporary.replace(path)
            return
        except PermissionError as exc:
            if getattr(exc, 'winerror', None) != 5 or attempt == 3:
                raise
            time.sleep(0.02 * (attempt + 1))


def checked_pack(path, sha256):
    path = Path(path)
    if pin(path) != sha256:
        raise ValueError('Pack changed')
    pack = json.loads(path.read_text())
    if any(pack['source_sha256'].get(name) != value for name, value in REHEARSED.items()):
        raise ValueError('Rehearsed helper/controller pins required unchanged')
    episode = pack['gate_b']['identity']['episode']
    if str(uuid.UUID(episode)) != episode or episode != pack['run_id']:
        raise ValueError('Run/episode mismatch')
    scenario = ChaosExperiment.model_validate(pack['scenario'])
    validate_lab_cpu_experiment(scenario, backend=BACKEND)
    identity = pack['gate_b']['identity']
    if (scenario.faults[0].cpu_cores != 0.01 or scenario.faults[0].duration != '30s'
            or identity['service'] != scenario.target.name or identity['namespace'] != scenario.target.namespace
            or identity['kind'] != 'cpu' or identity['dose'] != 'low' or identity['duration_seconds'] != 30
            or identity['cpu_limit_cores'] != 0.2 or identity['memory_limit_bytes'] != 134217728
            or pack['gate_b']['node'] != 'k3s-worker2'):
        raise ValueError('Exact approved target, capacity and dose required')
    # Existing helper low profile computes 5% of real capacity, not CPU percentage input.
    if math.floor(0.05 * identity['cpu_limit_cores'] * 100000) / 100000 != scenario.faults[0].cpu_cores:
        raise ValueError('Helper quota does not match absolute dose')
    for name, expected in pack['source_sha256'].items():
        source = (ROOT / name).resolve()
        if not source.is_relative_to(ROOT) or source.is_symlink() or pin(source) != expected:
            raise ValueError('Reviewed source pin changed')
    return pack


class Bridge:
    def __init__(self, pack_path, pack_sha256, directory):
        self.pack_path, self.sha256, self.directory = Path(pack_path), pack_sha256, Path(directory)
        self.pack = checked_pack(pack_path, pack_sha256)
        if self.directory.resolve() != Path(self.pack['run_directory']).resolve():
            raise ValueError('Approval is bound to one run directory')
        state = self.directory / 'state.json'
        if state.exists() and json.loads(state.read_text())['run_id'] != self.pack['run_id']:
            raise ValueError('Run directory belongs to another episode')

    def approve(self, owner, *, now=None):
        now = time.time() if now is None else now
        self.require_preflight(now)
        if not owner.strip() or self.directory.exists():
            raise ValueError('Named owner and unused run directory required')
        self.directory.mkdir(parents=True)
        write(self.directory / 'approval.json', {'run_id': self.pack['run_id'], 'pack_sha256': self.sha256,
              'owner': owner, 'expires_unix': now + 7200, 'scope': 'one CPU fault and recovery; no AI calls'})
        write(self.directory / 'state.json', {'run_id': self.pack['run_id'], 'phase': 'APPROVED'})

    def require_preflight(self, now):
        if 'preflight_directory' not in self.pack:
            return
        result = json.loads((Path(self.pack['preflight_directory']) / 'result.json').read_text())
        if (result.get('passed') is not True or result.get('run_id') != self.pack['run_id']
                or result.get('pack_sha256') != self.sha256
                or not 0 <= now - result['finished_unix'] <= 60):
            raise ValueError('Fresh passing preflight required; maximum age60s')

    def require_observer(self):
        if 'observer_directory' not in self.pack:
            return
        ready = json.loads((Path(self.pack['observer_directory']) / 'ready.json').read_text())
        if (ready.get('phase') != 'OBSERVING' or ready.get('run_id') != self.pack['run_id']
                or ready.get('pack_sha256') != self.sha256
                or not 0 <= time.time() - ready['updated_unix'] <= 5):
            raise ValueError('Fresh live observer heartbeat required')

    def cancelled(self):
        return (self.directory / 'cancel.json').exists()

    def start(self, executor, *, now=None):
        approval = json.loads((self.directory / 'approval.json').read_text())
        now = time.time() if now is None else now
        if (approval['pack_sha256'] != self.sha256 or approval['run_id'] != self.pack['run_id']
                or now >= approval['expires_unix'] or (self.directory / 'started.json').exists()):
            raise ValueError('Approval expired, changed or already consumed')
        self.require_preflight(now)
        self.require_observer()
        checked_pack(self.pack_path, self.sha256)
        with (self.directory / 'started.json').open('x', encoding='utf-8') as stream:
            json.dump({'run_id': self.pack['run_id'], 'approval': approval}, stream)
        def phase(name, **data):
            write(self.directory / 'state.json', {'run_id': self.pack['run_id'], 'phase': name, **data})
        try:
            if self.cancelled():
                phase('CANCELLED_BEFORE_ARM'); return
            phase('ADMISSION')
            executor.prepare(self.pack, self.directory, self.cancelled)
            if self.cancelled():
                phase('CANCELLED_BEFORE_ARM'); return
            checked_pack(self.pack_path, self.sha256)
            if time.time() >= approval['expires_unix']:
                raise ValueError('Approval expired during admission')
            self.require_observer()
            phase('ARMING')
            receipt = executor.run(self.pack, self.directory)
            if receipt.get('episode') != self.pack['run_id']:
                raise ValueError('Controller receipt belongs to another run')
            write(self.directory / 'controller-receipt.json', receipt)
            if not receipt.get('cleanup_confirmed') or not receipt.get('global_lock_released'):
                phase('UNCERTAIN_CLEANUP', receipt=receipt); return
            phase('RECOVERY', receipt=receipt)
            recovery = executor.recover(self.pack, self.directory)
            write(self.directory / 'recovery.json', recovery)
            if not recovery.get('passed'):
                phase('FAILED_RECOVERY', receipt=receipt); return
            phase('HALTED' if self.cancelled() else 'COMPLETE' if receipt.get('completed') else 'ABORTED', receipt=receipt)
        except Exception as exc:
            phase('FAILED_RECONCILE', exception_type=type(exc).__name__)
            raise

    def halt(self, executor):
        # Durable intent is independent of the controller process and is never an unlock.
        self.directory.mkdir(parents=True, exist_ok=True)
        write(self.directory / 'cancel.json', {'run_id': self.pack['run_id'], 'requested_unix': time.time()})
        state_path = self.directory / 'state.json'
        state = json.loads(state_path.read_text()) if state_path.exists() else {'phase': 'NOT_STARTED'}
        if state['phase'] in ('APPROVED', 'CANCELLED_BEFORE_ARM'):
            result = {'stop_requested': True, 'fault_started': False, 'confirmed': True}
        else:
            result = executor.halt(self.pack, self.directory)
        write(self.directory / 'halt-receipt.json', {'run_id': self.pack['run_id'], **result})
        return result


class RehearsedExecutor:
    """Live methods are owner-only; no method is called by offline tests."""
    def __init__(self):
        spec = importlib.util.spec_from_file_location('pinned_first_light', ROOT / 'scripts/run_lab_first_light.py')
        self.first = importlib.util.module_from_spec(spec); spec.loader.exec_module(self.first)
        self.control = self.first.control

    def preflight(self, pack, directory):
        """Remote reads only; local evidence is separate from the approval directory."""
        self.first.validate_pack(pack['gate_b'])
        identity, node = pack['gate_b']['identity'], pack['gate_b']['node']
        intervals = self.control.scrape_intervals()
        write(directory / 'health-and-calm.json', self.first.calm_history(identity, node, intervals))
        lock = self.control.kubectl('get', 'configmap', self.control.LOCK, '-o', 'json')
        write(directory / 'lock.json', lock)
        if lock['data'] != {'phase': 'idle', 'episode': '', 'worker': ''}:
            raise ValueError('Study lock occupied')
        import shlex
        failures = []
        for worker, host in self.control.HOSTS.items():
            try:
                began, monotonic = time.time(), time.monotonic()
                value = self.control.command(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
                    '-o', 'ConnectTimeout=2', 'vagrant@' + host,
                    'sudo -n python3 -I -S -B -c ' + shlex.quote(READ_ONLY_PROBE)],
                    payload={'identity': identity if worker == node else None,
                             'helper_sha256': pack['gate_b']['helper_sha256']}, timeout=8)
                ended, elapsed = time.time(), time.monotonic() - monotonic
                timing = {'roundtrip_seconds': elapsed, 'wall_elapsed_seconds': ended - began,
                          'worker_minus_operator_seconds': value['worker_unix_seconds'] - (began + ended) / 2,
                          'operator_start_unix': began, 'operator_end_unix': ended, 'probe': value}
                timing['checks'] = {'roundtrip': elapsed <= 2,
                    'wall_clock_stable': abs(ended - began - elapsed) <= 0.1,
                    'offset': abs(timing['worker_minus_operator_seconds']) <= 1,
                    'ntp_synchronized': value['ntp_synchronized'],
                    'inventory_clear': all(row['stopped'] and not row['fault_scope_present'] for row in value['inventory'])}
                write(directory / (worker + '-readback.json'), timing)
                if not all(timing['checks'].values()):
                    raise ValueError('Worker clock or clear-state qualification failed')
            except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError) as exc:
                failure = {'worker': worker, 'exception_type': type(exc).__name__}
                failures.append(failure)
                write(directory / (worker + '-failure.json'), failure)
        write(directory / 'workers-summary.json', {'checked_workers': list(self.control.HOSTS),
                                                  'passed': not failures, 'failures': failures})
        if failures:
            raise ValueError('Worker preflight failed; all worker results preserved')

    def prepare(self, pack, directory, cancelled):
        self.first.validate_pack(pack['gate_b'])
        identity, node = pack['gate_b']['identity'], pack['gate_b']['node']
        intervals = self.control.scrape_intervals()
        history = self.first.calm_history(identity, node, intervals)
        write(directory / 'admission-history.json', history)
        if cancelled():
            return
        if not self.control.workers_clear():
            raise ValueError('Prior worker state needs reconciliation')
        lock = self.control.kubectl('get', 'configmap', self.control.LOCK, '-o', 'json')
        if lock['data'] != {'phase': 'idle', 'episode': '', 'worker': ''}:
            raise ValueError('Study lock occupied')
        import shlex
        began = time.time()
        stage = self.control.command(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
             '-o', 'ConnectTimeout=2', 'vagrant@' + self.control.HOSTS[node],
             'sudo -n python3 -I -S -B -c ' + shlex.quote(self.first.STAGE)],
             payload={'identity': identity, 'helper_sha256': pack['gate_b']['helper_sha256']}, timeout=8)
        ended = time.time()
        write(directory / 'node-stage.json', stage)
        write(directory / 'admission-clock.json', {'operator_start_unix': began, 'operator_end_unix': ended,
              'roundtrip_seconds': ended - began,
              'worker_minus_operator_seconds': stage['worker_unix_seconds'] - (began + ended) / 2})
        if ended - began > 2 or abs(stage['worker_unix_seconds'] - (began + ended) / 2) > 1:
            raise ValueError('Clock offset or roundtrip exceeds admission bound')

    def run(self, pack, directory):
        result = self.control.execute(pack['gate_b']['identity'], pack['gate_b']['node'], directory / 'control')
        if result.get('cleanup_confirmed'):
            state = self.control.remote(pack['gate_b']['node'], 'status', '--episode', pack['run_id'])
            write(directory / 'actual-fault-label.json', self.first.labels(pack['gate_b']['identity'], state))
        return result

    def recover(self, pack, directory):
        identity, node = pack['gate_b']['identity'], pack['gate_b']['node']
        intervals = self.control.scrape_intervals()
        baseline = json.loads((directory / 'admission-history.json').read_text())['latest']['target']
        began, observations = time.monotonic(), []
        while True:
            observation = self.control.snapshot(identity, node, intervals)
            self.control.healthy(observation, time.time(), identity, baseline)
            observations.append(observation)
            write(directory / 'recovery-progress.json', {'observations': observations})
            if time.monotonic() - began >= 420:
                break
            time.sleep(12)
        return {'passed': True, 'elapsed_seconds': time.monotonic() - began, 'observations': observations,
                'limitation': '12-second checks do not increase 30-second Prometheus resolution'}

    def halt(self, pack, directory):
        deadline, stop_sent = time.monotonic() + 60, False
        while time.monotonic() < deadline:
            state_path = directory / 'state.json'
            state = json.loads(state_path.read_text()) if state_path.exists() else {'phase': 'UNKNOWN'}
            if state['phase'] == 'CANCELLED_BEFORE_ARM':
                return {'confirmed': True, 'fault_started': False}
            receipt = state.get('receipt', {})
            if receipt.get('cleanup_confirmed') and receipt.get('global_lock_released'):
                return {'confirmed': True, 'cleanup_confirmed': True, 'global_lock_released': True}
            helper = self.control.remote(pack['gate_b']['node'], 'status', '--episode', pack['run_id'])
            if helper.get('started') and not helper.get('stopped') and not stop_sent:
                self.control.remote(pack['gate_b']['node'], 'stop', '--episode', pack['run_id'])
                stop_sent = True
            time.sleep(0.5)
        return {'confirmed': False, 'reconciliation_required': True, 'global_lock_released': False}
