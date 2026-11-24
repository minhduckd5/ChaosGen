"""Linux node-local, capped CPU/memory faults. No SSH, Kubernetes or network client.

Fails closed without existing cgroup-v2 delegation. Never moves application
processes or changes the target's controllers/limits. The owner installs/runs it.
"""
from __future__ import annotations

import argparse
from datetime import datetime,timezone
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
import uuid

PLACED_CPU_PROFILES = {'adservice':(.3,300), 'checkoutservice':(.2,128),
                       'currencyservice':(.5,192), 'frontend':(.4,128), 'loadgenerator':(.5,704)}
MEMORY_CHAIN_PROFILES = {'adservice':(.3,300), 'checkoutservice':(.2,128),
                         'currencyservice':(.5,192), 'emailservice':(.2,128)}
SERVICES = {'recommendationservice','paymentservice','productcatalogservice','shippingservice','emailservice','cartservice','redis-cart'} | set(PLACED_CPU_PROFILES)
REHEARSAL = {'rehearsal-worker1','rehearsal-worker2'}
REQUIRED = {'episode','service','kind','target_cgroup','app_pid','app_start_ticks',
            'duration_seconds','cpu_limit_cores','memory_limit_bytes','pod_uid','container_id','scope'}
STATE = Path('/var/lib/chaosgen-lab-resource')
CGROUP = Path('/sys/fs/cgroup')
OPTIONAL = {'namespace','dose'}


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')


def dose_limits(cpu_limit_cores,memory_limit_bytes,dose='full'):
    """Caps derive from actual capacity; dose never changes declared capacity."""
    loadgenerator_capacity=(cpu_limit_cores,memory_limit_bytes,dose)==(.5,704*2**20,'low')
    if (type(dose) is not str or dose not in {'full','low'}
            or type(cpu_limit_cores) not in (int,float) or not math.isfinite(cpu_limit_cores)
            or not .01<=cpu_limit_cores<=.5 or type(memory_limit_bytes) is not int
            or not (64*2**20<=memory_limit_bytes<=512*2**20 or loadgenerator_capacity)):
        raise ValueError('Unsupported capacity or dose')
    cpu_fraction,memory_fraction=(.25,.1) if dose=='full' else (.05,.05)
    budget=math.floor(memory_fraction*memory_limit_bytes)
    return {'cpu_quota_us':math.floor(cpu_fraction*cpu_limit_cores*100000),
            'memory_budget_bytes':budget,'payload_bytes':max(0,budget-4*2**20)}


def cpu_bandwidth(limits):
    quota=limits['cpu_quota_us']
    # Redis's normalized 625 us is below the kernel minimum of 1 ms.
    return (1250,200000) if quota==625 else (quota,100000)


def validate_request(request):
    if not isinstance(request,dict) or not REQUIRED<=set(request) or set(request)-REQUIRED-OPTIONAL:
        raise ValueError('Exact closed request schema required')
    namespace=request.get('namespace','default')
    if ((request['service'] in REHEARSAL and namespace!='chaosgen-lab-rehearsal')
            or (request['service'] in SERVICES and namespace!='default')):
        raise ValueError('Rehearsal and application namespaces cannot be interchanged')
    if (str(uuid.UUID(request['episode']))!=request['episode'] or request['service'] not in SERVICES|REHEARSAL
            or request['kind'] not in {'cpu','memory'} or type(request['duration_seconds']) is not int
            or not 1<=request['duration_seconds']<=120
            or type(request['app_pid']) is not int or request['app_pid']<=1
            or type(request['app_start_ticks']) is not int or request['app_start_ticks']<=0
            or type(request['memory_limit_bytes']) is not int
            or not (64*2**20<=request['memory_limit_bytes']<=512*2**20
                    or (request['service']=='loadgenerator' and request['memory_limit_bytes']==704*2**20))
            or type(request['cpu_limit_cores']) not in (int,float)
            or not math.isfinite(request['cpu_limit_cores']) or not .01<=request['cpu_limit_cores']<=.5
            or not re.fullmatch(r'[0-9a-f]{64}',request['container_id'])
            or str(uuid.UUID(request['pod_uid']))!=request['pod_uid']):
        raise ValueError('Unsupported identity, dose or duration')
    if request['kind']=='memory' and request['service'] in MEMORY_CHAIN_PROFILES:
        cpu,memory_mib=MEMORY_CHAIN_PROFILES[request['service']]
        if (request.get('dose'),request['duration_seconds'],request['cpu_limit_cores'],
                request['memory_limit_bytes'])!=('low',120,cpu,memory_mib*2**20):
            raise ValueError('Fixed low memory qualification profile required')
    elif request['service']=='emailservice' and (request['kind']!='cpu' or request.get('dose')!='low'
            or request['duration_seconds']!=120 or request['cpu_limit_cores']!=.2
            or request['memory_limit_bytes']!=128*2**20):
        raise ValueError('Email service requires the fixed low CPU qualification profile')
    elif request['service']=='cartservice' and (request['kind']!='cpu' or request.get('dose')!='low'
            or request['duration_seconds']!=120 or request['cpu_limit_cores']!=.3
            or request['memory_limit_bytes']!=128*2**20):
        raise ValueError('Cart service requires the fixed low CPU qualification profile')
    elif request['service']=='redis-cart' and (request['kind']!='cpu' or request.get('dose')!='low'
            or request['duration_seconds']!=120 or request['cpu_limit_cores']!=.125
            or request['memory_limit_bytes']!=256*2**20):
        raise ValueError('Redis cart requires the fixed low CPU qualification profile')
    elif request['service'] in PLACED_CPU_PROFILES:
        cpu, memory_mib=PLACED_CPU_PROFILES[request['service']]
        if (request['kind'], request.get('dose'), request['duration_seconds'],
                request['cpu_limit_cores'], request['memory_limit_bytes'])!=('cpu','low',120,cpu,memory_mib*2**20):
            raise ValueError('Placed service requires its fixed low CPU qualification profile')
    dose_limits(request['cpu_limit_cores'],request['memory_limit_bytes'],request.get('dose','full'))
    target=Path(request['target_cgroup'])
    if not target.is_absolute() or '..' in target.parts or not target.is_relative_to(CGROUP) or target==CGROUP:
        raise ValueError('Target must be an explicit non-root cgroup')
    expected='kubepods-burstable-pod'+request['pod_uid'].replace('-','_')+'.slice'
    if request['scope']!='pod' or target.name!=expected:
        raise ValueError('Exact declared burstable Pod root required; container/host fallback denied')
    return request


def start_ticks(pid):
    # comm can contain spaces and parentheses; fields after the final ')' start at field3.
    return int(Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()[19])


def process_alive(pid,expected_ticks):
    try:
        fields=Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()
        return fields[0] not in {'Z','X','x'} and int(fields[19])==expected_ticks
    except (FileNotFoundError,ProcessLookupError):
        return False


def boot_id():
    return Path('/proc/sys/kernel/random/boot_id').read_text().strip()


def read_json(path):
    if path.is_symlink() or path.stat().st_size>65536:
        raise ValueError('Symlink/oversized state denied')
    if sys.platform=='linux' and os.geteuid()==0 and (path.stat().st_uid!=0 or path.stat().st_mode&0o022):
        raise PermissionError('Node requests/state must be root-owned and not writable by others')
    return json.loads(path.read_bytes())


def write_json(path,value):
    temporary=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w') as handle:
        json.dump(value,handle,allow_nan=False,sort_keys=True)
        handle.flush();os.fsync(handle.fileno())
    os.replace(temporary,path)


def secure_root(root):
    if sys.platform!='linux' or os.geteuid()!=0:
        raise PermissionError('Linux node root required; no desktop/remote fallback')
    if root!=STATE and not (root.parent==Path('/tmp') and root.name.startswith('chaosgen-resource-rehearsal-')):
        raise PermissionError('Only installed state root or isolated rehearsal root allowed')
    if root.is_symlink(): raise PermissionError('State-root symlink denied')
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    st=root.stat()
    if st.st_uid!=0 or st.st_mode&0o077:
        raise PermissionError('State root must be root-owned0700')
    script=Path(__file__).resolve().stat()
    if script.st_uid!=0 or script.st_mode&0o022:
        raise PermissionError('Install an owner-reviewed root-owned script before node execution')


def preflight(request):
    validate_request(request)
    target=Path(request['target_cgroup'])
    if target.resolve()!=target or target.is_symlink(): raise ValueError('Cgroup alias denied')
    if start_ticks(request['app_pid'])!=request['app_start_ticks']:
        raise ValueError('Application PID identity changed')
    membership=Path(f"/proc/{request['app_pid']}/cgroup").read_text().strip().splitlines()
    expected=str(target.relative_to(CGROUP))
    if not any(row.startswith('0::/') and (row[4:]==expected or row[4:].startswith(expected+'/')) for row in membership):
        raise ValueError('Application is outside the declared cgroup')
    if not any(request['container_id'] in row for row in membership):
        raise ValueError('Application container identity changed')
    enabled=set((target/'cgroup.subtree_control').read_text().split())
    if not {'cpu','memory','pids'}<=enabled or (target/'cgroup.procs').read_text().strip():
        raise ValueError('UNSUPPORTED_DELEGATION: existing empty parent with cpu/memory/pids children required')
    quota,period=(target/'cpu.max').read_text().split()
    if request['service']=='redis-cart':
        # The reviewed Redis pod and application cgroups both enforce 130 mCPU.
        # Keep the helper cap derived from the declared 125 mCPU limit.
        container=target/('cri-containerd-'+request['container_id']+'.scope')
        if (container.resolve()!=container or (quota,period)!=('13000','100000')
                or (container/'cpu.max').read_text().split()!=['13000','100000']):
            raise ValueError('Redis CPU cgroup quota differs from the reviewed 130 mCPU')
    elif quota=='max' or not math.isclose(int(quota)/int(period),request['cpu_limit_cores'],rel_tol=1e-6):
        raise ValueError('Target CPU limit changed or is unbounded')
    limit=(target/'memory.max').read_text().strip()
    if limit=='max' or int(limit)!=request['memory_limit_bytes']:
        raise ValueError('Target memory limit changed or is unbounded')
    limits=dose_limits(request['cpu_limit_cores'],request['memory_limit_bytes'],request.get('dose','full'))
    budget=limits['memory_budget_bytes']
    if request['kind']=='memory' and limits['payload_bytes']<=0:
        raise ValueError('Memory dose has no positive payload after runtime reserve')
    if int((target/'memory.current').read_text())+budget>.8*request['memory_limit_bytes']:
        raise ValueError('Insufficient safe memory headroom')
    return {**limits,'target_inode':target.stat().st_ino}


def resolve_identity(identity):
    """Read-only host qualification; derive only the one declared app container PID."""
    fields=REQUIRED-{'app_pid','app_start_ticks'}
    if not fields<=set(identity) or set(identity)-fields-OPTIONAL:
        raise ValueError('Exact closed identity schema required')
    target=Path(identity['target_cgroup'])
    cid=identity['container_id']
    if not re.fullmatch(r'[0-9a-f]{64}',cid):raise ValueError('Invalid container identity')
    # Validate all other fields before touching a supplied path.
    validate_request({**identity,'app_pid':2,'app_start_ticks':1})
    container=target/('cri-containerd-'+cid+'.scope')
    pids=(container/'cgroup.procs').read_text().split()
    if len(pids)!=1:raise ValueError('Exactly one stable application process required for this study')
    pid=int(pids[0])
    request={**identity,'app_pid':pid,'app_start_ticks':start_ticks(pid)}
    return request,preflight(request)


def cleanup(root,episode,reason):
    import fcntl
    with (root/episode/'cleanup.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if (root/episode/'stopped.json').exists():return
        _cleanup(root,episode,reason)


def _cleanup(root,episode,reason):
    directory=root/episode
    state=read_json(directory/'state.json')
    request=validate_request(state['request'])
    child=Path(state['fault_cgroup'])
    expected=Path(request['target_cgroup'])/('chaosgen-fault-'+episode)
    if child!=expected: raise ValueError('Owned cgroup path mismatch')
    if state['boot_id']!=boot_id():
        raise ValueError('Boot changed: refuse stale cgroup identity; no automatic resume')
    metrics={}
    if child.exists():
        fd=os.open(child,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            if os.fstat(fd).st_ino!=state['fault_inode']: raise ValueError('Owned cgroup identity changed')
            kill=os.open('cgroup.kill',os.O_WRONLY|os.O_NOFOLLOW,dir_fd=fd)
            try: os.write(kill,b'1')
            finally:os.close(kill)
        finally:os.close(fd)
        end=time.monotonic()+3
        while (child/'cgroup.procs').read_text().strip() and time.monotonic()<end:time.sleep(.05)
        if (child/'cgroup.procs').read_text().strip(): raise RuntimeError('Owned workers remain; cleanup uncertain')
        for name in ('cpu.stat','memory.events','memory.peak','memory.max','cpu.max'):
            metrics[name]=(child/name).read_text().strip()
        try:child.rmdir()
        except FileNotFoundError:pass
    # Cleanup is convergent; never update the immutable deadline or request.
    write_json(directory/'stopped.json',{'reason':reason,'removed_monotonic':time.monotonic(),'removed_utc':utc_now(),
                                       'episode':episode,'owned_workers_remaining':False,'kernel_metrics':metrics})


def decision(state,lease,now,current_boot,supervisor_alive=True):
    if state['boot_id']!=current_boot:return 'boot_changed'
    if now>=state['deadline']:return 'duration_expired'
    if not supervisor_alive:return 'supervisor_lost'
    if (lease.get('episode')!=state['request']['episode'] or not lease.get('healthy')
            or lease.get('sequence',-1)<0 or lease.get('written_monotonic',math.inf)>now
            or now-lease.get('written_monotonic',-math.inf)>=15):return 'lease_expired_or_unhealthy'
    return None


def heartbeat(root,episode,sequence,healthy):
    import fcntl
    directory=root/episode
    with (directory/'lease.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        state=read_json(directory/'state.json')
        old=read_json(directory/'lease.json')
        if ((directory/'stopped.json').exists() or state['boot_id']!=boot_id()
                or time.monotonic()>=state['deadline'] or sequence<=old['sequence']):
            raise ValueError('Stopped, expired or replayed heartbeat; cannot rearm')
        write_json(directory/'lease.json',{'episode':episode,'sequence':sequence,'healthy':healthy,
                                         'written_monotonic':time.monotonic()})


def watch(root,episode):
    directory=root/episode
    state=read_json(directory/'state.json')
    write_json(directory/'watch-ready.json',{'pid':os.getpid(),'start_ticks':start_ticks(os.getpid())})
    while not (directory/'stopped.json').exists():
        alive=process_alive(state['supervisor_pid'],state['supervisor_start_ticks'])
        try:
            lease=read_json(directory/'lease.json')
            reason=decision(state,lease,time.monotonic(),boot_id(),alive)
            if reason:
                cleanup(root,episode,reason)
                return
            if (directory/'started.json').exists():
                child=Path(state['fault_cgroup'])
                if child.exists() and not (child/'cgroup.procs').read_text().strip():
                    cleanup(root,episode,'owned_worker_exited');return
        except (OSError,ValueError,KeyError):
            cleanup(root,episode,'watchdog_state_failure')
            raise
        time.sleep(.1)


def worker(kind,seconds,payload):
    """Fixed known workload only; kernel cgroup applies hard CPU/memory caps."""
    os.kill(os.getpid(),signal.SIGSTOP)
    deadline=time.monotonic()+seconds
    if kind=='memory':
        allocation=bytearray(payload)
        for index in range(0,len(allocation),4096):allocation[index]=1
        while time.monotonic()<deadline:time.sleep(.05)
        return
    value=1
    while time.monotonic()<deadline:value=(value*1664525+1013904223)&0xffffffff


def run(root,request):
    import fcntl
    limits=preflight(request)
    lock=(root/'active.lock').open('a')
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    # Pending/failed prior episodes lock this node out until exact cleanup.
    for old in root.iterdir():
        if old.is_dir() and (old/'state.json').exists() and not (old/'stopped.json').exists():
            raise ValueError('Unreconciled previous episode; no retry or overlapping fault')
    episode=request['episode']
    directory=root/episode
    directory.mkdir(mode=0o700,exist_ok=False)
    target=Path(request['target_cgroup'])
    child=target/('chaosgen-fault-'+episode)
    child.mkdir(exist_ok=False)
    state=None
    pid=None
    try:
        quota,period=cpu_bandwidth(limits)
        (child/'cpu.max').write_text(f'{quota} {period}')
        if tuple(map(int,(child/'cpu.max').read_text().split()))!=(quota,period):
            raise ValueError('Installed fault CPU bandwidth differs')
        (child/'memory.max').write_text(str(limits['memory_budget_bytes']))
        (child/'memory.swap.max').write_text('0')
        (child/'pids.max').write_text('1')
        began=time.monotonic()
        state={'request':request,'limits':limits,'boot_id':boot_id(),'deadline':began+request['duration_seconds'],
               'fault_cgroup':str(child),'fault_inode':child.stat().st_ino,
               'supervisor_pid':os.getpid(),'supervisor_start_ticks':start_ticks(os.getpid()),
               'prepared_monotonic':began,'prepared_utc':utc_now()}
        write_json(directory/'state.json',state)
        write_json(directory/'lease.json',{'episode':episode,'sequence':0,'healthy':True,'written_monotonic':began})
        script=str(Path(__file__).resolve())
        watcher=subprocess.Popen([sys.executable,'-I','-S',script,'watch','--episode',episode,
                                  '--state-root',str(root)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL,start_new_session=True,close_fds=True)
        until=time.monotonic()+2
        while not (directory/'watch-ready.json').exists() and time.monotonic()<until:
            if watcher.poll() is not None:raise RuntimeError('Watchdog failed before arming')
            time.sleep(.02)
        if not (directory/'watch-ready.json').exists():raise RuntimeError('Watchdog not armed')
        pid=os.fork()
        if pid==0:
            try:
                # Join before stopping: an orphan is always inside the owned cleanup scope.
                (child/'cgroup.procs').write_text(str(os.getpid()))
                worker(request['kind'],max(0,state['deadline']-time.monotonic()),limits['payload_bytes'])
            finally:os._exit(0)
        _,status=os.waitpid(pid,os.WUNTRACED)
        if not os.WIFSTOPPED(status):
            pid=None
            raise RuntimeError('Owned worker failed before actuation')
        if watcher.poll() is not None or (directory/'stopped.json').exists():raise RuntimeError('Watchdog lost before release')
        # Recheck target PID, limits and delegation immediately before releasing the worker.
        if preflight(request)['target_inode']!=limits['target_inode']:raise ValueError('Target changed before actuation')
        write_json(directory/'started.json',{'onset_monotonic':time.monotonic(),'onset_utc':utc_now(),'worker_pid':pid,
                                             'actual_cap':limits})
        os.kill(pid,signal.SIGCONT)
        while not (directory/'stopped.json').exists():
            reason=decision(state,read_json(directory/'lease.json'),time.monotonic(),boot_id())
            if reason or watcher.poll() is not None:
                cleanup(root,episode,reason or 'watchdog_lost')
                break
            if int((target/'memory.current').read_text())>.8*request['memory_limit_bytes']:
                cleanup(root,episode,'target_memory_headroom_breached');break
            if start_ticks(request['app_pid'])!=request['app_start_ticks']:
                cleanup(root,episode,'application_identity_changed');break
            exited,_=os.waitpid(pid,os.WNOHANG)
            if exited:
                pid=None
                cleanup(root,episode,'owned_worker_exited');break
            time.sleep(.1)
    finally:
        if state is not None and not (directory/'stopped.json').exists():cleanup(root,episode,'supervisor_exit')
        elif state is None and child.exists():child.rmdir()
        if pid is not None:
            try:os.kill(pid,signal.SIGKILL)
            except ProcessLookupError:pass
            try:os.waitpid(pid,0)
            except ChildProcessError:pass
        lock.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['preflight','run','watch','heartbeat','stop','status','inventory'])
    parser.add_argument('--state-root',type=Path,default=STATE)
    parser.add_argument('--request',type=Path)
    parser.add_argument('--identity',type=Path,help='Read-only preflight input without app PID; never starts a fault')
    parser.add_argument('--episode')
    parser.add_argument('--sequence',type=int)
    args=parser.parse_args()
    if args.action=='preflight':
        if (args.request is None)==(args.identity is None):parser.error('Exactly one --request or --identity required')
        if args.identity:
            request,limits=resolve_identity(read_json(args.identity))
            print(json.dumps({'request':request,'limits':limits,'read_only_preflight':True,'fault_started':False}))
        else:print(json.dumps(preflight(read_json(args.request))))
        return
    secure_root(args.state_root)
    if args.action=='inventory':
        states=[]
        for directory in sorted(args.state_root.iterdir()):
            if directory.is_dir() and (directory/'state.json').exists():
                state=read_json(directory/'state.json')
                request=validate_request(state['request'])
                expected=Path(request['target_cgroup'])/('chaosgen-fault-'+request['episode'])
                if state['fault_cgroup']!=str(expected):raise ValueError('Owned scope mismatch')
                states.append({'episode':request['episode'],'stopped':(directory/'stopped.json').exists(),
                               'fault_scope_present':expected.exists()})
        print(json.dumps({'episodes':states}));return
    if args.action=='run':
        if (args.request is None)==(args.identity is None):parser.error('Exactly one --request or --identity required')
        request=resolve_identity(read_json(args.identity))[0] if args.identity else read_json(args.request)
        run(args.state_root,request);return
    if not args.episode or str(uuid.UUID(args.episode))!=args.episode:parser.error('Canonical --episode UUID required')
    if args.action=='watch':watch(args.state_root,args.episode)
    elif args.action=='heartbeat':
        if args.sequence is None or args.sequence<1:parser.error('Positive --sequence required')
        heartbeat(args.state_root,args.episode,args.sequence,True)
    elif args.action=='stop':cleanup(args.state_root,args.episode,'owner_stop')
    else:
        directory=args.state_root/args.episode
        if not (directory/'state.json').exists():
            print(json.dumps({'state':None,'stopped':None,'started':False}));return
        print(json.dumps({'state':read_json(directory/'state.json'),
                          'started':(directory/'started.json').exists(),
                          'started_info':read_json(directory/'started.json') if (directory/'started.json').exists() else None,
                          'stopped':read_json(directory/'stopped.json') if (directory/'stopped.json').exists() else None}))


if __name__=='__main__':
    try:main()
    except (OSError,ValueError,KeyError,RuntimeError,PermissionError) as exc:
        print('BLOCKED: '+str(exc)[:240],file=sys.stderr)
        raise SystemExit(2)
