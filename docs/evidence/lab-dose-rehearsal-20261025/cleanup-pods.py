"""Remove only recorded scratch Pod UIDs after all safety drills have passed."""
import importlib.util,json,subprocess,time
from pathlib import Path
run=Path(__file__).resolve().parent
s=importlib.util.spec_from_file_location('ops',run/'ops.py');m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
c=m.control
for node in c.HOSTS:
    for dose in ['full','low']:
        candidates=sorted(run.glob(node+'-'+dose+'-attempt-*'))
        assert json.loads((candidates[-1]/'sequence.json').read_bytes())['passed']
assert c.workers_clear()
baseline=json.loads((run/'pod-baseline.json').read_bytes());assert m.pods()==baseline
before=json.loads((run/'pre-upgrade-admission.json').read_bytes())['lock']
lock=c.kubectl('get','configmap',c.LOCK,'-o','json')
assert lock['metadata']['uid']==before['metadata']['uid'] and lock['data']=={'phase':'idle','episode':'','worker':''}
deleted=[]
for name,value in baseline.items():
    path='/api/v1/namespaces/'+c.NAMESPACE+'/pods/'+name
    options={'apiVersion':'v1','kind':'DeleteOptions','preconditions':{'uid':value['uid']},
        'gracePeriodSeconds':5,'propagationPolicy':'Background'}
    receipt=c.command(['kubectl','--context','default','delete','--raw',path,'-f','-'],payload=options,timeout=6)
    assert receipt['metadata']['uid']==value['uid']
    deleted.append({'name':name,'uid':value['uid']})
    m.save(run/'scratch-delete-progress.json',deleted)
until=time.monotonic()+15
while True:
    r=subprocess.run(['kubectl','--context','default','-n',c.NAMESPACE,'get','pods','-o','name'],capture_output=True,timeout=4)
    assert r.returncode==0
    if not r.stdout.strip():break
    assert time.monotonic()<until,'Scratch Pods remain; do not expand deletion scope'
    time.sleep(1)
lock=c.kubectl('get','configmap',c.LOCK,'-o','json')
assert lock['metadata']['uid']==before['metadata']['uid'] and lock['data']=={'phase':'idle','episode':'','worker':''}
assert c.workers_clear()
inventory={node:c.remote(node,'inventory') for node in c.HOSTS}
identity=json.loads((run/'gate-b-identity.json').read_bytes())
intervals=c.scrape_intervals();health=c.snapshot(identity,'k3s-worker2',intervals)
c.healthy(health,time.time(),identity,health['target'])
result={'workers_clear':True,'lock_idle':True,'original_lock_uid':lock['metadata']['uid'],
    'scratch_pods_absent':True,'app_healthy':True,'deleted_exact_uids':deleted,'final_health':health,
    'inventories':inventory,'new_helper_started_episodes':sum(len(v['episodes']) for v in inventory.values()),
    'helper_sha256':m.PIN,'real_service_faults':0}
m.save(run/'scratch-cleanup.json',result)
print(json.dumps({k:result[k] for k in ['workers_clear','lock_idle','scratch_pods_absent','app_healthy','new_helper_started_episodes','real_service_faults']}))
