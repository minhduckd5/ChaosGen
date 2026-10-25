"""Explicit isolated Linux rehearsal; creates only new synthetic processes/cgroups."""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import uuid

spec=importlib.util.spec_from_file_location('isolated_resource_guard',Path(__file__).with_name('lab_resource_guard.py'))
guard=importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


def wait_for(predicate, seconds):
    deadline=time.monotonic()+seconds
    while time.monotonic()<deadline:
        if predicate():return
        time.sleep(.02)
    raise TimeoutError('Isolated rehearsal deadline exceeded')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute-isolated',action='store_true')
    parser.add_argument('--full-duration',action='store_true')
    parser.add_argument('--dose',choices=['full','low'],default='full')
    args=parser.parse_args()
    if not args.execute_isolated or sys.platform!='linux' or os.geteuid()!=0:
        parser.error('Explicit isolated Linux-root rehearsal required; no lab targets accepted')
    controllers=set((guard.CGROUP/'cgroup.subtree_control').read_text().split())
    if not {'cpu','memory','pids'}<=controllers:
        raise RuntimeError('Root controllers absent; never modify existing host controllers to make rehearsal pass')
    root=Path(tempfile.mkdtemp(prefix='chaosgen-resource-rehearsal-',dir='/tmp'))
    root.chmod(0o700)
    cg=guard.CGROUP/('chaosgen-rehearsal-'+uuid.uuid4().hex)
    cg.mkdir()
    children=[]
    results=[]
    try:
        (cg/'cpu.max').write_text('20000 100000')
        (cg/'memory.max').write_text(str(256*2**20))
        (cg/'pids.max').write_text('32')
        (cg/'cgroup.subtree_control').write_text('+cpu +memory +pids')
        pod=str(uuid.uuid4());container='a'*64
        target=cg/('kubepods-burstable-pod'+pod.replace('-','_')+'.slice')
        target.mkdir()
        (target/'cpu.max').write_text('20000 100000')
        (target/'memory.max').write_text(str(128*2**20))
        (target/'pids.max').write_text('16')
        (target/'cgroup.subtree_control').write_text('+cpu +memory +pids')
        for name in ('cri-containerd-'+container+'.scope','sentinel'):
            child=target/name;child.mkdir()
            pid=os.fork()
            if pid==0:
                try:
                    (child/'cgroup.procs').write_text(str(os.getpid()))
                    while True:time.sleep(1)
                finally:os._exit(0)
            children.append(pid)
            wait_for(lambda: str(pid) in (child/'cgroup.procs').read_text().split(),3)
        app,sentinel=children
        for case,kind,duration in [('cpu_expiry','cpu',3),('memory_expiry','memory',3),
                                  ('owner_stop','cpu',30),('supervisor_loss','cpu',30),
                                  ('watchdog_loss','cpu',30),('heartbeat_loss','cpu',25)]:
            request={'episode':str(uuid.uuid4()),'service':'paymentservice','kind':kind,
                     'target_cgroup':str(target),'app_pid':app,'app_start_ticks':guard.start_ticks(app),
                     'duration_seconds':duration,'cpu_limit_cores':.2,'memory_limit_bytes':128*2**20,
                     'pod_uid':pod,'container_id':container,'scope':'pod'}
            identity={k:v for k,v in request.items() if k not in {'app_pid','app_start_ticks'}}
            if args.dose=='low':
                request['dose']='low';identity['dose']='low'
            resolved,limits=guard.resolve_identity(identity)
            assert resolved==request and limits['cpu_quota_us']==(1000 if args.dose=='low' else 5000)
            result=run_case(root,request,case)
            assert guard.start_ticks(app)==request['app_start_ticks']
            assert guard.start_ticks(sentinel)>0
            results.append(result)
            print(json.dumps(result),flush=True)
        if args.full_duration:
            request['episode']=str(uuid.uuid4());request['duration_seconds']=120
            result=run_case(root,request,'full120s_with_heartbeats')
            results.append(result);print(json.dumps(result),flush=True)
        report={'schema':'isolated-linux-resource-rehearsal/1','provenance':'synthetic_local_wsl_cgroups',
                'lab_targets_accessed':False,'state_root':str(root),'cases':results,
                'unrelated_application_and_sentinel_preserved':True,
                'dose':args.dose,'full120s_tested':args.full_duration,'real_lab_runtime_qualified':False}
        guard.write_json(root/'receipt.json',report)
        print('RECEIPT '+str(root/'receipt.json'),flush=True)
    finally:
        for episode in root.iterdir():
            if episode.is_dir() and (episode/'state.json').exists() and not (episode/'stopped.json').exists():
                guard.cleanup(root,episode.name,'rehearsal_finally')
        for pid in children:
            try:os.kill(pid,signal.SIGKILL)
            except ProcessLookupError:pass
            try:os.waitpid(pid,0)
            except ChildProcessError:pass
        # Only this freshly created, checked rehearsal subtree; never a host-wide kill.
        if cg.exists():
            assert cg.parent==guard.CGROUP and cg.name.startswith('chaosgen-rehearsal-')
            for directory in sorted(cg.rglob('*'),key=lambda p:len(p.parts),reverse=True):
                if directory.is_dir():directory.rmdir()
            cg.rmdir()


def run_case(root,request,case):
    episode=request['episode'];directory=root/episode
    path=root/(episode+'.json');guard.write_json(path,request)
    command=[sys.executable,'-I','-S',str(Path(guard.__file__).resolve()),'run',
             '--state-root',str(root),'--request',str(path)]
    process=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    try:
        wait_for(lambda:(directory/'started.json').exists() or process.poll() is not None,5)
        if process.poll() is not None:
            _,err=process.communicate();raise RuntimeError('Guard failed before start: '+err.decode()[:250])
        triggered=time.monotonic()
        if case=='owner_stop':guard.cleanup(root,episode,'owner_stop')
        elif case=='supervisor_loss':process.kill()
        elif case=='watchdog_loss':
            watch=guard.read_json(directory/'watch-ready.json')
            assert guard.start_ticks(watch['pid'])==watch['start_ticks']
            os.kill(watch['pid'],signal.SIGKILL)
        sequence=0
        last=time.monotonic()
        timeout=request['duration_seconds']+8
        end=time.monotonic()+timeout
        while not (directory/'stopped.json').exists() and time.monotonic()<end:
            if case=='full120s_with_heartbeats' and time.monotonic()-last>=4:
                sequence+=1;guard.heartbeat(root,episode,sequence,True);last=time.monotonic()
            time.sleep(.05)
        if not (directory/'stopped.json').exists():raise TimeoutError('Local expiry did not finish')
        stopped=guard.read_json(directory/'stopped.json')
        state=guard.read_json(directory/'state.json')
        elapsed=stopped['removed_monotonic']-state['prepared_monotonic']
        reaction=stopped['removed_monotonic']-triggered
        assert not Path(state['fault_cgroup']).exists()
        assert elapsed<=request['duration_seconds']+5
        if case in {'owner_stop','supervisor_loss','watchdog_loss'}:assert reaction<3
        if case=='heartbeat_loss':assert elapsed<=16
        metrics=stopped['kernel_metrics']
        assert int(metrics['memory.peak'])<=state['limits']['memory_budget_bytes']
        assert metrics['cpu.max']==f"{state['limits']['cpu_quota_us']} 100000"
        # Repeated cleanup cannot kill the application or change the original stop receipt.
        guard.cleanup(root,episode,'repeat_stop')
        assert guard.read_json(directory/'stopped.json')==stopped
        try:guard.heartbeat(root,episode,999,True)
        except ValueError:pass
        else:raise AssertionError('Stopped episode renewed')
        process.wait(timeout=3)
        if case!='supervisor_loss' and process.returncode!=0:
            raise RuntimeError('Supervisor returned failure: '+process.stderr.read().decode()[:250])
        return {'case':case,'kind':request['kind'],'elapsed_seconds':round(elapsed,3),
                'reaction_seconds':round(reaction,3),'reason':stopped['reason'],
                'kernel_cpu_max':metrics['cpu.max'],'memory_peak_bytes':int(metrics['memory.peak']),
                'fault_scope_removed':True,'repeat_cleanup_safe':True,'stopped_heartbeat_denied':True}
    finally:
        if process.poll() is None:
            if (directory/'state.json').exists():guard.cleanup(root,episode,'rehearsal_finally')
            process.kill();process.wait(timeout=3)


if __name__=='__main__':main()
