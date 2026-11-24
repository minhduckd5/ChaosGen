"""Invented numeric support only; no retained lab scores or network."""
import importlib.util
from pathlib import Path
import json

import numpy as np
import pytest


def module():
    path = Path(__file__).resolve().parents[1]/'scripts/score_frozen_gate_c.py'
    spec = importlib.util.spec_from_file_location('frozen_scoring_test', path)
    value = importlib.util.module_from_spec(spec); spec.loader.exec_module(value)
    return value


def test_physical_conversion_matches_frozen_training_endpoint_arithmetic():
    m = module(); data = {r:{} for r in ['resources','resources_clock','network','network_clock']}
    binding = {'pod':'synthetic-pod','namespace':'default','node':'synthetic-node','pod_cgroup_id':'synthetic-cgroup'}
    for metric in m.METRICS:
        role = 'network' if metric.startswith('container_network') else 'resources'
        labels = {'pod':binding['pod'],'namespace':'default','node':binding['node'],
                  'source_metric':metric,'id':binding['pod_cgroup_id']}
        key = json.dumps(labels,sort_keys=True)
        data[role][key] = {'metric':labels,'values':{0:10,60:130,120:250}}
        data[role+'_clock'][key] = {'metric':labels,'values':{0:0,60:60,120:120}}
    frame = m.physical(data,binding,0,120)
    assert frame.iloc[0,0] == 2 and frame.iloc[0,3] == 130
    assert frame.index[0].timestamp() == 0
    key = next(iter(data['resources']))
    data['resources'][key]['values'][120] = 0
    assert np.isnan(m.physical(data,binding,0,120).iloc[1,0])
    data['resources'][key]['values'].pop(60)
    assert np.isnan(m.physical(data,binding,0,120).iloc[0,0])


def rows(services=('right','wrong'),alarm=True):
    return [{'entity':s,'bin_start':t,'exceeds':alarm,'score':1.0} for s in services for t in range(0,960,60)]


def label():
    return {'episode':'synthetic','service':'right','onset_utc':'1970-01-01T00:00:01+00:00'}


def test_post_onset_confirmation_does_not_use_partial_or_preonset_bin():
    m = module(); data = rows(services=('right',))
    result = m.detection(data,label(),960)['matched_service']
    assert result['windows']['300']['detected'] is True
    assert result['windows']['300']['confirmation_delay_seconds'] == 179
    assert len(result['events']) == 1


def test_incomplete_horizon_missing_support_and_wrong_service_are_not_misses():
    m = module(); data = rows(services=('right',),alarm=False)
    result = m.detection(data,label(),180)['matched_service']
    assert result['windows']['300']['detected'] is None
    data[2]['exceeds'] = None
    result = m.detection(data,label(),960)['matched_service']
    assert result['windows']['300']['status'] == 'UNKNOWN_MISSING_SUPPORT'
    data = rows(services=('right','wrong'))
    for r in data:
        if r['entity'] == 'right':r['exceeds'] = False
    result = m.detection(data,label(),960)
    assert result['matched_service']['windows']['300']['detected'] is False
    assert result['any_service']['events'][0]['entity'] == 'wrong'


def test_gap_resets_confirmation_and_simultaneous_incidents_group_once():
    from chaosgen.evaluation.adaptive_benchmark import measure_bins
    from chaosgen.evaluation.eadro_followup import group_incidents
    data = [{'entity':'right','bin_start':t,'exceeds':e} for t,e in [(0,True),(60,None),(120,True),(180,True)]]
    events = measure_bins(data)['events']
    assert events == [{'entity':'right','confirmed_at':240}]
    assert len(group_incidents(events+[{'entity':'wrong','confirmed_at':240}])) == 1


def test_healthy_coincidence_uses_same_plan_and_two_complete_bins():
    m = module(); services=['a','b','c','d']
    data = [{'entity':s,'bin_start':t,'exceeds':True,'score':1.0} for s in services for t in range(0,720,60)]
    result = m.healthy_metrics(data,0,720,services)
    assert result['coincidence']['eligible_windows'] == 5000
    assert result['coincidence']['any_service_rate'] == result['coincidence']['assigned_service_rate'] == 1
    assert len(result['grouped_incidents']) == 1
    assert result['grouped_false_incidents_per_complete_wall_hour'] == 5


def test_verification_refuses_changed_input(tmp_path,monkeypatch):
    m = module(); monkeypatch.setattr(m,'ROOT',tmp_path)
    p=tmp_path/'input.json';p.write_text('{}')
    with pytest.raises(ValueError):m.verify({'path':'input.json','sha256':'0'*64})


def test_driver_projects_predictors_and_excludes_quality_masks(tmp_path,monkeypatch):
    import pandas as pd
    from chaosgen.ml import lab_local_bundle as lab
    m=module();index=pd.date_range('2026-01-01',periods=3,freq='min',tz='UTC')
    features=pd.DataFrame(0.,index=index,columns=[*lab.COLUMNS,'quality__missing'])
    monkeypatch.setattr(m,'matrices',lambda *a:{})
    monkeypatch.setattr(m,'physical',lambda *a:None)
    monkeypatch.setattr(lab,'features',lambda *a:features)
    def score(bundle,frame,**kwargs):
        assert tuple(frame.columns)==lab.COLUMNS
        result=pd.DataFrame({'status':['SCOREABLE']*3},index=index)
        for detector in m.DETECTORS:
            result[detector]=0.;result[detector+'__alarm']=False
        return result
    monkeypatch.setattr(lab,'score',score)
    result=m.score_dataset({'bindings':{s:{} for s in lab.SERVICES}},tmp_path,0,180,tmp_path,[])
    assert all(len(rows)==12 for rows in result.values())
