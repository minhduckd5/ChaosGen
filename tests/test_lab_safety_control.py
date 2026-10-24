"""Fabricated health and CAS responses; no cluster or SSH access."""
import copy
import importlib.util
from pathlib import Path

import pytest
import uuid


def module():
    spec=importlib.util.spec_from_file_location('lab_safety_test',Path(__file__).parents[1]/'scripts/lab_safety_control.py')
    value=importlib.util.module_from_spec(spec);spec.loader.exec_module(value)
    return value


def fixture():
    identity={'pod_uid':'fixture-uid','container_id':'fixture-container'}
    target={'uid':'fixture-uid','container_id':'fixture-container','restarts':1,'ready':True,'oom':False}
    data={'collected_at':100.,'scrape_intervals':{'otel-collector':15,'kube-state-metrics':30},
          'signals':{'p95':.1,'errors':0.,'traffic':10.,'count_clock':95.,'bucket_clock':95.,
                     'kube_clock':95.,'ready':1.,'ready_count':12.},'target':target}
    return identity,copy.deepcopy(target),data


@pytest.mark.parametrize('field,value',[('p95',1.),('errors',.01),('traffic',0.),('ready',0.),
    ('ready_count',11.),('count_clock',69.),('bucket_clock',101.),('kube_clock',39.),('p95',float('nan'))])
def test_safety_thresholds_fail_closed(field,value):
    m=module();identity,baseline,data=fixture()
    assert m.healthy(data,100.,identity,baseline)
    data['signals'][field]=value
    with pytest.raises(ValueError):m.healthy(data,100.,identity,baseline)


@pytest.mark.parametrize('field,value',[('uid','other'),('container_id','other'),('ready',False),('restarts',2),('oom',True)])
def test_identity_restart_and_oom_stop(field,value):
    m=module();identity,baseline,data=fixture();data['target'][field]=value
    with pytest.raises(ValueError):m.healthy(data,100.,identity,baseline)


def test_missing_stale_and_unknown_scrape_interval_stop():
    m=module();identity,baseline,data=fixture()
    for changed in [dict(data,collected_at=89.),dict(data,scrape_intervals={'otel-collector':60}),
                    dict(data,signals={k:v for k,v in data['signals'].items() if k!='p95'})]:
        with pytest.raises(ValueError):m.healthy(changed,100.,identity,baseline)


def lock():return {'metadata':{'uid':'lock-uid','resourceVersion':'7'},'data':{'phase':'idle','episode':'','worker':''}}


def test_global_claim_uses_cas_and_no_retry(monkeypatch):
    m=module();calls=[]
    def kube(*args,payload=None):
        calls.append((args,copy.deepcopy(payload)))
        if args[0]=='get':return lock()
        assert payload['metadata']['resourceVersion']=='7'
        raise RuntimeError('Conflict: another worker won')
    monkeypatch.setattr(m,'kubectl',kube)
    with pytest.raises(RuntimeError):m.claim('episode','k3s-worker2')
    assert len(calls)==2 and calls[1][1]['data']['phase']=='active'


def test_abandoned_or_occupied_lock_blocks_both_workers(monkeypatch):
    m=module();occupied=lock();occupied['data']={'phase':'active','episode':'old','worker':'k3s-worker1'}
    monkeypatch.setattr(m,'kubectl',lambda *a,**k:copy.deepcopy(occupied))
    for node in m.HOSTS:
        with pytest.raises(ValueError):m.claim('new',node)


def test_release_requires_verified_cleanup_and_unchanged_owner(monkeypatch):
    m=module();held=lock();held['data']={'phase':'active','episode':'e','worker':'k3s-worker1'}
    changed=copy.deepcopy(held);changed['metadata']['resourceVersion']='8'
    monkeypatch.setattr(m,'kubectl',lambda *a,**k:changed)
    with pytest.raises(ValueError):m.release(held,all_workers_clear=False)
    with pytest.raises(ValueError):m.release(held,all_workers_clear=True)


def test_unknown_node_and_unreconciled_worker_denied(monkeypatch):
    m=module()
    with pytest.raises(ValueError):m.ssh_args('control','stop')
    monkeypatch.setattr(m,'remote',lambda *a:{'episodes':[{'stopped':True,'fault_scope_present':True}]})
    assert not m.workers_clear()


def test_transport_is_pinned_and_argument_quoted():
    m=module();args=m.ssh_args('k3s-worker1','status','--episode','a; echo x')
    assert 'StrictHostKeyChecking=yes' in args and 'BatchMode=yes' in args
    assert args[-1].endswith("--episode 'a; echo x'")


@pytest.mark.parametrize('case',['normal','health_abort','cleanup_uncertain'])
def test_episode_lifecycle_and_uncertain_cleanup_keep_global_lock(monkeypatch,tmp_path,case):
    m=module();identity,baseline,data=fixture()
    identity.update({'episode':str(uuid.uuid4()),'service':'shippingservice','duration_seconds':120})
    calls=[];held=lock();stopped=case=='normal'
    class Process:
        returncode=0 if case=='normal' else None
        def poll(self):return self.returncode
        def wait(self,timeout):self.returncode=0;return 0
    process=Process()
    monkeypatch.setattr(m.subprocess,'Popen',lambda *a,**k:process)
    monkeypatch.setattr(m.time,'time',lambda:100.)
    monkeypatch.setattr(m,'scrape_intervals',lambda:data['scrape_intervals'])
    observations=[copy.deepcopy(data),copy.deepcopy(data)]
    observations[1]['signals']['p95']=2.
    monkeypatch.setattr(m,'snapshot',lambda *a:observations.pop(0))
    monkeypatch.setattr(m,'workers_clear',lambda:True)
    monkeypatch.setattr(m,'claim',lambda *a:held)
    monkeypatch.setattr(m,'release',lambda *a,**k:calls.append('released'))
    def remote(node,action,*args):
        nonlocal stopped
        calls.append(action)
        if action=='preflight':return {'request':{**identity,'app_pid':2,'app_start_ticks':1}}
        if action=='stop':
            if case=='cleanup_uncertain':raise RuntimeError('partition')
            stopped=True;return None
        if action=='status':
            return {'started':True,'state':{'prepared_monotonic':0.},
                    'stopped':{'owned_workers_remaining':False,'reason':'duration_expired' if case=='normal' else 'owner_stop',
                               'removed_monotonic':120.} if stopped else None}
        raise AssertionError(action)
    monkeypatch.setattr(m,'remote',remote)
    result=m.execute(identity,'k3s-worker2',tmp_path/'result')
    assert (tmp_path/'result/receipt.json').exists()
    assert result['completed'] is (case=='normal')
    if case=='cleanup_uncertain':
        assert not result['cleanup_confirmed'] and 'released' not in calls
        assert 'reconciliation_required' in result
    else:assert result['cleanup_confirmed'] and result['global_lock_released']


def test_bad_initial_health_never_claims_or_starts(monkeypatch,tmp_path):
    m=module();identity,baseline,data=fixture()
    identity.update({'episode':str(uuid.uuid4()),'service':'shippingservice'})
    data['signals']['p95']=2.
    monkeypatch.setattr(m,'scrape_intervals',lambda:data['scrape_intervals'])
    monkeypatch.setattr(m,'snapshot',lambda *a:data)
    monkeypatch.setattr(m.time,'time',lambda:100.)
    monkeypatch.setattr(m,'claim',lambda *a:pytest.fail('Unhealthy input must not claim'))
    with pytest.raises(ValueError):m.execute(identity,'k3s-worker2',tmp_path/'bad')
