"""Create only the four approved absent scratch Pods, retaining the original lock."""
import importlib.util,hashlib,json,subprocess,time
from pathlib import Path
run=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('dose_ops',run/'ops.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
c=m.control
data=(m.REPO/'docs/lab-rehearsal-resources-20261024.json').read_bytes()
assert hashlib.sha256(data).hexdigest()=='1bdf202c7d371a36cd06161b058b8b41d687b3b7d2a0922ea446cdbc838b25ac'
before=json.loads((run/'pre-upgrade-admission.json').read_bytes())['lock']
lock=c.kubectl('get','configmap',c.LOCK,'-o','json')
assert lock['metadata']['uid']==before['metadata']['uid'] and lock['data']=={'phase':'idle','episode':'','worker':''}
assert c.workers_clear()
ns=c.kubectl('get','namespace',c.NAMESPACE,'-o','json')
assert ns['metadata']['labels']['pod-security.kubernetes.io/enforce']=='restricted'
policy=c.kubectl('get','networkpolicy','deny-all','-o','json')['spec']
assert policy['podSelector']=={} and set(policy['policyTypes'])=={'Ingress','Egress'}
assert not policy.get('ingress') and not policy.get('egress')
r=subprocess.run(['kubectl','--context','default','-n',c.NAMESPACE,'get','pods','-o','name'],capture_output=True,timeout=4)
assert r.returncode==0 and not r.stdout.strip(),'Unexpected scratch resources; do not overwrite'
selected=[o for o in json.loads(data)['items'] if o['kind']=='Pod']
assert len(selected)==4 and all(o['metadata']['namespace']==c.NAMESPACE for o in selected)
r=subprocess.run(['kubectl','--context','default','create','-f','-','-o','name'],
    input=json.dumps({'apiVersion':'v1','kind':'List','items':selected}).encode(),capture_output=True,timeout=10)
m.save(run/'pod-create.json',{'exit_code':r.returncode,'names':r.stdout.decode().splitlines()})
if r.returncode:raise ValueError('Partial scratch creation; reconcile exact objects')
r=subprocess.run(['kubectl','--context','default','-n',c.NAMESPACE,'wait','--for=condition=Ready','pod','--all','--timeout=45s'],capture_output=True,timeout=50)
assert r.returncode==0,'Scratch readiness failed'
baseline=m.pods();m.save(run/'pod-baseline.json',baseline)
qualified={}
for node in c.HOSTS:
    i=m.identity(node,'cpu',120,baseline)
    qualified[node]=m.node_action(node,'qualify',i,baseline['sentinel-'+node.removeprefix('k3s-')])
    intervals=c.scrape_intervals();h=c.snapshot(i,node,intervals);c.healthy(h,time.time(),i,h['target'])
m.save(run/'qualification.json',qualified)
print(json.dumps({'four_scratch_pods_ready':True,'both_worker_identities_qualified':True,'lock_reused':True,'faults_started':0}))
