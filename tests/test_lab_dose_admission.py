"""Synthetic fit-only admission; no saved telemetry or network access."""
import copy
import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
import pytest


def module():
    spec=importlib.util.spec_from_file_location('admission_test',Path(__file__).parents[1]/'scripts/admit_lab_doses.py')
    result=importlib.util.module_from_spec(spec);spec.loader.exec_module(result)
    return result


def fixture():
    index=pd.date_range('2026-10-21T03:03:00Z',periods=104,freq='min')
    names=['recommendationservice','paymentservice','productcatalogservice','shippingservice']
    frames={name:pd.DataFrame({'cpu_usage_total':.001+np.arange(104)*1e-7,
        'memory_usage':20*2**20+np.arange(104)*4096,
        'memory_working_set':10*2**20+np.arange(104)*4096},index=index,dtype=float) for name in names}
    caps={name:{'cpu_limit_cores':.2,'memory_limit_bytes':128*2**20} for name in names}
    fit=['2026-10-21T10:10:00+07:00','2026-10-21T10:40:00+07:00']
    return frames,fit,caps


def test_fit_only_dose_uses_touched_payload_and_both_headrooms():
    frames,fit,caps=fixture();r=module().admit_frames(frames,fit,caps)
    low=r['shippingservice']['profiles']['low']
    assert low['cells']['cpu']['bounded_dose']==.01
    assert low['cells']['memory']['bounded_dose']==2516582
    assert low['limits']['memory_budget_bytes']>low['cells']['memory']['bounded_dose']
    assert all(c['status']=='ADMITTED_FIT_RULE_ONLY' for c in low['cells'].values())
    assert r['shippingservice']['fit_only_statistics']['memory_usage']['rows']==30


def test_changing_calibration_and_nonfit_values_cannot_change_admission():
    frames,fit,caps=fixture();m=module();before=m.admit_frames(frames,fit,caps)
    changed=copy.deepcopy(frames)
    for frame in changed.values():
        outside=(frame.index<pd.Timestamp(fit[0]))|(frame.index>=pd.Timestamp(fit[1]))
        frame.loc[outside]=1e20
    assert m.admit_frames(changed,fit,caps)==before


def test_valid_zero_constant_series_is_explicitly_unavailable_for_resolution():
    frames,fit,caps=fixture()
    for frame in frames.values():frame[:]=0.
    r=module().admit_frames(frames,fit,caps)
    for cell in r['shippingservice']['profiles']['low']['cells'].values():
        assert cell['fit_p95_minus_p05']==0.
        assert cell['status']=='UNAVAILABLE'
        assert cell['reasons']==['CONSTANT_FIT_RESOLUTION_UNCONFIRMED']


@pytest.mark.parametrize('value',[float('nan'),float('inf'),-1.])
def test_invalid_fit_data_never_becomes_zero(value):
    frames,fit,caps=fixture();frames['shippingservice'].iloc[10,0]=value
    with pytest.raises(ValueError,match='Nonfinite/missing/negative'):
        module().admit_frames(frames,fit,caps)


def test_gap_is_not_hidden_by_an_extra_out_of_window_row():
    frames,fit,caps=fixture();frames['shippingservice']=frames['shippingservice'].drop(frames['shippingservice'].index[10])
    with pytest.raises(ValueError,match='Incomplete ordered fit support'):
        module().admit_frames(frames,fit,caps)


def test_dose_does_not_increase_to_force_admission():
    frames,fit,caps=fixture();frames['shippingservice']['memory_usage']=120*2**20
    r=module().admit_frames(frames,fit,caps)['shippingservice']['profiles']['low']
    assert r['cpu_dose_cores']==.01 and r['limits']['memory_budget_bytes']==6710886
    assert all('INSUFFICIENT_80PCT_HEADROOM' in c['reasons'] for c in r['cells'].values())
