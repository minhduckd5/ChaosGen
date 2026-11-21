import hashlib
import json

import numpy as np
import pandas as pd
import pytest

from chaosgen.ml import lab_local_bundle as b
from chaosgen.evaluation.local_numeric import CHANNELS


def healthy():
    random=np.random.default_rng(42)
    fitting,calibration={},{}
    for service in b.SERVICES:
        fitting[service]=pd.DataFrame(random.normal(size=(30,len(b.COLUMNS))),
            columns=b.COLUMNS,index=pd.date_range('2026-10-01',periods=30,freq='60s',tz='UTC'))
        calibration[service]=pd.DataFrame(random.normal(size=(60,len(b.COLUMNS))),
            columns=b.COLUMNS,index=pd.date_range('2026-10-01T01:00Z',periods=60,freq='60s'))
    return fitting,calibration,{s:{'uid':'synthetic-'+s} for s in b.SERVICES}


def test_export_replays_exactly_and_preserves_unknown(tmp_path,monkeypatch):
    fit,cal,bindings=healthy()
    bundle=b.train(fit,cal,bindings,{'provenance':'synthetic_fixture'})
    target=tmp_path/'bundle'
    pin=b.export(bundle,target)
    restored=b.load(target,manifest_sha256=pin)
    # Inference and loading must never fit/recalibrate.
    monkeypatch.setattr(b,'_fit',lambda *a,**k:pytest.fail('Inference attempted fitting'))
    monkeypatch.setattr(b,'calibrate',lambda *a,**k:pytest.fail('Inference attempted calibration'))
    for service in b.SERVICES:
        frame=cal[service].copy()
        frame.iloc[0,0]=np.nan
        before=b.score(bundle,frame,service=service,binding=bindings[service])
        after=b.score(restored,frame,service=service,binding=bindings[service])
        pd.testing.assert_frame_equal(before,after,check_exact=True)
        assert before.iloc[0]['status']=='UNKNOWN'
        assert not before.iloc[0]['isolation_forest__alarm']
        assert bundle['thresholds']['isolation_forest']['observed_exceedance']<=.02
    with pytest.raises(FileExistsError):b.export(bundle,target)


@pytest.mark.parametrize('kind',['artifact','manifest','runtime'])
def test_tamper_or_runtime_mismatch_denied_before_deserialization(tmp_path,monkeypatch,kind):
    fit,cal,bindings=healthy()
    bundle=b.train(fit,cal,bindings,{})
    out=tmp_path/'bundle'
    pin=b.export(bundle,out)
    monkeypatch.setattr(b.joblib,'load',lambda *a,**k:pytest.fail('Unverified pickle loaded'))
    if kind=='artifact':(out/'bundle.joblib').write_bytes(b'wrong')
    if kind=='manifest':pin='0'*64
    if kind=='runtime':monkeypatch.setattr(b,'versions',lambda:{'incompatible':'runtime'})
    with pytest.raises(ValueError):b.load(out,manifest_sha256=pin)


def test_scope_and_changed_column_meaning_denied():
    fit,cal,bindings=healthy()
    bundle=b.train(fit,cal,bindings,{})
    service=b.SERVICES[0]
    with pytest.raises(ValueError):b.score(bundle,cal[service],service=service,binding={'uid':'other'})
    with pytest.raises(ValueError):b.score(bundle,cal[service].iloc[:,::-1],service=service,binding=bindings[service])
    bundle['contract']={**bundle['contract'],'cadence_seconds':30}
    with pytest.raises(ValueError):b.score(bundle,cal[service],service=service,binding=bindings[service])


def test_pod_root_cpu_round_trip_rejects_application_scope_and_public_rows(tmp_path):
    fit, cal, bindings = healthy()
    for split in (fit, cal):
        for service, frame in split.items():
            split[service] = frame.iloc[:, :len(b.CPU_COLUMNS)].set_axis(b.CPU_COLUMNS, axis=1)
    options = dict(service_inventory=b.SERVICES, cpu_only=True, pod_root_cpu=True)
    with pytest.raises(ValueError, match='local CPU-only'):
        b.train(fit, cal, bindings, {}, public_cpu=np.zeros((1, len(b.CPU_COLUMNS))), **options)
    bundle = b.train(fit, cal, bindings, {}, **options)
    pin = b.export(bundle, tmp_path/'pod-root')
    restored = b.load(tmp_path/'pod-root', manifest_sha256=pin)
    service = b.SERVICES[0]
    args = dict(service=service, binding=bindings[service])
    with pytest.raises(ValueError, match='UNSUPPORTED_PROFILE'):
        b.score(restored, cal[service], domain=b.CPU_CONTRACT['version'], **args)
    domain = b.POD_ROOT_CPU_CONTRACT['version']
    pd.testing.assert_frame_equal(b.score(bundle, cal[service], domain=domain, **args),
                                  b.score(restored, cal[service], domain=domain, **args), check_exact=True)


def test_bad_calibration_rejected_before_any_learning(monkeypatch):
    fit,cal,bindings=healthy()
    cal[b.SERVICES[-1]].iloc[0,0]=np.nan
    monkeypatch.setattr(b,'_fit',lambda *a,**k:pytest.fail('Partial learning before validation'))
    with pytest.raises(ValueError):b.train(fit,cal,bindings,{})


def test_overlap_rejected_before_learning(monkeypatch):
    fit,cal,bindings=healthy()
    cal[b.SERVICES[0]].index=pd.date_range('2026-10-01',periods=60,freq='60s',tz='UTC')
    monkeypatch.setattr(b,'_fit',lambda *a,**k:pytest.fail('Learning before split validation'))
    with pytest.raises(ValueError):b.train(fit,cal,bindings,{})


def test_resource_rolling_keeps_spike_zero_and_gap():
    raw=pd.DataFrame(0.,index=pd.date_range('2026-10-01',periods=15,freq='60s',tz='UTC'),columns=CHANNELS)
    raw.iloc[7,0]=1000.
    raw.iloc[10,0]=np.nan
    frame=b.features(raw)
    assert frame.iloc[7]['lab_resource__cpu_usage_system__p95']>0
    assert frame.iloc[5]['lab_resource__cpu_usage_system__mean']==0
    assert frame.iloc[11]['lab_resource__cpu_usage_system__mean__missing']==1
    assert tuple(frame.columns[:28])==b.COLUMNS


def test_inventory_bundle_scores_all_twelve_services_after_reload(tmp_path):
    fit, cal, bindings = healthy()
    reference = b.SERVICES[0]
    for service in ('adservice', 'cartservice', 'checkoutservice', 'currencyservice',
                    'emailservice', 'frontend', 'loadgenerator', 'redis-cart'):
        fit[service] = fit[reference].copy()
        cal[service] = cal[reference].copy()
        bindings[service] = {'uid': 'synthetic-' + service}
    with pytest.raises(ValueError, match='Exact reviewed service inventory'):
        b.train(fit, cal, bindings, {}, service_inventory=tuple(bindings)[:-1])
    bundle = b.train(fit, cal, bindings, {}, service_inventory=sorted(bindings))
    out = tmp_path / 'bundle'
    restored = b.load(out, manifest_sha256=b.export(bundle, out))
    assert len(restored['support']) == 12
    for service in bindings:
        before = b.score(bundle, cal[service], service=service, binding=bindings[service])
        after = b.score(restored, cal[service], service=service, binding=bindings[service])
        pd.testing.assert_frame_equal(before, after, check_exact=True)
        assert (after['status'] == 'SCOREABLE').all()
        assert len([name for name in after if name.endswith('__alarm')]) == 3
