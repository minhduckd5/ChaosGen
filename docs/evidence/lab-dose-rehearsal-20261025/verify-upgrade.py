"""Read-only byte/ownership/archive verification for the approved worker upgrade."""
import importlib.util,json,shlex,sys
from pathlib import Path

run=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('dose_ops',run/'ops.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
installed=sys.argv[1]=='installed'
program=r'''
import hashlib,json,sys
from pathlib import Path
p=json.loads(sys.stdin.buffer.read(65537));root=Path('/var/lib/chaosgen-lab-resource');helper=Path('/opt/chaosgen-lab/lab_resource_guard.py')
old=Path('/var/lib/chaosgen-lab-resource-archive-d4ba4f25-c13b-499d-a3c1-db1dd53e24a7')
old_count=sum(1 for d in old.iterdir() if d.is_dir() and (d/'started.json').exists())
if old_count!=p['old_count']:raise ValueError('Original audit count changed')
arch=Path('/var/lib/chaosgen-lab-resource-archive-c716e4d1-6d13-4bef-b578-f3fdda101f3f')
marker=json.loads((arch/'uninstall.json').read_bytes())
if marker['source_sha256']!='01bdfea5de2d6cbac1b7df620707569954ed75ed5b52daad6b5622ab6cb281dd':raise ValueError('Old archive marker differs')
if p['installed']:
 for v in [helper,helper.parent,root,root/'identities']:
  if v.is_symlink() or v.stat().st_uid!=0 or v.stat().st_mode&0o077:raise ValueError('Ownership/permission drift')
 if hashlib.sha256(helper.read_bytes()).hexdigest()!=p['pin']:raise ValueError('Installed hash drift')
 if any((root/'identities').iterdir()) or any(d.is_dir() and (d/'state.json').exists() for d in root.iterdir()):raise ValueError('Fresh state is not empty')
else:
 if helper.exists() or helper.parent.exists() or root.exists():raise ValueError('Old executable/state remains')
print(json.dumps({'installed':p['installed'],'verified':True,'old_audit_started_episodes':old_count,'old_active_state_archived':True}))
'''
results={}
for node in m.control.HOSTS:
    results[node]=m.control.command(['ssh','-T','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=2',
        'vagrant@'+m.control.HOSTS[node],'sudo -n python3 -I -S -B -c '+shlex.quote(program)],
        payload={'installed':installed,'pin':m.PIN,'old_count':13 if node=='k3s-worker1' else 7},timeout=8)
lock=m.control.kubectl('get','configmap',m.control.LOCK,'-o','json')
before=json.loads((run/'pre-upgrade-admission.json').read_bytes())['lock']
assert lock['metadata']['uid']==before['metadata']['uid']
assert lock['data']=={'phase':'idle','episode':'','worker':''}
m.save(run/('installed-readback.json' if installed else 'uninstalled-readback.json'),{'nodes':results,'original_lock_idle':True})
print(json.dumps(results))
