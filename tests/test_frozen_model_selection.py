"""Invented validation/final aggregates; no model loading or lab access."""
import copy
import pytest
from chaosgen.evaluation.lab_model_selection import CANDIDATES, select_frozen_candidate


def fixtures():
    ids=['synthetic-'+str(i) for i in range(8)]
    protocol={'version':'lab-frozen-selection/2','current_reference':'isolation_forest',
        'minimum_evidence':{'episodes':8,'cpu_episodes':4,'memory_episodes':4,'coverage':.95,'healthy_hours':2},
        'minimum_recall_gain':.05}
    records=[]
    for n,h,f,c in zip(CANDIDATES,[2,6,3],[3,2,3],[100,50,100]):
        records.append({'candidate':n,'split':'validation','episode_ids':ids.copy(),
            'right_service_hits_5min':h,'healthy_incidents':f,'healthy_hours':2.,'coverage':1.,
            'coincidence_any_hits':c,'coincidence_assigned_hits':c//2,'coincidence_windows':5000,
            'healthy_cohort_sha256':'a'*64,'coincidence_plan_sha256':'b'*64,
            'median_delay_seconds':150.})
    return {'split':'validation','final_data_used':False,'episode_ids':ids,'final_episode_ids':['synthetic-final'],
        'cpu_episodes':4,'memory_episodes':4,'records':records},protocol


def test_offline_recommendation_requires_sensitivity_gain_without_false_alarm_regression():
    e,p=fixtures();r=select_frozen_candidate(e,p)
    assert r['selected']=='per_service_median_iqr' and r['action']=='OFFLINE_RECOMMENDATION_ONLY'
    assert not r['promotion_authorized'] and not r['runtime_selection_changed']
    e['records'][1]['healthy_incidents']=4
    assert select_frozen_candidate(e,p)['selected']=='pooled_median_iqr'
    e['records'][2]['healthy_incidents']=4
    assert select_frozen_candidate(e,p)['action']=='KEEP_CURRENT'


def test_seven_cells_cannot_bypass_existing_eight_cell_minimum():
    e,p=fixtures();e['episode_ids'].pop();e['memory_episodes']=3
    for r in e['records']:r['episode_ids']=e['episode_ids'].copy()
    assert select_frozen_candidate(e,p)['reason']=='INSUFFICIENT_VALIDATION_EVIDENCE'


@pytest.mark.parametrize('case',['final','mixed','overlap','different_cohort','nan','boolean','count','healthy_cohort'])
def test_final_or_invalid_evidence_is_rejected(case):
    e,p=fixtures()
    if case=='final':e['split']='final'
    elif case=='mixed':e['records'][0]['split']='final'
    elif case=='overlap':e['final_episode_ids']=e['episode_ids'][:1]
    elif case=='different_cohort':e['records'][0]['episode_ids']=['other']
    elif case=='nan':e['records'][0]['healthy_hours']=float('nan')
    elif case=='boolean':e['records'][0]['healthy_incidents']=True
    elif case=='healthy_cohort':e['records'][0]['healthy_cohort_sha256']='c'*64
    else:e['records'][0]['right_service_hits_5min']=9
    with pytest.raises(ValueError):select_frozen_candidate(e,p)


def test_tie_breaks_are_deterministic_and_low_coverage_keeps_current():
    e,p=fixtures();e['records'][2].update({k:copy.deepcopy(v) for k,v in e['records'][1].items()
                                      if k!='candidate'})
    assert select_frozen_candidate(e,p)['selected']=='per_service_median_iqr'
    e['records'][0]['coverage']=.5
    assert select_frozen_candidate(e,p)['action']=='KEEP_CURRENT'
