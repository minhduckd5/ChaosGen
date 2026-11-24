"""Mocked lock/worker responses only. No SSH or cluster access."""
import importlib.util
from pathlib import Path
import uuid

import pytest


def module():
    spec=importlib.util.spec_from_file_location('lab_maintenance_test',Path(__file__).parents[1]/'scripts/lab_guard_maintenance.py')
    result=importlib.util.module_from_spec(spec);spec.loader.exec_module(result)
    return result


@pytest.mark.parametrize('fault',['none','wrong_lock','wrong_identity','uncertain_barrier','other_worker_busy'])
def test_reconcile_only_releases_after_barrier_and_both_readbacks(monkeypatch,tmp_path,fault):
    m=module();identity={'episode':str(uuid.uuid4()),'service':'rehearsal-worker1'}
    held={'metadata':{'uid':'lock','resourceVersion':'2'},'data':{'phase':'active','episode':identity['episode'],'worker':'k3s-worker1'}}
    if fault=='wrong_lock':held['data']['episode']='different'
    monkeypatch.setattr(m.control,'kubectl',lambda *a:held)
    stored=dict(identity)
    if fault=='wrong_identity':stored['service']='other'
    calls=[]
    monkeypatch.setattr(m.control,'remote',lambda *a:{'state':{'request':stored},'stopped':True})
    monkeypatch.setattr(m,'node_action',lambda *a:{'episode':identity['episode'],'barrier_installed':fault!='uncertain_barrier','fault_scope_present':False})
    monkeypatch.setattr(m.control,'workers_clear',lambda:fault!='other_worker_busy')
    monkeypatch.setattr(m.control,'release',lambda *a,**k:calls.append('release'))
    if fault=='none':
        assert m.reconcile(identity,'k3s-worker1','0'*64,tmp_path/'result')['reconciled']
        assert calls==['release']
    else:
        with pytest.raises(ValueError):m.reconcile(identity,'k3s-worker1','0'*64,tmp_path/'result')
        assert not calls


def test_prearm_crash_requires_cancellation_barrier(monkeypatch,tmp_path):
    m=module();identity={'episode':str(uuid.uuid4())}
    held={'data':{'phase':'active','episode':identity['episode'],'worker':'k3s-worker2'}}
    monkeypatch.setattr(m.control,'kubectl',lambda *a:held)
    monkeypatch.setattr(m.control,'remote',lambda *a:{'state':None,'stopped':None})
    monkeypatch.setattr(m.control,'workers_clear',lambda:True)
    calls=[]
    def barrier(*args):calls.append('barrier');return {'episode':identity['episode'],'barrier_installed':True,'fault_scope_present':False}
    monkeypatch.setattr(m,'node_action',barrier)
    monkeypatch.setattr(m.control,'release',lambda *a,**k:calls.append('release'))
    m.reconcile(identity,'k3s-worker2','0'*64,tmp_path/'prearm')
    assert calls==['barrier','release']


@pytest.mark.parametrize('failure_node',[None,'k3s-worker1','k3s-worker2'])
def test_uninstall_holds_global_lock_on_partial_failure(monkeypatch,tmp_path,failure_node):
    m=module();calls=[]
    monkeypatch.setattr(m.control,'workers_clear',lambda:True)
    monkeypatch.setattr(m.control,'claim',lambda *a:{'owned':'lock'})
    monkeypatch.setattr(m.control,'release',lambda *a,**k:calls.append('release'))
    def action(node,*args):
        calls.append(node)
        if node==failure_node:raise RuntimeError('Simulated SSH failure')
        return {'uninstalled':True,'archive':'synthetic-audit-archive'}
    monkeypatch.setattr(m,'node_action',action)
    if failure_node:
        with pytest.raises(RuntimeError):m.uninstall('0'*64,tmp_path/'uninstall')
        assert 'release' not in calls
    else:
        assert m.uninstall('0'*64,tmp_path/'uninstall')['global_lock_released']
        assert calls==['k3s-worker1','k3s-worker2','release']
