"""Fabricated health and CAS responses; no cluster or SSH access."""
import copy
import importlib.util
import json
from pathlib import Path

import pytest
import uuid


def module():
    spec=importlib.util.spec_from_file_location('lab_safety_test',Path(__file__).parents[1]/'scripts/lab_safety_control.py')
    value=importlib.util.module_from_spec(spec);spec.loader.exec_module(value)
    return value


@pytest.mark.parametrize('case',['normal','duplicate','missing','down','nonfinite'])
def test_exact_scrape_sources_ignore_self_telemetry_and_reject_bad_binding(monkeypatch,case):
    m=module()
    targets=[{'labels':{'job':job,'instance':instance},'scrapeInterval':'30s','health':'up'}
             for job,instance in m.SOURCES.items()]
    targets.append({'labels':{'job':'otel-collector','instance':'otel-collector:8888'},
                    'scrapeInterval':'30s','health':'up'})
    if case=='duplicate':targets.append(copy.deepcopy(targets[0]))
    if case=='missing':targets.pop(0)
    if case=='down':targets[0]['health']='down'
    if case=='nonfinite':targets[0]['scrapeInterval']='nans'
    monkeypatch.setattr(m,'get_json',lambda *a:{'status':'success','data':{'activeTargets':targets}})
    if case=='normal':assert m.scrape_intervals()==dict.fromkeys(m.SOURCES,30.)
    else:
        with pytest.raises(ValueError):m.scrape_intervals()


def fixture():
    identity={'pod_uid':'fixture-uid','container_id':'fixture-container'}
    target={'uid':'fixture-uid','container_id':'fixture-container','restarts':1,'ready':True,'oom':False}
    data={'collected_at':100.,'scrape_intervals':{'otel-collector':15,'kube-state-metrics':30},
          'signals':{'p95':.1,'errors':0.,'traffic':10.,'count_clock':95.,'bucket_clock':95.,
                     'kube_clock':95.,'ready':1.,'ready_count':12.,
                     'count_support':4.,'bucket_support':4.},'target':target}
    return identity,copy.deepcopy(target),data


@pytest.mark.parametrize('interval,window',[(15,60),(30,120),(15.5,62)])
def test_window_comes_from_scrape_metadata(interval,window):
    m=module()
    assert m.safety_window_seconds({'otel-collector':interval,'kube-state-metrics':30})==window


@pytest.mark.parametrize('interval',[0,-1,31,float('nan'),float('inf')])
def test_unsupported_intervals_cannot_select_a_window(interval):
    m=module()
    with pytest.raises(ValueError):
        m.safety_window_seconds({'otel-collector':interval,'kube-state-metrics':30})


@pytest.mark.parametrize('signal',['count_support','bucket_support'])
def test_one_sample_cannot_pass_health_even_with_finite_aggregates(signal):
    m=module();identity,baseline,data=fixture();data['signals'][signal]=1.
    with pytest.raises(ValueError,match='Insufficient per-series'):
        m.healthy(data,100.,identity,baseline)


@pytest.mark.parametrize('bad', [None, ('probe_success', 0), ('probe_status', 0),
    ('probe_success_count', 2), ('probe_status_count', 2), ('probe_clock', 39)])
def test_frontend_requires_independent_fresh_storefront_probes(bad):
    m=module()
    identity, baseline, data=fixture()
    identity['service']='frontend'
    with pytest.raises(ValueError):
        m.healthy(data, 100., identity, baseline)
    data['signals'].update(probe_success=1, probe_status=1, probe_success_count=3,
                           probe_status_count=3, probe_clock=95)
    if bad is None:
        assert m.healthy(data, 100., identity, baseline)
    else:
        data['signals'][bad[0]]=bad[1]
        with pytest.raises(ValueError, match='Independent storefront probe'):
            m.healthy(data, 100., identity, baseline)


def test_snapshot_pins_metric_instances_and_missing_rates_block_admission(monkeypatch):
    m=module();identity,baseline,data=fixture();identity['service']='shippingservice'
    def get_json(path,params):
        assert 'instance="otel-collector:8889"' in params['query']
        assert 'instance="10.50.1.210:30081"' in params['query']
        assert '[120s]' in params['query'] and '[60s]' not in params['query']
        return {'status':'success','data':{'resultType':'vector','result':[
            {'metric':{'signal':key},'value':[100.,str(value)]}
            for key,value in data['signals'].items() if key not in {'p95','errors','traffic'}]}}
    monkeypatch.setattr(m,'get_json',get_json)
    monkeypatch.setattr(m.time,'time',lambda:100.)
    class Response:
        returncode=0
        stdout=b'fixture-uid|k3s-worker2|containerd://fixture-container|true|1|\n'
    monkeypatch.setattr(m.subprocess,'run',lambda *a,**k:Response())
    observed=m.snapshot(identity,'k3s-worker2',dict.fromkeys(m.SOURCES,30.))
    with pytest.raises(ValueError,match='Missing/nonfinite health support'):
        m.healthy(observed,100.,identity,baseline)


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


@pytest.mark.parametrize('case',['normal','health_abort','metadata_abort','cpu_demo_abort','cleanup_uncertain','target_changed','postreadback_denied'])
def test_episode_lifecycle_and_uncertain_cleanup_keep_global_lock(monkeypatch,tmp_path,case):
    m=module();identity,baseline,data=fixture()
    identity.update({'episode':str(uuid.uuid4()),'service':'shippingservice','duration_seconds':120})
    normal=case in {'normal','target_changed','postreadback_denied'}
    calls=[];held=lock();stopped=normal
    worker = 'k3s-worker2'
    if case == 'cpu_demo_abort':
        from tests.test_counted_session import cells
        demo = cells()[0]
        identity, worker = demo['identity'], demo['worker']
        data['target'].update(uid=identity['pod_uid'], container_id=identity['container_id'])
    class Process:
        returncode=0 if normal else None
        def poll(self):return self.returncode
        def wait(self,timeout):self.returncode=0;return 0
    process=Process()
    monkeypatch.setattr(m.subprocess,'Popen',lambda *a,**k:process)
    monkeypatch.setattr(m.time,'time',lambda:100.)
    monkeypatch.setattr(m,'scrape_intervals',lambda:data['scrape_intervals'])
    observations=[copy.deepcopy(data),copy.deepcopy(data)]
    observations[1]['signals']['p95']=2.
    def snapshot(*args):
        observation = observations.pop(0)
        if case == 'metadata_abort' and not observations:
            raise ValueError('Target metadata nonzero exit (unclassified) [category=unclassified, exit=7, elapsed=0.211s]')
        return observation
    monkeypatch.setattr(m,'snapshot',snapshot)
    if case == 'cpu_demo_abort':
        def kubectl(*args, payload=None):
            if args[0] == 'get':
                return copy.deepcopy(held)
            assert args[0] == 'replace'
            held.update(copy.deepcopy(payload))
            return copy.deepcopy(held)
        monkeypatch.setattr(m,'kubectl',kubectl)
        monkeypatch.setattr(m,'workers_clear',lambda: 'preflight' not in calls or stopped)
    else:
        monkeypatch.setattr(m,'workers_clear',lambda:True)
        monkeypatch.setattr(m,'claim',lambda *a:held)
        monkeypatch.setattr(m,'release',lambda *a,**k:calls.append('released'))
    def readback(*args):
        if case=='postreadback_denied':raise ValueError('Recorded PID changed')
        return {'target_identity_unchanged':True}
    monkeypatch.setattr(m,'verify_recorded_target',readback)
    def remote(node,action,*args):
        nonlocal stopped
        assert node == worker
        calls.append(action)
        if action=='preflight':return {'request':{**identity,'app_pid':2,'app_start_ticks':1}}
        if action=='stop':
            assert args == ('--episode', identity['episode'])
            if case=='cleanup_uncertain':raise RuntimeError('partition')
            stopped=True;return None
        if action=='status':
            return {'started':True,'state':{'prepared_monotonic':0.,'request':{**identity,'app_pid':2,'app_start_ticks':2 if case=='target_changed' else 1}},
                    'stopped':{'owned_workers_remaining':False,'reason':'duration_expired' if normal else 'owner_stop',
                               'removed_monotonic':120.} if stopped else None}
        raise AssertionError(action)
    monkeypatch.setattr(m,'remote',remote)
    result=m.execute(identity,worker,tmp_path/'result')
    assert (tmp_path/'result/receipt.json').exists()
    assert result['completed'] is normal
    if case == 'metadata_abort':
        receipt = json.loads((tmp_path/'result/receipt.json').read_text())
        assert receipt['abort_reason'].endswith('[category=unclassified, exit=7, elapsed=0.211s]')
        assert calls.count('stop') == 1
    if case in {'cleanup_uncertain','target_changed','postreadback_denied'}:
        assert not result['cleanup_confirmed'] and 'released' not in calls
        assert 'reconciliation_required' in result
    else:assert result['cleanup_confirmed'] and result['global_lock_released']
    if case == 'cpu_demo_abort':
        assert calls.count('stop') == 1 and m.workers_clear()
        assert held['data'] == {'phase': 'idle', 'episode': '', 'worker': ''}


@pytest.mark.parametrize('service',['shippingservice','rehearsal-worker1'])
def test_post_removal_uses_original_pid_and_start_for_real_and_scratch(monkeypatch,service):
    m=module();request={'episode':str(uuid.uuid4()),'service':service,'pod_uid':'fixture',
                       'app_pid':123,'app_start_ticks':456}
    identity={k:v for k,v in request.items() if k not in {'app_pid','app_start_ticks'}}
    calls=[]
    def command(args,*,payload,timeout):
        calls.append(payload)
        assert payload['request']==request and 'resolve_identity' not in args[-1]
        assert 'preflight' in args[-1] and 'read_only' in args[-1]
        return {'target_identity_unchanged':True,'app_pid':123,'app_start_ticks':456}
    monkeypatch.setattr(m,'command',command)
    assert m.verify_recorded_target('k3s-worker1',identity,request)['target_identity_unchanged']
    assert len(calls)==1


@pytest.mark.parametrize('case',['selected_identity_changed','pid_changed','start_changed','denied'])
def test_post_removal_mismatch_keeps_verification_failed(monkeypatch,case):
    m=module();identity={'episode':str(uuid.uuid4()),'service':'shippingservice'}
    request={**identity,'app_pid':123,'app_start_ticks':456}
    result={'target_identity_unchanged':True,'app_pid':123,'app_start_ticks':456}
    if case=='selected_identity_changed':request['service']='paymentservice'
    if case=='pid_changed':result['app_pid']=124
    if case=='start_changed':result['app_start_ticks']=457
    if case=='denied':result['target_identity_unchanged']=False
    monkeypatch.setattr(m,'command',lambda *a,**k:result)
    with pytest.raises(ValueError):m.verify_recorded_target('k3s-worker1',identity,request)


def test_bad_initial_health_never_claims_or_starts(monkeypatch,tmp_path):
    m=module();identity,baseline,data=fixture()
    identity.update({'episode':str(uuid.uuid4()),'service':'shippingservice'})
    data['signals']['p95']=2.
    monkeypatch.setattr(m,'scrape_intervals',lambda:data['scrape_intervals'])
    monkeypatch.setattr(m,'snapshot',lambda *a:data)
    monkeypatch.setattr(m.time,'time',lambda:100.)
    monkeypatch.setattr(m,'claim',lambda *a:pytest.fail('Unhealthy input must not claim'))
    with pytest.raises(ValueError):m.execute(identity,'k3s-worker2',tmp_path/'bad')
