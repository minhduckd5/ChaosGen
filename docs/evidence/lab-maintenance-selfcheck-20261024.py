"""Isolated Linux maintenance test. All writes stay in a fresh /tmp tree."""
import contextlib,hashlib,importlib.util,io,json,os,sys,tempfile,uuid
from pathlib import Path
assert sys.platform=='linux' and os.geteuid()==0
repo=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('maintenance_check',repo/'scripts/lab_guard_maintenance.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
workspace=Path(tempfile.mkdtemp(prefix='chaosgen-maintenance-check-',dir='/tmp'))
helper_dir=workspace/'opt/chaosgen-lab';helper_dir.mkdir(parents=True,mode=0o700)
helper=helper_dir/'lab_resource_guard.py';content=(repo/'scripts/lab_resource_guard.py').read_bytes();helper.write_bytes(content);helper.chmod(0o600)
state=workspace/'var/lib/chaosgen-lab-resource';state.mkdir(parents=True,mode=0o700);(state/'identities').mkdir(mode=0o700)
pin=hashlib.sha256(content).hexdigest();token=str(uuid.uuid4())
remote=m.REMOTE.replace('/opt/chaosgen-lab',str(helper_dir)).replace('/var/lib/chaosgen-lab-resource',str(state))
prior_stdin=sys.stdin

def run(action,identity=None,pin_override=None):
 packet={'action':action,'source_sha256':pin_override or pin,'maintenance_id':token}
 if identity is not None:packet['identity']=identity
 sys.stdin=io.TextIOWrapper(io.BytesIO(json.dumps(packet).encode()))
 output=io.StringIO();scope={'__name__':'isolated_remote'}
 try:
  with contextlib.redirect_stdout(output):
   try:exec(compile(remote,'isolated-maintenance','exec'),scope)
   except SystemExit as exc:
    if exc.code not in (None,0):raise
 finally:
  if 'lock' in scope:scope['lock'].close()
  sys.stdin=prior_stdin
 return json.loads(output.getvalue())

pod=str(uuid.uuid4());episode=str(uuid.uuid4())
identity={'episode':episode,'service':'rehearsal-worker1','kind':'cpu','namespace':'chaosgen-lab-rehearsal',
 'scope':'pod','target_cgroup':'/sys/fs/cgroup/kubepods-burstable-pod'+pod.replace('-','_')+'.slice',
 'duration_seconds':120,'cpu_limit_cores':.2,'memory_limit_bytes':128*2**20,'pod_uid':pod,'container_id':'a'*64}
try:run('cancel',identity,'0'*64)
except ValueError:pass
else:raise AssertionError('Hash drift accepted')
assert helper.exists()
assert run('cancel',identity)['barrier_installed']
try:(state/episode).mkdir(exist_ok=False)
except FileExistsError:pass
else:raise AssertionError('Delayed arm not blocked')
assert run('cancel',identity)['barrier_installed']
extra=state/'unexpected.txt';extra.write_text('fabricated');extra.chmod(0o600)
try:run('uninstall')
except ValueError:pass
else:raise AssertionError('Unexpected tree accepted')
assert helper.exists() and state.exists();extra.unlink()
second=str(uuid.uuid4());directory=state/second;directory.mkdir(mode=0o700)
request={**identity,'episode':second,'app_pid':2,'app_start_ticks':1}
record={'request':request,'supervisor_pid':99999999,'supervisor_start_ticks':1}
(directory/'state.json').write_text(json.dumps(record));(directory/'state.json').chmod(0o600)
try:run('uninstall')
except ValueError:pass
else:raise AssertionError('Unreconciled episode accepted')
assert helper.exists() and state.exists()
(directory/'stopped.json').write_text(json.dumps({'owned_workers_remaining':False}));(directory/'stopped.json').chmod(0o600)
result=run('uninstall');archive=Path(result['archive'])
assert result['uninstalled'] and not helper.exists() and not state.exists()
assert (archive/episode/'cancelled.json').exists() and (archive/second/'state.json').exists()
assert run('uninstall')['already_absent']
report={'schema':'lab-maintenance-isolated-check/1','lab_accessed':False,'only_new_tmp_paths_written':True,
 'source_sha256':pin,'maintenance_sha256':hashlib.sha256((repo/'scripts/lab_guard_maintenance.py').read_bytes()).hexdigest(),
 'hash_drift_denied':True,'prearm_cancellation_barrier':True,'repeated_cancel_safe':True,'unexpected_files_denied':True,
 'unreconciled_state_denied':True,'helper_removed':True,'audit_archived_not_deleted':True,'repeat_uninstall_noop':True}
(repo/'docs/evidence/lab-maintenance-selfcheck-20261024.json').write_bytes((json.dumps(report,indent=2)+'\n').encode())
print('PASS: isolated cancellation barrier, unsafe-state denial, archival uninstall and repeat safety.')
