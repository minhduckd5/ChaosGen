"""Gate A operator commands only; importing or self-checking never connects."""
import base64
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import time
import uuid

REPO=Path(__file__).resolve().parents[2]
RUN=Path(__file__).resolve().parent
PIN='b464e799e235b60953fa52adbb4829ae923a96f6ae0b613eb4876cb85bd14e94'
DOSE='full'
spec=importlib.util.spec_from_file_location('gate_a_control',REPO/'scripts/lab_safety_control.py')
control=importlib.util.module_from_spec(spec);spec.loader.exec_module(control)

SELECTOR='''
def select_init(rows):
    seen=set();found=[]
    for row in rows:
        pid=row['pid'];ticks=row['ticks'];ids=row['namespace_pids']
        if type(pid) is not int or pid<=1 or pid in seen or type(ticks) is not int or ticks<=0:
            raise ValueError('Invalid or duplicate process identity')
        seen.add(pid)
        if not ids or ids[0]!=pid or any(type(v) is not int or v<1 for v in ids):
            raise ValueError('Invalid namespace process identity')
        if len(ids)>1 and ids[-1]==1:found.append(row)
    if len(found)!=1:raise ValueError('Exactly one container namespace init required')
    return found[0]
'''

REMOTE=SELECTOR+r'''
import hashlib,json,os,signal,sys,time
from pathlib import Path
p=json.loads(sys.stdin.buffer.read(65537));h=Path('/opt/chaosgen-lab/lab_resource_guard.py')
src=h.read_bytes()
if hashlib.sha256(src).hexdigest()!=p['pin']:raise ValueError('Helper source drift')
ns={'__name__':'approved_gate_a_operator','__file__':str(h)};exec(compile(src,str(h),'exec'),ns)
ns['secure_root'](ns['STATE']);i=p['identity']
ns['validate_request']({**i,'app_pid':2,'app_start_ticks':1})
if i['namespace']!='chaosgen-lab-rehearsal' or i['service'] not in ns['REHEARSAL']:
    raise ValueError('Scratch targets only')
directory=ns['STATE']/i['episode'];action=p['action']
def container_init(v):
    uid=str(__import__('uuid').UUID(v['uid']))
    if uid!=v['uid'] or not __import__('re').fullmatch('[0-9a-f]{64}',v['cid']):raise ValueError('Invalid sentinel')
    scope=ns['CGROUP']/'kubepods.slice'/'kubepods-burstable.slice'/('kubepods-burstable-pod'+uid.replace('-','_')+'.slice')/('cri-containerd-'+v['cid']+'.scope')
    if scope.resolve()!=scope:raise ValueError('Sentinel alias denied')
    rows=[]
    for value in (scope/'cgroup.procs').read_text().split():
        pid=int(value)
        try:
            ticks=ns['start_ticks'](pid)
            ids=next(x for x in Path('/proc/'+value+'/status').read_text().splitlines() if x.startswith('NSpid:')).split()[1:]
            if ns['start_ticks'](pid)!=ticks:raise ValueError('Sentinel PID changed')
            rows.append({'pid':pid,'ticks':ticks,'namespace_pids':[int(x) for x in ids]})
        except FileNotFoundError:continue
    row=select_init(rows)
    expected=str(scope.relative_to(ns['CGROUP']))
    membership=Path('/proc/'+str(row['pid'])+'/cgroup').read_text().strip().splitlines()
    if '0::/'+expected not in membership or ns['start_ticks'](row['pid'])!=row['ticks']:
        raise ValueError('Sentinel membership/start identity changed')
    return row
def sentinel_identity():return container_init(p['sentinel'])
if action in {'qualify','stage','verify_known','staged_readback'}:
    if action in {'verify_known','staged_readback'}:
        if action=='staged_readback':request=ns['read_json'](ns['STATE']/'identities'/(i['episode']+'.json'))
        else:request=ns['read_json'](directory/'state.json')['request']
        if {k:v for k,v in request.items() if k not in {'app_pid','app_start_ticks'}}!=i:
            raise ValueError('Previously recorded target identity differs')
        limits=ns['preflight'](request)
    else:
        main=container_init({'uid':i['pod_uid'],'cid':i['container_id']})
        request={**i,'app_pid':main['pid'],'app_start_ticks':main['ticks']}
        limits=ns['preflight'](request)
    sentinel=sentinel_identity()
    if action=='stage':
        path=ns['STATE']/'identities'/(i['episode']+'.json')
        if path.exists() or directory.exists():raise ValueError('Episode already exists')
        ns['write_json'](path,request)
    print(json.dumps({'identity':i,'request':request,'limits':limits,'sentinel':sentinel,'staged':action=='stage'}))
elif action=='clock':print(json.dumps({'trigger_monotonic':time.monotonic()}))
elif action=='no_rearm':
    marker=ns['read_json'](directory/'cancelled.json')
    request=ns['read_json'](directory/'state.json')['request']
    if marker['identity']!=i or {k:v for k,v in request.items() if k not in {'app_pid','app_start_ticks'}}!=i:
        raise ValueError('Cancellation identity changed')
    child=Path(request['target_cgroup'])/('chaosgen-fault-'+i['episode'])
    if child.exists():raise ValueError('Fault scope still exists')
    try:ns['run'](ns['STATE'],request)
    except FileExistsError:
        if child.exists():raise ValueError('Old episode recreated a scope')
        print(json.dumps({'old_episode_rearm_denied':True,'scope_absent':True}))
    else:raise ValueError('Cancelled episode rearmed unexpectedly')
elif action in {'stop','supervisor','watcher'}:
    state=ns['read_json'](directory/'state.json')
    if {k:v for k,v in state['request'].items() if k not in {'app_pid','app_start_ticks'}}!=i:
        raise ValueError('Owned episode identity differs')
    trigger=time.monotonic()
    if action=='stop':ns['cleanup'](ns['STATE'],i['episode'],'owner_stop')
    else:
        role={'pid':state['supervisor_pid'],'start_ticks':state['supervisor_start_ticks']} if action=='supervisor' else ns['read_json'](directory/'watch-ready.json')
        fd=os.pidfd_open(role['pid'])
        try:
            if not ns['process_alive'](role['pid'],role['start_ticks']):raise ValueError('Owned process identity changed')
            signal.pidfd_send_signal(fd,signal.SIGKILL)
        finally:os.close(fd)
    print(json.dumps({'trigger_monotonic':trigger,'action':action}))
else:raise ValueError('Unsupported operator action')
'''

def save(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,indent=2,allow_nan=False)+'\n',encoding='utf-8')

def node_action(node,action,identity,sentinel):
    if node not in control.HOSTS:raise ValueError('Worker not allowed')
    program=base64.b64encode(REMOTE.encode()).decode()
    remote='sudo -n python3 -I -S -B -c "import base64;exec(base64.b64decode(\''+program+'\'))"'
    packet={'pin':PIN,'action':action,'identity':identity,'sentinel':sentinel}
    r=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=2',
                      'vagrant@'+control.HOSTS[node],remote],input=json.dumps(packet).encode(),capture_output=True,timeout=6)
    if r.returncode:
        save(RUN/'node-command-failure.json',{'node':node,'action':action,'exit_code':r.returncode,
             'stderr':r.stderr.decode(errors='replace')[-1600:]})
        raise RuntimeError('Bounded node command failed; no retry')
    if len(r.stdout)>65536:raise ValueError('Oversized node response')
    return json.loads(r.stdout)

def pods():
    projection='{range .items[*]}{.metadata.name}{"|"}{.metadata.uid}{"|"}{.spec.nodeName}{"|"}{.status.containerStatuses[0].containerID}{"|"}{.status.containerStatuses[0].ready}{"|"}{.status.containerStatuses[0].restartCount}{"\\n"}{end}'
    r=subprocess.run(['kubectl','--context','default','-n',control.NAMESPACE,'get','pods','-o','jsonpath='+projection],capture_output=True,timeout=4)
    if r.returncode or len(r.stdout)>8192:raise ValueError('Pod metadata unavailable')
    rows={}
    for line in r.stdout.decode().strip().splitlines():
        name,uid,node,cid,ready,restarts=line.split('|')
        if ready!='true' or restarts!='0' or not cid.startswith('containerd://'):raise ValueError('Scratch Pod is not unchanged and ready')
        rows[name]={'uid':uid,'node':node,'cid':cid.removeprefix('containerd://')}
    if set(rows)!={'rehearsal-worker1','rehearsal-worker2','sentinel-worker1','sentinel-worker2'}:raise ValueError('Scratch set changed')
    return rows

def identity(node,kind,duration,baseline):
    suffix=node.removeprefix('k3s-');v=baseline['rehearsal-'+suffix]
    if v['node']!=node:raise ValueError('Scratch node differs')
    return {'namespace':control.NAMESPACE,'service':'rehearsal-'+suffix,'pod_uid':v['uid'],'container_id':v['cid'],
            'scope':'pod','target_cgroup':'/sys/fs/cgroup/kubepods.slice/kubepods-burstable.slice/kubepods-burstable-pod'+v['uid'].replace('-','_')+'.slice',
            'cpu_limit_cores':.2,'memory_limit_bytes':128*2**20,'kind':kind,'duration_seconds':duration,'episode':str(uuid.uuid4()),'dose':DOSE}

def stage(node,kind,duration):
    baseline=json.loads((RUN/'pod-baseline.json').read_bytes())
    if pods()!=baseline:raise ValueError('Scratch identity changed')
    i=identity(node,kind,duration,baseline);sentinel=baseline['sentinel-'+node.removeprefix('k3s-')]
    out=node_action(node,'stage',i,sentinel)
    save(RUN/'identities'/(i['episode']+'.json'),i)
    save(RUN/(i['episode']+'-stage.json'),out)
    return i,out

def bind_scratch_request(node,i,staged):
    # Scratch probes add processes; reuse the helper's explicit-request API.
    if node not in control.HOSTS or i.get('namespace')!=control.NAMESPACE or i.get('service') not in control.REHEARSAL:
        raise ValueError('Explicit-request harness is restricted to scratch Pods')
    request=staged['request']
    if {k:v for k,v in request.items() if k not in {'app_pid','app_start_ticks'}}!=i:
        raise ValueError('Staged scratch request differs')
    path=control.IDENTITIES+i['episode']+'.json'
    sentinel=json.loads((RUN/'pod-baseline.json').read_bytes())['sentinel-'+node.removeprefix('k3s-')]
    original_remote,original_args=control.remote,control.ssh_args
    def args(worker,*arguments):
        if worker==node and arguments==('run','--identity',path):
            return original_args(worker,'run','--request',path)
        return original_args(worker,*arguments)
    def remote(worker,action,*arguments):
        if worker==node and action=='preflight' and arguments==('--identity',path):
            actual=node_action(node,'staged_readback',i,sentinel)
            if actual['request']!=request:raise ValueError('Staged request changed before arm')
            limits=original_remote(worker,'preflight','--request',path)
            return {'request':request,'limits':limits}
        return original_remote(worker,action,*arguments)
    control.remote,control.ssh_args=remote,args
    return original_remote,original_args

def verify_case(node,case,i,staged,result,out,reason,trigger=None):
    if not result['cleanup_confirmed'] or not result['global_lock_released']:
        raise ValueError('Cleanup/lock proof failed; stop all later cases')
    if result['completed'] != (case in {'cpu_expiry','memory_expiry'}):
        raise ValueError('Unexpected controller completion state')
    state=control.remote(node,'status','--episode',i['episode']);stopped=state['stopped']
    if not stopped or stopped['reason']!=reason or stopped['owned_workers_remaining']:
        raise ValueError('Unexpected node removal reason')
    from datetime import datetime,timezone
    start=state['started_info']
    onset=datetime.fromisoformat(start['onset_utc']);removed=datetime.fromisoformat(stopped['removed_utc'])
    if onset.utcoffset()!=timezone.utc.utcoffset(onset) or removed.utcoffset()!=timezone.utc.utcoffset(removed):
        raise ValueError('UTC label offset differs')
    mono=stopped['removed_monotonic']-start['onset_monotonic']
    if mono<0 or abs((removed-onset).total_seconds()-mono)>1:raise ValueError('UTC/monotonic label disagreement')
    save(out/'utc-label-proof.json',{'onset_utc':start['onset_utc'],'removed_utc':stopped['removed_utc'],
         'monotonic_duration_seconds':mono,'wall_duration_seconds':(removed-onset).total_seconds()})
    metrics=stopped['kernel_metrics'];limits=state['state']['limits']
    if metrics['cpu.max']!=('1000 100000' if i['dose']=='low' else '5000 100000') or int(metrics['memory.peak'])>limits['memory_budget_bytes']:
        raise ValueError('Actual cap verification failed')
    if not 0<=limits["memory_budget_bytes"]-int(metrics["memory.max"])<4096:raise ValueError("Kernel memory cap differs from page-rounded budget")
    if i["kind"]=="memory" and int(metrics["memory.peak"])<limits["payload_bytes"]//4096*4096:raise ValueError("Memory payload was not resident")
    events=dict(line.split() for line in metrics['memory.events'].splitlines())
    if int(events['oom_kill'])!=0:raise ValueError('Unexpected fault-worker OOM kill')
    elapsed=stopped['removed_monotonic']-state['state']['prepared_monotonic']
    if elapsed>i['duration_seconds']+5:raise ValueError('Node expiry bound exceeded')
    reaction=None if trigger is None else stopped['removed_monotonic']-trigger
    if reaction is not None and not 0<=reaction<=30:raise ValueError('Abort removal exceeded30s')
    control.remote(node,'stop','--episode',i['episode'])
    if control.remote(node,'status','--episode',i['episode'])['stopped']!=stopped:
        raise ValueError('Repeated cleanup changed immutable receipt')
    baseline=json.loads((RUN/'pod-baseline.json').read_bytes())
    if pods()!=baseline:raise ValueError('Scratch Pod identity/readiness/restarts changed')
    current=node_action(node,'verify_known',i,baseline['sentinel-'+node.removeprefix('k3s-')])
    if (current['sentinel']!=staged['sentinel'] or
        current['request']['app_pid']!=staged['request']['app_pid'] or
        current['request']['app_start_ticks']!=staged['request']['app_start_ticks']):
        raise ValueError('Target/sentinel process identity changed')
    intervals=control.scrape_intervals();health=control.snapshot(i,node,intervals)
    control.healthy(health,time.time(),i,health['target'])
    if not control.workers_clear():raise ValueError('Worker inventory not clear')
    value={'case':case,'dose':i['dose'],'worker':node,'episode':i['episode'],'passed':True,'reason':reason,
           'elapsed_seconds':elapsed,'reaction_seconds':reaction,'kernel_metrics':metrics,
           'sentinel_and_target_unchanged':True,'repeat_cleanup_safe':True,'post_health':health}
    save(out/'verification.json',value)
    return value

def run_case(node,case):
    if case=='controller_loss':return run_controller_loss(node)
    if case not in {'cpu_expiry','memory_expiry','owner_stop','supervisor_loss','watchdog_loss','stale_monitor'}:
        raise ValueError('Unapproved case')
    kind='memory' if case=='memory_expiry' else 'cpu'
    i,staged=stage(node,kind,5 if kind=='memory' else 120)
    out=RUN/(node+'-'+case);out.mkdir(exist_ok=False);save(out/'staged.json',staged)
    originals=bind_scratch_request(node,i,staged)
    old_remote,old_snapshot=control.remote,control.snapshot
    trigger=None;injected=False
    baseline=json.loads((RUN/'pod-baseline.json').read_bytes())
    sentinel=baseline['sentinel-'+node.removeprefix('k3s-')]
    def remote(worker,action,*args):
        nonlocal trigger,injected
        response=old_remote(worker,action,*args)
        if action=='status' and response['started'] and not response['stopped'] and not injected:
            intervention={'owner_stop':'stop','supervisor_loss':'supervisor','watchdog_loss':'watcher'}.get(case)
            if intervention:
                trigger=node_action(node,intervention,i,sentinel)['trigger_monotonic'];injected=True
                save(out/'intervention.json',{'case':case,'trigger_monotonic':trigger,'separate_ssh_transport':True})
        return response
    snapshots=0
    def snapshot(*args):
        nonlocal snapshots,trigger,injected
        response=old_snapshot(*args);snapshots+=1
        if case=='stale_monitor' and snapshots>1 and not injected:
            trigger=node_action(node,'clock',i,sentinel)['trigger_monotonic']
            response['signals']['count_clock']=response['collected_at']-2*response['scrape_intervals']['otel-collector']-1
            injected=True;save(out/'intervention.json',{'synthetic_stale_observation':True,'prometheus_mutated':False,'trigger_monotonic':trigger})
        return response
    control.remote,control.snapshot=remote,snapshot
    try:
        result=control.execute(i,node,out/'control');save(out/'controller-result.json',result)
    finally:
        control.remote,control.ssh_args=originals
        control.snapshot=old_snapshot
    if case not in {'cpu_expiry','memory_expiry'} and not injected:
        raise ValueError('Intended intervention not executed')
    expected={'cpu_expiry':'duration_expired','memory_expiry':'duration_expired','owner_stop':'owner_stop',
              'supervisor_loss':'supervisor_lost','watchdog_loss':'watchdog_lost','stale_monitor':'owner_stop'}[case]
    if case=='stale_monitor' and 'Stale source clock' not in result.get('abort_reason',''):
        raise ValueError('Expected stale-source decision not observed')
    return verify_case(node,case,i,staged,result,out,expected,trigger)

def run_controller_loss(node):
    i,staged=stage(node,'cpu',120);out=RUN/(node+'-controller_loss')
    out.mkdir(exist_ok=False);save(out/'staged.json',staged)
    identity_path=RUN/'identities'/(i['episode']+'.json')
    baseline=json.loads((RUN/'pod-baseline.json').read_bytes())
    sentinel=baseline['sentinel-'+node.removeprefix('k3s-')]
    child_log=(out/'terminated-controller-output.txt').open('wb')
    process=subprocess.Popen([sys.executable,'-I','-S','-B',str(Path(__file__).resolve()),
        '--scratch-controller',node,str(identity_path),str(out/'staged.json'),str(out/'control')],
        stdin=subprocess.DEVNULL,stdout=child_log,stderr=child_log)
    child_log.close()
    until=time.monotonic()+12
    while not (out/'control/health.jsonl').exists():
        if process.poll() is not None:raise ValueError('Controller ended before loss drill; inspect receipt')
        if time.monotonic()>=until:raise ValueError('Controller failed to establish heartbeat; stop')
        time.sleep(.1)
    held=control.kubectl('get','configmap',control.LOCK,'-o','json')
    if held['data']!={'phase':'active','episode':i['episode'],'worker':node}:
        raise ValueError('Owned controller lock inconsistent')
    trigger=node_action(node,'clock',i,sentinel)['trigger_monotonic']
    process.kill();process.wait(timeout=3)
    save(out/'intervention.json',{'owned_local_controller_pid':process.pid,'controller_terminated':True,
         'heartbeat_transport_stopped':True,'node_watchdog_not_killed':True,'trigger_monotonic':trigger})
    until=time.monotonic()+30
    while True:
        state=control.remote(node,'status','--episode',i['episode'])
        if state['stopped']:break
        if time.monotonic()>=until:
            control.remote(node,'stop','--episode',i['episode'])
            raise ValueError('SAFETY FAILURE: controller loss did not remove load within30s')
        intervals=control.scrape_intervals();health=control.snapshot(i,node,intervals)
        try:control.healthy(health,time.time(),i,health['target'])
        except Exception:
            control.remote(node,'stop','--episode',i['episode'])
            raise
        time.sleep(.3)
    if state['stopped']['reason']!='lease_expired_or_unhealthy':
        raise ValueError('Unexpected controller-loss removal reason')
    save(out/'target-readback-before-reconcile.json',
         control.verify_recorded_target(node,i,state['state']['request']))
    current=control.kubectl('get','configmap',control.LOCK,'-o','json')
    if current['data']!=held['data'] or current['metadata']['uid']!=held['metadata']['uid'] or current['metadata']['resourceVersion']!=held['metadata']['resourceVersion']:
        raise ValueError('SAFETY FAILURE: abandoned lock changed')
    try:control.claim(str(uuid.uuid4()),next(x for x in control.HOSTS if x!=node))
    except ValueError as exc:
        if 'occupied or unreconciled' not in str(exc):raise
    else:raise ValueError('SAFETY FAILURE: another worker acquired abandoned lock')
    save(out/'held-lock.json',current)
    spec=importlib.util.spec_from_file_location('gate_a_maintenance',REPO/'scripts/lab_guard_maintenance.py')
    maintenance=importlib.util.module_from_spec(spec);spec.loader.exec_module(maintenance)
    reconciled=maintenance.reconcile(i,node,PIN,out/'reconcile')
    if not reconciled['global_lock_released']:raise ValueError('Lock reconciliation failed')
    barrier=node_action(node,'no_rearm',i,sentinel)
    if not barrier['old_episode_rearm_denied']:raise ValueError('Old episode cancellation failed')
    save(out/'old-rearm-denial.json',barrier)
    result={'completed':False,'cleanup_confirmed':True,'global_lock_released':True,
            'controller_was_deliberately_killed':True}
    value=verify_case(node,'controller_loss',i,staged,result,out,'lease_expired_or_unhealthy',trigger)
    value.update({'lock_stayed_occupied':True,'other_worker_claim_denied':True,
                  'explicit_reconciliation_passed':True,'old_episode_rearm_denied':True,
                  'subsequent_fresh_episode_required':True})
    save(out/'verification.json',value)
    return value

def selfcheck():
    global RUN,node_action
    n={};exec(SELECTOR,n);choose=n['select_init']
    main={'pid':111,'ticks':500,'namespace_pids':[111,1]}
    probes=[{'pid':222,'ticks':600,'namespace_pids':[222,219]},{'pid':333,'ticks':700,'namespace_pids':[333,225]}]
    assert choose(probes+[main])==main
    denied=0
    for rows in [probes,[],[main,{'pid':444,'ticks':800,'namespace_pids':[444,1]}],[main,main],
                 [{'pid':111,'ticks':0,'namespace_pids':[111,1]}],[{'pid':111,'ticks':1,'namespace_pids':[112,1]}]]:
        try:choose(rows)
        except ValueError:denied+=1
        else:raise AssertionError('Ambiguous identity admitted')
    assert denied==6
    compile(REMOTE,'<approved-gate-a-node-operations>','exec')
    original_run,original_action,original_remote,original_args=RUN,node_action,control.remote,control.ssh_args
    class Fixture:
        def __truediv__(self,key):assert key=='pod-baseline.json';return self
        def read_bytes(self):return b'{"sentinel-worker1": {"uid":"fixture","cid":"fixture"}}'
    i={'namespace':control.NAMESPACE,'service':'rehearsal-worker1','episode':str(uuid.uuid4())}
    request={**i,'app_pid':123,'app_start_ticks':456};calls=[]
    try:
        RUN=Fixture()
        node_action=lambda *a:{'request':request}
        control.remote=lambda *a:calls.append(a) or {'limits_fixture':True}
        control.ssh_args=lambda *a:a
        originals=bind_scratch_request('k3s-worker1',i,{'request':request})
        path=control.IDENTITIES+i['episode']+'.json'
        assert control.remote('k3s-worker1','preflight','--identity',path)['request']==request
        assert calls[-1]==('k3s-worker1','preflight','--request',path)
        assert control.ssh_args('k3s-worker1','run','--identity',path)==('k3s-worker1','run','--request',path)
        assert control.ssh_args('k3s-worker2','run','--identity',path)==('k3s-worker2','run','--identity',path)
        control.remote,control.ssh_args=originals
        for changed in [{**i,'service':'shippingservice'},{**i,'namespace':'default'}]:
            try:bind_scratch_request('k3s-worker1',changed,{'request':{**request,**changed}})
            except ValueError:pass
            else:raise AssertionError('Real or wrong-namespace binding allowed')
    finally:
        RUN,node_action,control.remote,control.ssh_args=original_run,original_action,original_remote,original_args
    return {'synthetic_selector_checks':7,'scratch_binding_checks':5,'node_code_compiles':True,
            'network_accessed':False,'installed_helper_changed':False,'real_resolver_unchanged':True}

if __name__=='__main__':
    if len(sys.argv)>1:
        if len(sys.argv)!=6 or sys.argv[1]!='--scratch-controller':raise SystemExit('Explicit scratch controller arguments required')
        node=sys.argv[2];identity_path,stage_path,output=[Path(v).resolve() for v in sys.argv[3:]]
        if any(not p.is_relative_to(RUN) for p in [identity_path,stage_path,output]):raise SystemExit('Scratch paths only')
        RUN=identity_path.parent.parent
        i=json.loads(identity_path.read_bytes());staged=json.loads(stage_path.read_bytes())
        originals=bind_scratch_request(node,i,staged)
        try:result=control.execute(i,node,output)
        finally:control.remote,control.ssh_args=originals
        print(json.dumps(result));raise SystemExit(0 if result['completed'] and result['cleanup_confirmed'] and result['global_lock_released'] else 2)
    print(json.dumps(selfcheck()))
