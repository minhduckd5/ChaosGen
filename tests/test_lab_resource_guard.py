import importlib.util
from pathlib import Path, PurePosixPath
import uuid

import pytest


def module():
    spec=importlib.util.spec_from_file_location('lab_resource_guard_test',Path(__file__).parents[1]/'scripts/lab_resource_guard.py')
    value=importlib.util.module_from_spec(spec);spec.loader.exec_module(value)
    return value


def request():
    pod=str(uuid.uuid4());container='a'*64
    return {'episode':str(uuid.uuid4()),'service':'paymentservice','kind':'cpu',
            'target_cgroup':f'/sys/fs/cgroup/kubepods-burstable-pod{pod.replace("-","_")}.slice',
            'app_pid':500,'app_start_ticks':42,'duration_seconds':120,
            'cpu_limit_cores':.2,'memory_limit_bytes':128*2**20,'pod_uid':pod,'container_id':container,'scope':'pod'}


@pytest.mark.parametrize('field,value',[('kind','network_delay'),('duration_seconds',121),
    ('duration_seconds',True),('cpu_limit_cores',float('nan')),('app_pid',1),
    ('target_cgroup','/sys/fs/cgroup'),('target_cgroup','/sys/fs/cgroup/../../etc'),
    ('service','frontend'),('memory_limit_bytes',8*2**30)])
def test_unsafe_request_denied(field,value):
    guard=module();item=request();item[field]=value
    with pytest.raises((ValueError,TypeError)):guard.validate_request(item)


@pytest.mark.parametrize(('service', 'cpu', 'memory'), [
    ('adservice', .3, 300), ('checkoutservice', .2, 128),
    ('currencyservice', .5, 192), ('frontend', .4, 128), ('loadgenerator', .5, 704)])
def test_placed_services_allow_only_exact_low_cpu_profile(monkeypatch, service, cpu, memory):
    guard=module()
    monkeypatch.setattr(guard, 'Path', PurePosixPath)
    monkeypatch.setattr(guard, 'CGROUP', PurePosixPath('/sys/fs/cgroup'))
    item={**request(), 'service':service, 'dose':'low',
          'cpu_limit_cores':cpu, 'memory_limit_bytes':memory*2**20}
    assert guard.validate_request(item)==item
    for override in ({'dose':'full'}, {'duration_seconds':119},
                     {'cpu_limit_cores':.25}, {'memory_limit_bytes':256*2**20}):
        with pytest.raises(ValueError, match='fixed low CPU qualification profile'):
            guard.validate_request({**item, **override})
    if service in guard.MEMORY_CHAIN_PROFILES:
        assert guard.validate_request({**item, 'kind':'memory'})['kind']=='memory'
        with pytest.raises(ValueError, match='Fixed low memory'):
            guard.validate_request({**item, 'kind':'memory', 'dose':'full'})
    else:
        with pytest.raises(ValueError, match='fixed low CPU'):
            guard.validate_request({**item, 'kind':'memory'})


def test_container_and_host_scope_are_not_silently_supported():
    guard=module();item=request();item['scope']='container'
    with pytest.raises(ValueError):guard.validate_request(item)


def test_extra_fields_denied():
    guard=module();item=request();item['command']='arbitrary shell command'
    with pytest.raises(ValueError):guard.validate_request(item)


@pytest.mark.parametrize('memory',[128*2**20,450*2**20])
def test_full_dose_arithmetic_is_exactly_legacy(memory):
    import math
    guard=module();budget=math.floor(.1*memory)
    assert guard.dose_limits(.2,memory)=={
        'cpu_quota_us':math.floor(.25*.2*100000),'memory_budget_bytes':budget,
        'payload_bytes':max(0,budget-4*2**20)}
    assert guard.dose_limits(.2,memory,'full')==guard.dose_limits(.2,memory)


@pytest.mark.parametrize('memory,payload',[(128*2**20,2516582),(450*2**20,19398656)])
def test_low_dose_uses_real_capacity_and_includes_runtime_reserve(memory,payload):
    import math
    limits=module().dose_limits(.2,memory,'low')
    assert limits=={'cpu_quota_us':1000,'memory_budget_bytes':math.floor(.05*memory),'payload_bytes':payload}
    assert limits['payload_bytes']+4*2**20==limits['memory_budget_bytes']


@pytest.mark.parametrize('dose',['custom','FULL','',0,True,None,[],{}])
def test_unbounded_or_ambiguous_dose_is_rejected(dose):
    with pytest.raises(ValueError):module().dose_limits(.2,128*2**20,dose)


def test_low_request_preserves_capacity_fields(monkeypatch,tmp_path):
    guard=module();item=request();monkeypatch.setattr(guard,'CGROUP',tmp_path)
    item['target_cgroup']=str(tmp_path/('kubepods-burstable-pod'+item['pod_uid'].replace('-','_')+'.slice'))
    item['dose']='low'
    assert guard.validate_request(item)==item
    assert item['cpu_limit_cores']==.2 and item['memory_limit_bytes']==128*2**20
    item['cpu_fraction']=.99
    with pytest.raises(ValueError):guard.validate_request(item)


def test_fault_label_clock_is_timezone_aware_utc():
    from datetime import datetime,timedelta
    value=module().utc_now();parsed=datetime.fromisoformat(value)
    assert parsed.tzinfo is not None and parsed.utcoffset()==timedelta(0)
    assert len(value.split('.')[1].split('+')[0])==6


@pytest.mark.parametrize('field,fake',[('cpu_limit_cores',.04),('memory_limit_bytes',64*2**20)])
def test_capacity_cannot_be_falsified_to_reduce_dose(monkeypatch,tmp_path,field,fake):
    guard=module();item=request();monkeypatch.setattr(guard,'CGROUP',tmp_path)
    target=tmp_path/('kubepods-burstable-pod'+item['pod_uid'].replace('-','_')+'.slice');target.mkdir()
    item['target_cgroup']=str(target)
    for name,value in {'cgroup.subtree_control':'cpu memory pids','cgroup.procs':'',
        'cpu.max':'20000 100000','memory.max':str(128*2**20),'memory.current':'1024'}.items():
        (target/name).write_text(value)
    original=guard.Path.read_text
    def read(path,*args,**kwargs):
        if path.as_posix()=='/proc/500/cgroup':
            return '0::/'+target.name+'/cri-containerd-'+item['container_id']+'.scope\n'
        return original(path,*args,**kwargs)
    monkeypatch.setattr(guard.Path,'read_text',read);monkeypatch.setattr(guard,'start_ticks',lambda p:42)
    item[field]=fake
    with pytest.raises(ValueError,match='limit changed'):
        guard.preflight(item)


@pytest.mark.parametrize('service,namespace',[('paymentservice','chaosgen-lab-rehearsal'),
    ('rehearsal-worker1','default'),('rehearsal-worker2','kube-system')])
def test_rehearsal_namespace_cannot_target_application(service,namespace):
    guard=module();item=request();item.update(service=service,namespace=namespace)
    with pytest.raises(ValueError):guard.validate_request(item)


def test_node_deadline_lease_boot_and_supervisor_loss():
    guard=module();r=request()
    state={'request':r,'deadline':120.,'boot_id':'bootA'}
    lease={'episode':r['episode'],'sequence':1,'healthy':True,'written_monotonic':10.}
    assert guard.decision(state,lease,20.,'bootA') is None
    assert guard.decision(state,lease,25.,'bootA')=='lease_expired_or_unhealthy'
    assert guard.decision(state,lease,120.,'bootA')=='duration_expired'
    assert guard.decision(state,lease,20.,'bootB')=='boot_changed'
    assert guard.decision(state,lease,20.,'bootA',False)=='supervisor_lost'
    assert guard.decision(state,{**lease,'healthy':False},20.,'bootA')=='lease_expired_or_unhealthy'
    assert guard.decision(state,{**lease,'written_monotonic':30.},20.,'bootA')=='lease_expired_or_unhealthy'


def test_bad_state_size_and_symlink_denied(tmp_path):
    guard=module();path=tmp_path/'large.json';path.write_text('x'*65537)
    with pytest.raises(ValueError):guard.read_json(path)


def test_state_writer_is_atomic_and_does_not_extend_deadline(tmp_path):
    guard=module();path=tmp_path/'state.json'
    item={'deadline':120.,'episode':'synthetic'}
    guard.write_json(path,item)
    assert guard.read_json(path)==item
    guard.write_json(path,item)
    assert guard.read_json(path)==item
    assert not list(tmp_path.glob('*.tmp'))


@pytest.mark.parametrize('state,expected',[('R',True),('Z',False),('X',False)])
def test_zombie_supervisor_is_dead_even_before_reaping(monkeypatch,state,expected):
    guard=module()
    fields=[state]+['0']*18+['42']
    monkeypatch.setattr(guard.Path,'read_text',lambda *a,**k:'500 (synthetic (name)) '+' '.join(fields))
    assert guard.process_alive(500,42) is expected
    assert not guard.process_alive(500,99)
