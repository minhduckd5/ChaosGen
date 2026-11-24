"""Synthetic Gate B packs and history only; no SSH, Kubernetes or real models."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import uuid

import pytest


def module():
    spec=importlib.util.spec_from_file_location('first_light_test',Path(__file__).parents[1]/'scripts/run_lab_first_light.py')
    result=importlib.util.module_from_spec(spec);spec.loader.exec_module(result)
    return result


def fixture_pack(m,tmp_path):
    m.ROOT=tmp_path
    def file(name,value):
        p=tmp_path/name;p.parent.mkdir(parents=True,exist_ok=True)
        data=value if isinstance(value,bytes) else json.dumps(value).encode();p.write_bytes(data)
        return {'path':name,'sha256':hashlib.sha256(data).hexdigest()}
    code={name:file(name,b'isolated synthetic source')['sha256'] for name in
          ['scripts/lab_resource_guard.py','scripts/lab_safety_control.py','scripts/run_lab_first_light.py']}
    pin=code['scripts/lab_resource_guard.py'];uid=str(uuid.uuid4())
    i={'episode':str(uuid.uuid4()),'service':'shippingservice','kind':'cpu','duration_seconds':30,
       'cpu_limit_cores':.2,'memory_limit_bytes':128*2**20,'scope':'pod','namespace':'default','dose':'low',
       'pod_uid':uid,'container_id':'a'*64,'target_cgroup':'/sys/fs/cgroup/kubepods.slice/kubepods-burstable.slice/kubepods-burstable-pod'+uid.replace('-','_')+'.slice'}
    admission={'helper_source_sha256':pin,'services':{'shippingservice':{'profiles':{'low':{'cells':{'cpu':{'status':'ADMITTED_FIT_RULE_ONLY'}}}}}}}
    rehearsal={'passed':True,'helper_sha256':pin,'cases':[{'worker':node,'dose':dose,'case':case,'passed':True}
        for node in m.control.HOSTS for dose in ['full','low'] for case in ['cpu_expiry','memory_expiry','owner_stop']]}
    model=file('models/synthetic/bundle.joblib',b'not deserialized; synthetic bytes only')
    manifest={'artifact':'bundle.joblib','artifact_sha256':model['sha256'],
              'contract':{'version':'online-boutique-lab-pod-resource/1'},'bindings':{'shippingservice':{'uid':uid}}}
    mf=file('models/synthetic/manifest.json',manifest)
    return {'schema':'lab-gate-b-pack/1','node':'k3s-worker2','identity':i,'helper_sha256':pin,'code_sha256':code,
            'bundle':{'directory':'models/synthetic','manifest_sha256':mf['sha256']},
            'admission':file('docs/admission.json',admission),'rehearsal':file('docs/rehearsal.json',rehearsal),
            'recipe':file('docs/recipe.json',{'gates_b_c_d_preapproved':False,'row_calibration_budget':.02}),
            'label_schema':file('docs/labels.json',{'schema':'lab-fault-label-schema/1'})}


def test_default_preview_never_connects_or_deserializes(monkeypatch,tmp_path,capsys):
    m=module();pack=fixture_pack(m,tmp_path);path=tmp_path/'pack.json';path.write_text(json.dumps(pack))
    monkeypatch.setattr(m.control,'command',lambda *a,**k:pytest.fail('Preview cannot SSH or use kubectl'))
    monkeypatch.setattr(m.control,'get_json',lambda *a,**k:pytest.fail('Preview cannot query Prometheus'))
    monkeypatch.setattr(m,'execute',lambda *a:pytest.fail('Preview cannot execute'))
    monkeypatch.setattr(sys,'argv',['first-light','--pack',str(path),'--pack-sha256',hashlib.sha256(path.read_bytes()).hexdigest(),'--output',str(tmp_path/'output')])
    assert m.main()==0
    result=json.loads(capsys.readouterr().out);assert not result['execute'] and not result['network_accessed']
    assert not (tmp_path/'output').exists()


@pytest.mark.parametrize('field,value',[('duration_seconds',120),('dose','full'),('service','recommendationservice'),
    ('namespace','chaosgen-lab-rehearsal'),('scope','host'),('cpu_limit_cores',.04)])
def test_pack_cannot_expand_first_light_scope(tmp_path,field,value):
    m=module();pack=fixture_pack(m,tmp_path);pack['identity'][field]=value
    with pytest.raises(ValueError):m.validate_pack(pack)


@pytest.mark.parametrize('case',['helper_code','bundle_bytes','rehearsal_missing','label_schema'])
def test_missing_or_changed_evidence_denies_admission(tmp_path,case):
    m=module();pack=fixture_pack(m,tmp_path)
    if case=='helper_code':(tmp_path/'scripts/lab_resource_guard.py').write_bytes(b'changed')
    if case=='bundle_bytes':(tmp_path/'models/synthetic/bundle.joblib').write_bytes(b'changed')
    if case=='rehearsal_missing':(tmp_path/pack['rehearsal']['path']).unlink()
    if case=='label_schema':pack['label_schema']['path']='../outside.json'
    with pytest.raises((ValueError,OSError)):m.validate_pack(pack)


def test_actual_label_preserves_subminute_utc_and_monotonic_times():
    m=module();i={'episode':str(uuid.uuid4()),'service':'shippingservice','pod_uid':str(uuid.uuid4())}
    state={'started_info':{'onset_utc':'2026-10-25T03:03:07.123456+00:00','onset_monotonic':100.125},
           'stopped':{'removed_utc':'2026-10-25T03:03:37.123456+00:00','removed_monotonic':130.125}}
    result=m.labels(i,state);assert result['onset_utc']==state['started_info']['onset_utc']
    assert result['removed_monotonic']==130.125 and not result['counted']
    state['stopped']['removed_utc']='2026-10-25T03:03:40.123456+00:00'
    with pytest.raises(ValueError,match='clock stepped'):m.labels(i,state)


@pytest.mark.parametrize('case',['valid','missing_point','stale_clock','restart','rollout'])
def test_thirty_minute_admission_is_complete_and_fail_closed(monkeypatch,case):
    m=module();end=2000.;identity={'pod_uid':'fixture-uid','container_id':'fixture-container'}
    target={'uid':'fixture-uid','container_id':'fixture-container','ready':True,'restarts':1,'oom':False}
    def signals(tick):return {'p95':.02,'errors':0.,'traffic':3.,'count_clock':tick-10,'bucket_clock':tick-10,
        'kube_clock':tick-10,'ready':1.,'ready_count':12.,'count_support':4.,'bucket_support':4.}
    first={'signals':signals(end),'collected_at':end,'scrape_intervals':dict.fromkeys(m.control.SOURCES,30.),'target':target}
    monkeypatch.setattr(m.time,'time',lambda:end);monkeypatch.setattr(m.control,'snapshot',lambda *a:copy.deepcopy(first))
    def get_json(path,params):
        if path.endswith('query_range'):
            rows=[]
            for key in signals(end):
                values=[[end-1800+60*i,signals(end-1800+60*i)[key]] for i in range(31)]
                if case=='missing_point' and key=='traffic':values.pop()
                if case=='stale_clock' and key=='count_clock':values[5][1]-=100
                rows.append({'metric':{'signal':key},'values':values})
            return {'status':'success','data':{'resultType':'matrix','result':rows}}
        checks={'restarts':1 if case=='restart' else 0,'series':13 if case=='rollout' else 12,'support':60}
        return {'status':'success','data':{'resultType':'vector','result':[
            {'metric':{'signal':key},'value':[end,str(value)]} for key,value in checks.items()]}}
    monkeypatch.setattr(m.control,'get_json',get_json)
    if case=='valid':assert m.calm_history(identity,'k3s-worker2',first['scrape_intervals'])['validated_minute_snapshots']==31
    else:
        with pytest.raises(ValueError):m.calm_history(identity,'k3s-worker2',first['scrape_intervals'])
