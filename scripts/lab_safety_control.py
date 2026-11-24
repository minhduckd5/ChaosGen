"""Owner-run serial episode control. Never invoked automatically by Analyze.

Requires an approved installed helper and a precreated scratch-namespace lock.
No lock expiry/takeover: uncertain cleanup blocks both workers until reconciled.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import shlex
import subprocess
import time
import urllib.parse
import urllib.request
import uuid

HOSTS={'k3s-worker1':'10.50.1.211','k3s-worker2':'10.50.1.212'}
PLACED_CPU_PROFILES={'adservice':('k3s-worker1',.3,300), 'checkoutservice':('k3s-worker2',.2,128),
                     'currencyservice':('k3s-worker2',.5,192), 'frontend':('k3s-worker2',.4,128),
                     'loadgenerator':('k3s-worker1',.5,704)}
MEMORY_CHAIN_PROFILES={name:PLACED_CPU_PROFILES[name] for name in ('adservice','checkoutservice','currencyservice')}
MEMORY_CHAIN_PROFILES['emailservice']=('k3s-worker2',.2,128)
SERVICES={'recommendationservice','productcatalogservice','paymentservice','shippingservice','emailservice','cartservice','redis-cart'} | set(PLACED_CPU_PROFILES)
REHEARSAL={'rehearsal-worker1','rehearsal-worker2'}
NAMESPACE='chaosgen-lab-rehearsal'
LOCK='lab-resource-global'
HELPER='/opt/chaosgen-lab/lab_resource_guard.py'
IDENTITIES='/var/lib/chaosgen-lab-resource/identities/'
PROMETHEUS='http://10.50.1.220:9090'
SOURCES={'otel-collector':'otel-collector:8889','kube-state-metrics':'10.50.1.210:30081'}
HEALTH_SERVICES=('adservice','cartservice','checkoutservice','currencyservice','emailservice','frontend',
                 'paymentservice','productcatalogservice','recommendationservice','redis-cart','shippingservice','loadgenerator')
FRONTEND_PROBES=('http://10.50.1.210:30080/','http://10.50.1.211:30080/','http://10.50.1.212:30080/')
FRONTEND_PROBE_SIGNALS={'probe_success','probe_status','probe_success_count','probe_status_count','probe_clock'}


def verify_frontend_probes(signals,now):
    if (not FRONTEND_PROBE_SIGNALS<=set(signals)
            or signals['probe_success']!=1 or signals['probe_status']!=1
            or signals['probe_success_count']!=len(FRONTEND_PROBES)
            or signals['probe_status_count']!=len(FRONTEND_PROBES)
            or not 0<=now-signals['probe_clock']<=60):
        raise ValueError('Independent storefront probe failed, missing, or stale')


def safety_window_seconds(intervals):
    if set(intervals)!=set(SOURCES) or any(not math.isfinite(v) or not 0<v<=30 for v in intervals.values()):
        raise ValueError('Unsupported scrape intervals; maximum30s required')
    return math.ceil(4*intervals['otel-collector'])


def healthy(snapshot,now,identity,baseline):
    """Finite, fresh, complete support only; detector scores are never an input."""
    required={'p95','errors','traffic','count_clock','bucket_clock','kube_clock','ready','ready_count',
              'count_support','bucket_support'}
    if identity.get('service')=='frontend':
        required.update(FRONTEND_PROBE_SIGNALS)
    signals=snapshot['signals']
    if set(signals)!=required or any(not math.isfinite(v) for v in signals.values()):
        raise ValueError('Missing/nonfinite health support')
    if not 0<=now-snapshot['collected_at']<=10:raise ValueError('Health snapshot expired')
    if identity.get('service')=='frontend':
        verify_frontend_probes(signals,now)
    intervals=snapshot['scrape_intervals']
    safety_window_seconds(intervals)
    if signals['count_support']<2 or signals['bucket_support']<2:
        raise ValueError('Insufficient per-series rate support')
    for signal,job in [('count_clock','otel-collector'),('bucket_clock','otel-collector'),('kube_clock','kube-state-metrics')]:
        if not 0<=now-signals[signal]<=2*intervals[job]:raise ValueError('Stale source clock')
    if (not 0<=signals['p95']<1 or not 0<=signals['errors']<.01 or signals['traffic']<=0
            or signals['ready']!=1 or signals['ready_count']!=12):
        raise ValueError('Frontend/traffic/readiness safety threshold failed')
    target=snapshot['target']
    if set(target)!={'uid','container_id','ready','restarts','oom'}:raise ValueError('Target shape mismatch')
    if (target['uid']!=identity['pod_uid'] or target['container_id']!=identity['container_id']
            or target['ready'] is not True or target['restarts']!=baseline['restarts'] or target['oom']):
        raise ValueError('Target identity/restart/OOM/readiness changed')
    return True


def command(args,*,payload=None,timeout=4):
    result=subprocess.run(args,input=None if payload is None else json.dumps(payload).encode(),
                          capture_output=True,timeout=timeout)
    if result.returncode:raise RuntimeError('Control command failed; no automatic retry')
    if len(result.stdout)>1024*1024:raise ValueError('Control response exceeds budget')
    return json.loads(result.stdout) if result.stdout.strip() else None


def kubectl(*args,payload=None):
    return command(['kubectl','--context','default','--namespace',NAMESPACE,*args],payload=payload)


def claim(episode,node):
    lock=kubectl('get','configmap',LOCK,'-o','json')
    if lock.get('data')!={'phase':'idle','episode':'','worker':''}:
        raise ValueError('Global study lock is occupied or unreconciled')
    lock['data']={'phase':'active','episode':episode,'worker':node}
    # replace retains resourceVersion: concurrent controllers cannot both win.
    return kubectl('replace','-f','-','-o','json',payload=lock)


def release(held,*,all_workers_clear):
    if not all_workers_clear:raise ValueError('Keep global lock: cleanup is uncertain')
    current=kubectl('get','configmap',LOCK,'-o','json')
    if (current['metadata']['uid']!=held['metadata']['uid'] or current['data']!=held['data']
            or current['metadata']['resourceVersion']!=held['metadata']['resourceVersion']):
        raise ValueError('Global lock identity changed; do not release')
    current['data']={'phase':'idle','episode':'','worker':''}
    kubectl('replace','-f','-','-o','json',payload=current)


def ssh_args(node,*arguments):
    if node not in HOSTS:raise ValueError('Worker not allowed')
    remote='sudo -n python3 -I -S -B '+shlex.quote(HELPER)+' '+shlex.join(arguments)
    return ['ssh','-T','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=2',
            'vagrant@'+HOSTS[node],remote]


def remote(node,*arguments):return command(ssh_args(node,*arguments))


RECORDED_TARGET_READBACK=r'''
import hashlib,json,os,sys,uuid
from pathlib import Path
p=json.loads(sys.stdin.buffer.read(65537));request=p['request'];episode=request['episode']
if str(uuid.UUID(episode))!=episode:raise ValueError('Invalid recorded episode')
helper=Path('/opt/chaosgen-lab/lab_resource_guard.py')
if helper.is_symlink() or helper.stat().st_uid!=0 or helper.stat().st_mode&0o077:raise ValueError('Helper ownership changed')
source=helper.read_bytes()
if hashlib.sha256(source).hexdigest()!=p['source_sha256']:raise ValueError('Helper source changed')
ns={'__name__':'recorded_target_readback','__file__':str(helper)};exec(compile(source,str(helper),'exec'),ns)
for directory in (ns['STATE'],ns['STATE']/episode):
    if directory.is_symlink() or directory.resolve()!=directory or directory.stat().st_uid!=0 or directory.stat().st_mode&0o077:
        raise ValueError('Episode directory ownership changed')
def read_only(event,args):
    if event=='open' and ((isinstance(args[1],str) and any(c in args[1] for c in 'wax+')) or
       (isinstance(args[2],int) and args[2]&(os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_TRUNC|os.O_APPEND))):
        raise PermissionError('Post-removal readback is read-only')
    if event in {'os.fork','subprocess.Popen','socket.__new__','os.system'}:raise PermissionError('Post-removal readback is read-only')
sys.addaudithook(read_only)
directory=ns['STATE']/episode
if ns['read_json'](directory/'state.json')['request']!=request:raise ValueError('Recorded request changed')
if not (directory/'stopped.json').exists():raise ValueError('Removal not recorded')
limits=ns['preflight'](request)
print(json.dumps({'target_identity_unchanged':True,'app_pid':request['app_pid'],
                  'app_start_ticks':request['app_start_ticks'],'limits':limits}))
'''


def verify_recorded_target(node,identity,request):
    """Verify the original PID/start identity after removal; never rediscover it."""
    if {k:v for k,v in request.items() if k not in {'app_pid','app_start_ticks'}}!=identity:
        raise ValueError('Recorded target differs from selected identity')
    if node not in HOSTS:raise ValueError('Worker not allowed')
    pin=hashlib.sha256(Path(__file__).with_name('lab_resource_guard.py').read_bytes()).hexdigest()
    remote_command='sudo -n python3 -I -S -B -c '+shlex.quote(RECORDED_TARGET_READBACK)
    result=command(['ssh','-T','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=2',
                    'vagrant@'+HOSTS[node],remote_command],payload={'request':request,'source_sha256':pin},timeout=4)
    if (result.get('target_identity_unchanged') is not True or result.get('app_pid')!=request['app_pid']
            or result.get('app_start_ticks')!=request['app_start_ticks']):
        raise ValueError('Recorded PID/start verification failed')
    return result


def workers_clear():
    for node in HOSTS:
        rows=remote(node,'inventory')['episodes']
        if any(not row['stopped'] or row['fault_scope_present'] for row in rows):return False
    return True


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None


def get_json(path,params=None):
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    suffix='?'+urllib.parse.urlencode(params) if params else ''
    with opener.open(PROMETHEUS+path+suffix,timeout=2) as response:data=response.read(1024*1024+1)
    if len(data)>1024*1024:raise ValueError('Numeric response exceeds budget')
    return json.loads(data)


def scrape_intervals():
    body=get_json('/api/v1/targets',{'state':'active'})
    if body.get('status')!='success':raise ValueError('Target metadata unavailable')
    result={}
    for target in body['data']['activeTargets']:
        job=target['labels'].get('job')
        if job not in SOURCES or target['labels'].get('instance')!=SOURCES[job]:continue
        if target.get('health')!='up':raise ValueError('Bound scrape target is not healthy')
        value=target['scrapeInterval']
        if not value.endswith('s'):raise ValueError('Unsupported scrape interval unit')
        seconds=float(value[:-1])
        if job in result or not math.isfinite(seconds):raise ValueError('Ambiguous scrape job')
        result[job]=seconds
    if set(result)!=set(SOURCES):raise ValueError('Bound scrape target missing')
    return result


def health_query(intervals, *, check_frontend_probes=False):
    window=str(safety_window_seconds(intervals))+'s'
    frontend='job="otel-collector",instance="'+SOURCES['otel-collector']+'",service_namespace="default",service_name="frontend"'
    count='http_server_request_duration_seconds_count{'+frontend+'}'
    buckets='http_server_request_duration_seconds_bucket{'+frontend+'}'
    services='|'.join(HEALTH_SERVICES)
    ready='kube_pod_container_status_ready{namespace="default",pod=~"('+services+')-.+",job="kube-state-metrics",instance="'+SOURCES['kube-state-metrics']+'"}'
    # A zero 5xx numerator is legitimate only when the complete count support is fresh.
    expressions={
        'p95':'histogram_quantile(0.95,sum by(le)(rate('+buckets+'['+window+'])))',
        'errors':'(sum(rate(http_server_request_duration_seconds_count{'+frontend+',http_response_status_code=~"5.."}['+window+'])) or vector(0))/sum(rate('+count+'['+window+']))',
        'traffic':'sum(rate('+count+'['+window+']))',
        'count_support':'min(count_over_time('+count+'['+window+']))',
        'bucket_support':'min(count_over_time('+buckets+'['+window+']))',
        'count_clock':'min(timestamp('+count+'))','bucket_clock':'min(timestamp('+buckets+'))',
        'kube_clock':'min(timestamp('+ready+'))','ready':'min('+ready+')','ready_count':'count('+ready+')'}
    if check_frontend_probes:
        instance_pattern='|'.join(target.replace('.','[.]') for target in FRONTEND_PROBES)
        selector='{job="blackbox-frontend",instance=~"'+instance_pattern+'"}'
        success='probe_success'+selector
        status='probe_http_status_code'+selector
        for signal,metric,expected in (
                ('probe_success',success,1),('probe_status',status,200)):
            expressions[signal+'_count']=f'count(count by(instance) ({metric}))'
            expressions[signal]=f'min({metric} == bool {expected})'
        expressions['probe_clock']=f'min(min(timestamp({success})) or label_replace(min(timestamp({status})),"source","status","",".*"))'
    return ' or '.join('label_replace(('+expr+'),"signal","'+key+'","",".*")' for key,expr in expressions.items())


def snapshot(identity,node,intervals):
    query=health_query(intervals,check_frontend_probes=identity.get('service')=='frontend')
    now=time.time()
    body=get_json('/api/v1/query',{'query':query,'time':now,'timeout':'1s'})
    if body.get('status')!='success' or body.get('warnings') or body['data']['resultType']!='vector':
        raise ValueError('Incomplete numeric safety response')
    signals={}
    for row in body['data']['result']:
        name=row['metric'].get('signal')
        if set(row['metric'])!={'signal'} or name in signals:raise ValueError('Ambiguous safety response')
        if abs(float(row['value'][0])-now)>1:raise ValueError('Safety evaluation time mismatch')
        signals[name]=float(row['value'][1])
    # Narrow metadata projection: never fetch container env, Secret values or logs.
    projection='{range .items[*]}{.metadata.uid}{"|"}{.spec.nodeName}{"|"}{.status.containerStatuses[0].containerID}{"|"}{.status.containerStatuses[0].ready}{"|"}{.status.containerStatuses[0].restartCount}{"|"}{.status.containerStatuses[0].state.terminated.reason}{"\\n"}{end}'
    result=subprocess.run(['kubectl','--context','default','--namespace',identity.get('namespace','default'),'get','pods','-l',
                           'app='+identity['service'],'-o','jsonpath='+projection],capture_output=True,timeout=2)
    if result.returncode or len(result.stdout)>4096:raise ValueError('Target metadata unavailable')
    rows=result.stdout.decode().strip().splitlines()
    if len(rows)!=1:raise ValueError('Exactly one target required')
    uid,actual_node,cid,is_ready,restarts,reason=rows[0].split('|')
    if actual_node!=node or not cid.startswith('containerd://'):raise ValueError('Target node/runtime changed')
    return {'signals':signals,'collected_at':now,'scrape_intervals':intervals,
            'target':{'uid':uid,'container_id':cid.removeprefix('containerd://'),
                      'ready':is_ready=='true','restarts':int(restarts),'oom':reason=='OOMKilled'}}


def execute(identity,node,output):
    output=Path(output)
    output.mkdir(parents=True,exist_ok=False)
    episode=identity['episode']
    if str(uuid.UUID(episode))!=episode or identity['service'] not in SERVICES|REHEARSAL:raise ValueError('Study identity invalid')
    if identity['service'] in MEMORY_CHAIN_PROFILES and identity['kind']=='memory':
        worker,cpu,memory_mib=MEMORY_CHAIN_PROFILES[identity['service']]
        if (node,identity['dose'],identity['duration_seconds'],identity['cpu_limit_cores'],
                identity['memory_limit_bytes'])!=(worker,'low',120,cpu,memory_mib*2**20):
            raise ValueError('Memory chain controller profile differs')
    elif identity['service']=='emailservice' and (node!='k3s-worker2' or identity['kind']!='cpu'
            or identity['dose']!='low' or identity['duration_seconds']!=120
            or identity['cpu_limit_cores']!=.2 or identity['memory_limit_bytes']!=128*2**20):
        raise ValueError('Email service controller profile differs')
    elif identity['service']=='cartservice' and (node!='k3s-worker2' or identity['kind']!='cpu'
            or identity['dose']!='low' or identity['duration_seconds']!=120
            or identity['cpu_limit_cores']!=.3 or identity['memory_limit_bytes']!=128*2**20):
        raise ValueError('Cart service controller profile differs')
    elif identity['service']=='redis-cart' and (node!='k3s-worker2' or identity['kind']!='cpu'
            or identity['dose']!='low' or identity['duration_seconds']!=120
            or identity['cpu_limit_cores']!=.125 or identity['memory_limit_bytes']!=256*2**20):
        raise ValueError('Redis cart controller profile differs')
    elif identity['service'] in PLACED_CPU_PROFILES:
        worker,cpu,memory_mib=PLACED_CPU_PROFILES[identity['service']]
        if (node,identity['kind'],identity['dose'],identity['duration_seconds'],
                identity['cpu_limit_cores'],identity['memory_limit_bytes'])!=(worker,'cpu','low',120,cpu,memory_mib*2**20):
            raise ValueError('Placed service controller profile differs')
    expected_namespace=NAMESPACE if identity['service'] in REHEARSAL else 'default'
    if identity.get('namespace','default')!=expected_namespace:raise ValueError('Study namespace invalid')
    intervals=scrape_intervals()
    first=snapshot(identity,node,intervals)
    healthy(first,time.time(),identity,first['target'])
    if not workers_clear():raise ValueError('Prior worker state needs reconciliation')
    held=claim(episode,node)
    process=None
    qualified=None
    result={'episode':episode,'node':node,'completed':False,'cleanup_confirmed':False,'global_lock_released':False}
    try:
        if not workers_clear():raise ValueError('Worker state changed before arm')
        path=IDENTITIES+episode+'.json'
        qualified=remote(node,'preflight','--identity',path)['request']
        if {k:v for k,v in qualified.items() if k not in {'app_pid','app_start_ticks'}}!=identity:
            raise ValueError('Installed identity differs; no retargeting')
        process=subprocess.Popen(ssh_args(node,'run','--identity',path),stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        began=time.monotonic()
        deadline=began+identity['duration_seconds']+5
        sequence=0
        while process.poll() is None:
            if time.monotonic()>=deadline:raise ValueError('Control deadline expired')
            state=remote(node,'status','--episode',episode)
            if state['stopped']:break
            if not state['started']:
                if time.monotonic()-began>=3:raise ValueError('Node helper failed to arm within3s')
                time.sleep(.1);continue
            if scrape_intervals()!=intervals:raise ValueError('Scrape interval changed; stop rather than retune')
            observation=snapshot(identity,node,intervals)
            healthy(observation,time.time(),identity,first['target'])
            sequence+=1
            try:remote(node,'heartbeat','--episode',episode,'--sequence',str(sequence))
            except RuntimeError:
                if remote(node,'status','--episode',episode)['stopped']:break
                raise
            with (output/'health.jsonl').open('a',encoding='utf-8') as handle:
                handle.write(json.dumps(observation,allow_nan=False)+'\n')
            time.sleep(1)
        state=remote(node,'status','--episode',episode)
        stopped=state['stopped']
        elapsed=stopped['removed_monotonic']-state['state']['prepared_monotonic'] if stopped else -1
        if (not stopped or stopped['reason'] not in {'duration_expired','owned_worker_exited'}
                or not identity['duration_seconds']-1<=elapsed<=identity['duration_seconds']+5):
            raise ValueError('Episode ended early or without normal expiry')
        result['completed']=True
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError,KeyError) as exc:
        result['abort_reason']=type(exc).__name__+': '+str(exc)[:160]
    finally:
        try:
            if process is not None and process.poll() is None:
                remote(node,'stop','--episode',episode)
                process.wait(timeout=5)
            state=remote(node,'status','--episode',episode)
            stopped=state['stopped']
            if not stopped or stopped['owned_workers_remaining'] or not workers_clear():
                raise ValueError('Cleanup uncertain: keep global lock')
            if qualified is None or state['state']['request']!=qualified:
                raise ValueError('Recorded node target changed: keep global lock')
            result['target_readback']=verify_recorded_target(node,identity,qualified)
            result['cleanup_confirmed']=True
            release(held,all_workers_clear=True)
            result['global_lock_released']=True
            result['stop_receipt']=stopped
        except (OSError,ValueError,RuntimeError,subprocess.SubprocessError,KeyError) as exc:
            result['reconciliation_required']=type(exc).__name__
        (output/'receipt.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--identity',type=Path,required=True)
    parser.add_argument('--worker',choices=tuple(HOSTS),required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--execute-approved',action='store_true')
    args=parser.parse_args()
    if not args.execute_approved:parser.error('Requires explicit owner-approved gate; default never connects')
    try:result=execute(json.loads(args.identity.read_bytes()),args.worker,args.output)
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError,KeyError) as exc:
        result={'completed':False,'cleanup_confirmed':False,'global_lock_released':False,
                'abort_reason':type(exc).__name__+': '+str(exc)[:160],'stage':'before_arm'}
        if args.output.exists() and not (args.output/'receipt.json').exists():
            (args.output/'receipt.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(result))
    return 0 if result['completed'] and result['cleanup_confirmed'] and result['global_lock_released'] else 2


if __name__=='__main__':raise SystemExit(main())
