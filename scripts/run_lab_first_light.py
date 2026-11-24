"""Gate B only: default local preview; explicit approval permits one bounded trial."""
from __future__ import annotations

import argparse
from datetime import datetime,timezone
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import re
import subprocess
import time
import uuid

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('first_light_control',Path(__file__).with_name('lab_safety_control.py'))
control=importlib.util.module_from_spec(spec);spec.loader.exec_module(control)


def checked_file(name,pin):
    path=(ROOT/name).resolve()
    if not path.is_relative_to(ROOT):raise ValueError('Pack path escape')
    content=path.read_bytes()
    if hashlib.sha256(content).hexdigest()!=pin:raise ValueError('Pack input/source changed')
    return path,content


def validate_pack(pack):
    if pack['schema']!='lab-gate-b-pack/1' or pack['node']!='k3s-worker2':raise ValueError('Gate B scope differs')
    i=pack['identity']
    fields={'episode','service','kind','target_cgroup','duration_seconds','cpu_limit_cores',
            'memory_limit_bytes','pod_uid','container_id','scope','namespace','dose'}
    if set(i)!=fields:raise ValueError('Exact first-light identity required')
    expected={'service':'shippingservice','kind':'cpu','duration_seconds':30,'cpu_limit_cores':.2,
              'memory_limit_bytes':128*2**20,'scope':'pod','namespace':'default','dose':'low'}
    if any(i.get(k)!=v for k,v in expected.items()):raise ValueError('Only30s low-dose shipping CPU is approved by this pack')
    if any(str(uuid.UUID(i[k]))!=i[k] for k in ['episode','pod_uid']):raise ValueError('Noncanonical identity')
    if not re.fullmatch('[0-9a-f]{64}',i['container_id']):raise ValueError('Container identity invalid')
    cgroup='/sys/fs/cgroup/kubepods.slice/kubepods-burstable.slice/kubepods-burstable-pod'+i['pod_uid'].replace('-','_')+'.slice'
    if i['target_cgroup']!=cgroup:raise ValueError('Pod scope differs')
    if not {'scripts/lab_resource_guard.py','scripts/lab_safety_control.py','scripts/run_lab_first_light.py'}<=set(pack['code_sha256']):
        raise ValueError('Critical code pins missing')
    for name,pin in pack['code_sha256'].items():checked_file(name,pin)
    if pack['code_sha256']['scripts/lab_resource_guard.py']!=pack['helper_sha256']:
        raise ValueError('Helper pin differs')
    loaded={}
    for role in ['admission','rehearsal','recipe','label_schema']:
        ref=pack[role];_,data=checked_file(ref['path'],ref['sha256']);loaded[role]=json.loads(data)
    admission=loaded['admission']
    if admission['helper_source_sha256']!=pack['helper_sha256'] or admission['services']['shippingservice']['profiles']['low']['cells']['cpu']['status']!='ADMITTED_FIT_RULE_ONLY':
        raise ValueError('Low-dose fit admission unavailable')
    rehearsal=loaded['rehearsal']
    required={(node,dose,case) for node in control.HOSTS for dose in ['full','low']
              for case in ['cpu_expiry','memory_expiry','owner_stop']}
    actual={(x['worker'],x['dose'],x['case']) for x in rehearsal['cases'] if x['passed']}
    if not rehearsal['passed'] or rehearsal['helper_sha256']!=pack['helper_sha256'] or actual!=required:
        raise ValueError('Changed helper hash lacks both-profile scratch proof')
    ref=pack['bundle'];directory=(ROOT/ref['directory']).resolve()
    if not directory.is_relative_to(ROOT/'models'):raise ValueError('Owner bundle directory required')
    data=(directory/'manifest.json').read_bytes()
    if hashlib.sha256(data).hexdigest()!=ref['manifest_sha256']:raise ValueError('Bundle manifest pin changed')
    manifest=json.loads(data)
    if manifest['contract']['version']!='online-boutique-lab-pod-resource/1' or manifest['bindings']['shippingservice']['uid']!=i['pod_uid']:
        raise ValueError('Bundle contract/Pod binding differs')
    artifact=(directory/manifest['artifact']).resolve()
    if artifact.parent!=directory or hashlib.sha256(artifact.read_bytes()).hexdigest()!=manifest['artifact_sha256']:
        raise ValueError('Owner bundle artifact changed')
    if loaded['recipe']['gates_b_c_d_preapproved'] or loaded['recipe']['row_calibration_budget']!=.02:
        raise ValueError('Evaluation recipe differs')
    if loaded['label_schema']['schema']!='lab-fault-label-schema/1':raise ValueError('UTC label schema differs')
    return loaded


def calm_history(identity,node,intervals):
    first=control.snapshot(identity,node,intervals);control.healthy(first,time.time(),identity,first['target'])
    end=first['collected_at'];start=end-1800
    body=control.get_json('/api/v1/query_range',{'query':control.health_query(intervals),
        'start':start,'end':end,'step':60,'timeout':'1s'})
    if body.get('status')!='success' or body.get('warnings') or body['data']['resultType']!='matrix':
        raise ValueError('Thirty-minute health history unavailable')
    signals={}
    for row in body['data']['result']:
        if set(row['metric'])!={'signal'} or row['metric']['signal'] in signals:raise ValueError('Ambiguous health history')
        if len(row['values'])!=31:raise ValueError('Incomplete thirty-minute health history')
        signals[row['metric']['signal']]=row['values']
    for index in range(31):
        tick=start+60*index;values={}
        for key,series in signals.items():
            at,value=series[index]
            if abs(float(at)-tick)>1:raise ValueError('History clock grid mismatch')
            values[key]=float(value)
        control.healthy({'signals':values,'collected_at':tick,'scrape_intervals':intervals,
                         'target':first['target']},tick,identity,first['target'])
    selector='namespace="default",job="kube-state-metrics",instance="'+control.SOURCES['kube-state-metrics']+'",pod=~"('+'|'.join(control.HEALTH_SERVICES)+')-.+"'
    counter='kube_pod_container_status_restarts_total{'+selector+'}'
    expressions={'restarts':'sum(increase('+counter+'[30m]))','series':'count(count_over_time('+counter+'[30m]))',
                 'support':'min(count_over_time('+counter+'[30m]))'}
    query=' or '.join('label_replace(('+expr+'),"signal","'+key+'","",".*")' for key,expr in expressions.items())
    raw=control.get_json('/api/v1/query',{'query':query,'time':end,'timeout':'1s'})
    if raw.get('status')!='success' or raw.get('warnings') or raw['data']['resultType']!='vector':raise ValueError('Restart history unavailable')
    checks={r['metric']['signal']:float(r['value'][1]) for r in raw['data']['result']}
    if set(checks)!={'restarts','series','support'} or checks['restarts']!=0 or checks['series']!=12 or checks['support']<math.floor(1800/intervals['kube-state-metrics'])-1:
        raise ValueError('Restart/rollout/gap in calm support')
    return {'start':start,'end':end,'validated_minute_snapshots':31,'restart_checks':checks,'latest':first}


STAGE=r'''
import hashlib,json,subprocess,sys,time
from pathlib import Path
p=json.loads(sys.stdin.buffer.read(65537));i=p['identity'];h=Path('/opt/chaosgen-lab/lab_resource_guard.py')
if h.is_symlink() or h.stat().st_uid!=0 or h.stat().st_mode&0o077:raise ValueError('Helper ownership differs')
src=h.read_bytes()
if hashlib.sha256(src).hexdigest()!=p['helper_sha256']:raise ValueError('Helper is not the rehearsed hash')
ns={'__name__':'first_light_stage','__file__':str(h)};exec(compile(src,str(h),'exec'),ns)
ns['secure_root'](ns['STATE'])
if i['service']!='shippingservice' or i['namespace']!='default' or i['dose']!='low' or i['kind']!='cpu' or i['duration_seconds']!=30:
    raise ValueError('First-light scope differs')
request,limits=ns['resolve_identity'](i)
ntp=subprocess.run(['timedatectl','show','--property=NTPSynchronized','--value'],capture_output=True,timeout=2)
if ntp.returncode or ntp.stdout.strip()!=b'yes':raise ValueError('Worker UTC synchronization unverified')
path=ns['STATE']/'identities'/(i['episode']+'.json')
if path.exists() or (ns['STATE']/i['episode']).exists():raise ValueError('Episode already staged; no automatic retry')
ns['write_json'](path,i)
print(json.dumps({'request':request,'limits':limits,'ntp_synchronized':True,'worker_unix_seconds':time.time()}))
'''


def labels(identity,status):
    started=status['started_info'];stopped=status['stopped']
    onset=datetime.fromisoformat(started['onset_utc']);removed=datetime.fromisoformat(stopped['removed_utc'])
    if onset.utcoffset()!=timezone.utc.utcoffset(onset) or removed.utcoffset()!=timezone.utc.utcoffset(removed):
        raise ValueError('UTC fault labels required')
    duration=stopped['removed_monotonic']-started['onset_monotonic']
    if duration<0 or abs((removed-onset).total_seconds()-duration)>1:
        raise ValueError('Fault clock stepped; labels unavailable')
    return {'schema':'lab-actual-fault-label/1','episode':identity['episode'],'service':identity['service'],
            'pod_uid':identity['pod_uid'],'kind':'cpu','dose':'low','counted':False,
            'onset_utc':started['onset_utc'],'removed_utc':stopped['removed_utc'],
            'onset_monotonic':started['onset_monotonic'],'removed_monotonic':stopped['removed_monotonic'],
            'onset_definition':'worker release requested immediately before SIGCONT; never rounded to a metric bin'}


def execute(pack,output):
    validate_pack(pack);output=Path(output);output.mkdir(parents=True,exist_ok=False)
    identity=pack['identity'];node=pack['node']
    intervals=control.scrape_intervals();history=calm_history(identity,node,intervals)
    if not control.workers_clear():raise ValueError('Workers not clear')
    held=control.kubectl('get','configmap',control.LOCK,'-o','json')
    if held['data']!={'phase':'idle','episode':'','worker':''}:raise ValueError('Study lock is occupied')
    (output/'preflight.json').write_text(json.dumps(history,indent=2)+'\n',encoding='utf-8')
    began=time.time()
    command='sudo -n python3 -I -S -B -c '+__import__('shlex').quote(STAGE)
    stage=control.command(['ssh','-T','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=2',
        'vagrant@'+control.HOSTS[node],command],payload={'identity':identity,'helper_sha256':pack['helper_sha256']},timeout=8)
    ended=time.time()
    if ended-began>2 or abs(stage['worker_unix_seconds']-(began+ended)/2)>1:
        raise ValueError('Worker/operator clock skew or RTT exceeds admission bound')
    (output/'node-stage.json').write_text(json.dumps(stage,indent=2)+'\n',encoding='utf-8')
    result=control.execute(identity,node,output/'control')
    if not result['completed'] or not result['cleanup_confirmed'] or not result['global_lock_released']:
        raise ValueError('First light failed; stop without retry, inspect controller receipt')
    state=control.remote(node,'status','--episode',identity['episode']);actual=labels(identity,state)
    (output/'actual-fault-label.json').write_text(json.dumps(actual,indent=2)+'\n',encoding='utf-8')
    return {'first_light_completed':True,'uncounted':True,'episode':identity['episode'],
            'cleanup_confirmed':True,'labels_saved':True,'next_session_authorized':False,
            'recovery_requirement':'Observe seven clean minutes; no next fault starts automatically'}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pack',type=Path,required=True);parser.add_argument('--pack-sha256',required=True)
    parser.add_argument('--output',type=Path,required=True);parser.add_argument('--execute-approved',action='store_true')
    args=parser.parse_args();data=args.pack.read_bytes()
    if hashlib.sha256(data).hexdigest()!=args.pack_sha256:parser.error('Pack pin mismatch')
    pack=json.loads(data);validate_pack(pack)
    if not args.execute_approved:
        print(json.dumps({'gate':'B','execute':False,'network_accessed':False,'node':pack['node'],
             'service':'shippingservice','duration_seconds':30,'dose':'low','cpu_cores':.01,'counted':False}));return 0
    try:result=execute(pack,args.output)
    except (OSError,ValueError,RuntimeError,KeyError,subprocess.SubprocessError) as exc:
        failure={'first_light_completed':False,'automatic_retry':False,'reason':type(exc).__name__+': '+str(exc)[:180]}
        if args.output.exists():(args.output/'failure.json').write_text(json.dumps(failure,indent=2)+'\n',encoding='utf-8')
        print(json.dumps(failure));return 2
    (args.output/'receipt.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8');print(json.dumps(result));return 0


if __name__=='__main__':raise SystemExit(main())
