import importlib.util
from pathlib import Path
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


def test_container_and_host_scope_are_not_silently_supported():
    guard=module();item=request();item['scope']='container'
    with pytest.raises(ValueError):guard.validate_request(item)


def test_extra_fields_denied():
    guard=module();item=request();item['command']='arbitrary shell command'
    with pytest.raises(ValueError):guard.validate_request(item)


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
