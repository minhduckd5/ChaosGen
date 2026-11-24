"""Fake child processes can buffer all stdout without blocking heartbeat readiness."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import time

import pytest

from chaosgen.lab import cpu_pilot as p
from tests.test_lab_cpu_pilot import make_pilot, FakeExecutor, ready

spec=importlib.util.spec_from_file_location('cpu_launcher',p.ROOT/'scripts/launch_lab_cpu_pilot.py')
launcher=importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)


class FakeChild:
    def __init__(self,pid,code=0):
        self.pid,self.code,self.terminated=pid,code,False
    def poll(self):
        return self.code
    def wait(self,timeout=None):
        return self.code
    def terminate(self):
        self.terminated,self.code=True,-1
    @property
    def stdout(self):
        raise AssertionError('Launcher must not read buffered console text')


def test_full_sequence_starts_with_buffered_observer_stdout(tmp_path):
    pilot,target=make_pilot(tmp_path)
    executor=FakeExecutor(target)
    order=[]
    observer=FakeChild(3,None)
    def spawn(stage):
        order.append(stage)
        if stage=='preflight':
            pilot.preflight(executor)
        elif stage=='approve':
            pilot.approve('SYNTHETIC_OWNER')
        elif stage=='observe':
            ready(pilot)
            (tmp_path/'buffered-observer.stdout').write_bytes(b'')
            return observer
        else:
            assert (tmp_path/'buffered-observer.stdout').stat().st_size==0
            pilot.start(executor)
            observer.code=0
        return FakeChild(len(order))
    result=launcher.run_sequence(pilot,spawn,tmp_path/'launcher',owner_approved=True)
    assert result['status']=='COMPLETE'
    assert order==['preflight','approve','observe','start']
    assert executor.executions==1


@pytest.mark.parametrize('problem',['stale','wrong_episode','dead'])
def test_invalid_heartbeat_or_dead_observer_never_starts(tmp_path,problem):
    pilot,target=make_pilot(tmp_path)
    executor=FakeExecutor(target)
    order=[]
    observer=FakeChild(3,None)
    def spawn(stage):
        order.append(stage)
        if stage=='preflight':
            pilot.preflight(executor)
        elif stage=='approve':
            pilot.approve('SYNTHETIC_OWNER')
        elif stage=='observe':
            ready(pilot)
            path=Path(pilot.pack['observer_directory'])/'ready.json'
            value=json.loads(path.read_bytes())
            if problem=='stale':
                value['updated_monotonic']-=10
            elif problem=='wrong_episode':
                value['run_id']='SYNTHETIC_WRONG_EPISODE'
            else:
                observer.code=2
            p.write(path,value)
            return observer
        else:
            raise AssertionError('Start must not be dispatched')
        return FakeChild(len(order))
    with pytest.raises(ValueError):
        launcher.run_sequence(pilot,spawn,tmp_path/'launcher',owner_approved=True)
    assert 'start' not in order and executor.executions==0
    assert (pilot.directory/'cancel.json').exists()
    assert not (pilot.directory/'started.json').exists()


def test_missing_heartbeat_times_out_without_console_read(tmp_path):
    pilot,target=make_pilot(tmp_path)
    pilot.preflight(FakeExecutor(target))
    pilot.approve('SYNTHETIC_OWNER')
    timer=SimpleNamespace(tick=0.,time=time.time)
    timer.monotonic=lambda:timer.tick
    timer.sleep=lambda seconds:setattr(timer,'tick',timer.tick+seconds)
    with pytest.raises(TimeoutError):
        launcher.wait_ready(pilot,FakeChild(1,None),timeout=.1,clock=timer)
    assert not (pilot.directory/'started.json').exists()


def test_without_new_go_does_not_spawn_or_create_records(tmp_path):
    pilot,_=make_pilot(tmp_path)
    with pytest.raises(PermissionError):
        launcher.run_sequence(pilot,lambda stage:pytest.fail('Unexpected subprocess'),tmp_path/'launcher')
    assert not (tmp_path/'launcher').exists()


def test_failed_preflight_prevents_approval_and_observer(tmp_path):
    pilot,_=make_pilot(tmp_path)
    order=[]
    def spawn(stage):
        order.append(stage)
        return FakeChild(1,2)
    with pytest.raises(ValueError):
        launcher.run_sequence(pilot,spawn,tmp_path/'launcher',owner_approved=True)
    assert order==['preflight'] and not pilot.directory.exists()


def test_memory_sequence_uses_memory_contract_without_console_gate(tmp_path):
    from tests.test_memory_pilot import fixture, Executor
    pilot,target=fixture(tmp_path,'shippingservice')
    executor=Executor(target)
    observer=FakeChild(3,None)
    order=[]
    def spawn(stage):
        order.append(stage)
        if stage=='preflight': pilot.preflight(executor)
        elif stage=='approve': pilot.approve('SYNTHETIC_OWNER')
        elif stage=='observe':
            ready(pilot)
            return observer
        else:
            pilot.start(executor)
            observer.code=0
        return FakeChild(len(order))
    result=launcher.run_sequence(pilot,spawn,tmp_path/'launcher',owner_approved=True)
    assert result['status']=='COMPLETE'
    assert order==['preflight','approve','observe','start']
    assert executor.executions==1


def test_future_or_failed_prerequisite_cannot_start(tmp_path,monkeypatch):
    monkeypatch.setattr(launcher,'ROOT',tmp_path)
    path=tmp_path/'prior.json'
    path.write_text(json.dumps({'status':'COMPLETE','episode':'SYNTHETIC_PRIOR'}))
    pack={'not_before_unix':100,'prerequisites':[{'path':'prior.json','sha256':p.pin(path),'episode':'SYNTHETIC_PRIOR'}]}
    with pytest.raises(ValueError):launcher.require_prerequisites(pack,now=99)
    launcher.require_prerequisites(pack,now=100)
    path.write_text(json.dumps({'status':'FAILED','episode':'SYNTHETIC_PRIOR'}))
    pack['prerequisites'][0]['sha256']=p.pin(path)
    with pytest.raises(ValueError):launcher.require_prerequisites(pack,now=100)
