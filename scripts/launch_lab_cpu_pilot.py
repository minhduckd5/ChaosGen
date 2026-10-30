"""Local serial launcher; default is offline verification, never a live attempt."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),'H:/Project/AIO-Chaos-Tool/.venv/Lib/site-packages']
from chaosgen.lab.cpu_pilot import CpuPilot, checked_pack, pin, write


def require_prerequisites(pack, now=None):
    now=time.time() if now is None else now
    if pack.get('not_before_unix') is not None and now < pack['not_before_unix']:
        raise ValueError('Required clean interval has not elapsed')
    for record in pack.get('prerequisites', []):
        path=(ROOT/record['path']).resolve()
        if not path.is_relative_to(ROOT) or pin(path)!=record['sha256']:
            raise ValueError('Prerequisite evidence changed')
        value=json.loads(path.read_bytes())
        if value.get('status')!='COMPLETE' or value.get('episode')!=record['episode']:
            raise ValueError('Prior pilot did not qualify')


def wait_ready(pilot, observer, *, timeout=10, clock=time):
    """The existing bound heartbeat is authoritative; stdout is never inspected."""
    deadline=clock.monotonic()+timeout
    ready=Path(pilot.pack['observer_directory'])/'ready.json'
    while clock.monotonic()<deadline:
        if observer.poll() is not None:
            raise ValueError('Observer exited before readiness')
        pilot.require_preflight(clock.time())
        if ready.exists():
            pilot.require_observer()
            return
        clock.sleep(.05)
    raise TimeoutError('Observer heartbeat not ready; do not start')


def run_sequence(pilot, spawn, directory, *, owner_approved=False, clock=time):
    if not owner_approved:
        raise PermissionError('New explicit live GO required')
    directory=Path(directory)
    directory.mkdir(exist_ok=False)
    observer, start_dispatched=None, False
    result={'run_id':pilot.pack['run_id'],'pack_sha256':pilot.sha256,'status':'RUNNING',
            'start_dispatched':False,'retries':0,'observer_readiness':'bound heartbeat only'}
    def event(stage, **values):
        value={'stage':stage,'operator_utc_uncorrected':datetime.now(timezone.utc).isoformat(),
               'monotonic':clock.monotonic(),**values}
        with (directory/'events.jsonl').open('a',encoding='utf-8') as stream:
            stream.write(json.dumps(value)+'\n')
            stream.flush()
        print(json.dumps(value),flush=True)
    try:
        for stage,timeout in (('preflight',90),('approve',15)):
            event(stage+'_start')
            child=spawn(stage)
            try:
                code=child.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                child.terminate()  # Neither phase can dispatch a fault.
                child.wait(timeout=5)
                raise
            event(stage+'_finished',pid=child.pid,exit_code=code)
            if code!=0:
                raise ValueError(stage+' failed; no retry')
            pilot.pack=pilot.check_pack(pilot.pack_path,pilot.sha256)
        observer=spawn('observe')
        event('observer_spawned',pid=observer.pid)
        wait_ready(pilot,observer,clock=clock)
        event('observer_ready',basis='OBSERVING, matching run/pack/binding, wall and monotonic age <=5 s')
        # Revalidate immediately; no model/tool boundary or console-output gate here.
        pilot.require_preflight(clock.time())
        pilot.require_observer()
        pilot.check_pack(pilot.pack_path,pilot.sha256)
        start_dispatched=True
        result['start_dispatched']=True
        child=spawn('start')
        event('start_spawned',pid=child.pid)
        code=child.wait()
        event('start_finished',exit_code=code)
        observer_code=observer.wait(timeout=10)
        if code!=0 or observer_code!=0:
            raise ValueError('Start or observation failed; preserve evidence and stop')
        state=json.loads((pilot.directory/'state.json').read_bytes())
        if state['phase']!='COMPLETE':
            raise ValueError('Owner wrapper did not qualify completion')
        result.update(status='COMPLETE',observer_exit_code=observer_code)
        return result
    except BaseException as exc:
        result.update(status='STOPPED_NO_RETRY',exception_type=type(exc).__name__)
        if not start_dispatched and pilot.directory.exists() and not (pilot.directory/'started.json').exists():
            state=json.loads((pilot.directory/'state.json').read_bytes())
            if state['phase']=='APPROVED':
                result['local_cancel']=pilot.halt(None)
        raise
    finally:
        if observer is not None and not start_dispatched and observer.poll() is None:
            observer.terminate()
            observer.wait(timeout=5)
            result['observer_terminated_before_start']=True
        write(directory/'result.json',result)
        event('launcher_finished',status=result['status'],start_dispatched=start_dispatched)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile',choices=('cpu','memory'),default='cpu')
    parser.add_argument('--pack',type=Path,required=True)
    parser.add_argument('--sha256',required=True)
    parser.add_argument('--owner',default='A')
    parser.add_argument('--until',help='Explicit timezone-aware owner availability end for a newly approved live run')
    parser.add_argument('--owner-approved',action='store_true')
    args=parser.parse_args()
    pilot_type, owner_cli = CpuPilot, 'lab_cpu_pilot_owner.py'
    if args.profile == 'memory':
        from chaosgen.lab.memory_pilot import MemoryPilot
        pilot_type, owner_cli = MemoryPilot, 'lab_memory_pilot_owner.py'
    pilot=pilot_type(args.pack,args.sha256)
    if pilot.pack.get('launcher_sha256')!=pin(Path(__file__)):
        raise ValueError('Reviewed launcher source pin differs')
    directory=Path(pilot.pack['launcher_directory'])
    if directory.resolve().parent!=args.pack.resolve().parent or directory.resolve() in {
            Path(pilot.pack[key]).resolve() for key in ('preflight_directory','run_directory','observer_directory')}:
        raise ValueError('Separate local launcher directory required')
    if any(Path(pilot.pack[key]).exists() for key in ('preflight_directory','run_directory','observer_directory','launcher_directory')):
        raise ValueError('Existing attempt outputs: no automatic reuse or resume')
    if not args.owner_approved:
        print(json.dumps({'status':'OFFLINE_CHECK_PASSED','run_id':pilot.pack['run_id'],
                          'network_accessed':False,'readiness':'heartbeat only','new_live_GO_required':True}))
        return 0
    if not args.until or not args.owner.strip():
        raise PermissionError('Named owner and explicit availability window required')
    until=datetime.fromisoformat(args.until)
    if until.tzinfo is None or (until-datetime.now(timezone.utc)).total_seconds()<900:
        raise ValueError('At least15 minutes of reachable-owner window required')
    require_prerequisites(pilot.pack)
    def spawn(action):
        command=[sys.executable,'-u','-I','-S','-B',str(ROOT/'scripts'/owner_cli),action,
                 '--pack',str(args.pack),'--sha256',args.sha256,'--owner-approved']
        if action=='approve':
            command+=['--owner',args.owner]
        with (directory/(action+'.stdout')).open('xb') as stdout, (directory/(action+'.stderr')).open('xb') as stderr:
            return subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=stdout,stderr=stderr,
                                    creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    run_sequence(pilot,spawn,directory,owner_approved=True)
    return 0


if __name__=='__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({'status':'STOPPED_NO_RETRY','exception_type':type(exc).__name__}),flush=True)
        raise SystemExit(2)
