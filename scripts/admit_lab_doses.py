"""Fit-only Pod-resource dose admission. No model scoring, fitting or network."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]


def load_script(name):
    spec=importlib.util.spec_from_file_location('dose_'+name,ROOT/'scripts'/(name+'.py'))
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def admit_frames(physical,fit_bounds,capacities):
    import numpy as np
    import pandas as pd
    guard=load_script('lab_resource_guard')
    if set(physical)!=set(capacities) or len(physical)!=4:raise ValueError('Exactly four bound services required')
    start,end=map(pd.Timestamp,fit_bounds)
    if start.tzinfo is None or end.tzinfo is None or (end-start).total_seconds()!=1800:
        raise ValueError('Explicit timezone-aware30-minute fit portion required')
    start,end=start.tz_convert('UTC'),end.tz_convert('UTC')
    output={}
    def stats(values):
        changes=np.abs(np.diff(values));positive=changes[changes>0]
        return {'rows':len(values),'p05':float(np.quantile(values,.05)),
                'p95':float(np.quantile(values,.95)),'maximum':float(np.max(values)),
                'observed_min_positive_change':None if not len(positive) else float(np.min(positive))}
    for service,frame in physical.items():
        fit=frame.loc[(frame.index>=start)&(frame.index<end)]
        if len(fit)!=30 or fit.index.has_duplicates or not fit.index.is_monotonic_increasing:
            raise ValueError('Incomplete ordered fit support')
        expected=pd.date_range(start,periods=30,freq='min')
        if not fit.index.equals(expected):raise ValueError('Fit grid mismatch')
        signals={key:fit[key].to_numpy(dtype=float) for key in ['cpu_usage_total','memory_usage','memory_working_set']}
        if any(not np.isfinite(values).all() or (values<0).any() for values in signals.values()):
            raise ValueError('Nonfinite/missing/negative fit support; never fill')
        summary={name:stats(values) for name,values in signals.items()}
        cpu=summary['cpu_usage_total'];memory=summary['memory_working_set'];usage=summary['memory_usage']
        cpu_spread=cpu['p95']-cpu['p05'];memory_spread=memory['p95']-memory['p05']
        cap=capacities[service];profiles={}
        for dose in ['full','low']:
            limits=guard.dose_limits(cap['cpu_limit_cores'],cap['memory_limit_bytes'],dose)
            cpu_dose=limits['cpu_quota_us']/100000
            headroom=(cpu['maximum']+cpu_dose<=.8*cap['cpu_limit_cores'] and
                      usage['maximum']+limits['memory_budget_bytes']<=.8*cap['memory_limit_bytes'])
            cells={}
            for kind,amount,spread,signal in [('cpu',cpu_dose,cpu_spread,cpu),
                                             ('memory',limits['payload_bytes'],memory_spread,memory)]:
                proxy=signal['observed_min_positive_change']
                reasons=[]
                if amount<=0:reasons.append('NO_POSITIVE_PAYLOAD')
                if not amount>2*spread:reasons.append('DOSE_NOT_ABOVE_TWICE_FIT_SPREAD')
                if proxy is None:reasons.append('CONSTANT_FIT_RESOLUTION_UNCONFIRMED')
                elif amount<=proxy:reasons.append('DOSE_NOT_ABOVE_OBSERVED_STEP')
                if not headroom:reasons.append('INSUFFICIENT_80PCT_HEADROOM')
                cells[kind]={'status':'UNAVAILABLE' if reasons else 'ADMITTED_FIT_RULE_ONLY',
                             'reasons':reasons,'bounded_dose':amount,'fit_p95_minus_p05':spread,
                             'observed_step_proxy':proxy,'headroom_passed':headroom}
            profiles[dose]={'limits':limits,'cpu_dose_cores':cpu_dose,'cells':cells}
        output[service]={'fit_only_statistics':summary,'capacity':cap,'profiles':profiles}
    return output


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ['review','pod-resources','preflight']:
        parser.add_argument('--'+name,type=Path,required=True)
        parser.add_argument('--'+name+'-sha256',required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--export',type=Path,required=True)
    parser.add_argument('--exclusions',type=Path,required=True)
    parser.add_argument('--dependencies',type=Path,action='append',required=True)
    args=parser.parse_args()
    if args.output.exists():parser.error('Output exists; never overwrite admission evidence')
    if any(not p.is_dir() or p.name!='site-packages' for p in args.dependencies):parser.error('Existing dependency directories required')
    loaded={};pins={}
    for name in ['review','pod_resources','preflight']:
        data=getattr(args,name).read_bytes();pin=hashlib.sha256(data).hexdigest()
        if pin!=getattr(args,name+'_sha256'):parser.error('Input pin mismatch: '+name)
        loaded[name]=json.loads(data);pins[name]=pin
    review,pod,preflight=(loaded[k] for k in ['review','pod_resources','preflight'])
    if hashlib.sha256(args.exclusions.read_bytes()).hexdigest()!=review.get('exclusions_sha256'):
        parser.error('Current reviewed exclusion ledger pin required')
    if review['model_scoring'] or review['live_access'] or not review['selected_portions']:
        parser.error('Pinned saved-data review required')
    if pod['review_sha256']!=pins['review']:parser.error('Pod supplement/review mismatch')
    capacities={}
    for node in preflight['nodes']:
        for target in node['targets']:
            request=target['request'];service=request['service']
            if service in capacities or request['scope']!='pod' or not target['eligible']:
                parser.error('Unqualified or ambiguous capacity evidence')
            capacities[service]={k:request[k] for k in ['cpu_limit_cores','memory_limit_bytes']}
    def denied(event,values):
        if event in {'socket.__new__','socket.connect','socket.bind','socket.getaddrinfo'}:
            raise PermissionError('Network denied during fit-only admission')
    sys.addaudithook(denied)
    sys.path[:0]=[str(ROOT),*[str(p.resolve()) for p in args.dependencies]]
    train=load_script('train_lab_local_bundle');guard=load_script('lab_resource_guard')
    physical,bindings,inputs=train.prepare_physical(review,pod,args.export)
    for service,binding in bindings.items():
        matches=[t['request'] for n in preflight['nodes'] for t in n['targets'] if t['request']['service']==service]
        if len(matches)!=1 or matches[0]['pod_uid']!=binding['uid']:
            raise ValueError('Capacity observation/fit Pod binding mismatch')
        declared=guard.dose_limits(**capacities[service])
        old=review['selected_fit_dose_checks'][service]
        if (declared['cpu_quota_us']/100000!=old['cpu_proposed_dose_cores'] or
                declared['memory_budget_bytes']!=old['memory_proposed_dose_bytes']):
            raise ValueError('Historical fit limits differ from declared capacity')
    result={'schema':'lab-fit-only-dose-admission/1','input_pins':pins,
            'fit':review['selected_portions']['learning']['fit'],'bindings':bindings,
            'raw_input_pins':inputs,'helper_source_sha256':hashlib.sha256((ROOT/'scripts/lab_resource_guard.py').read_bytes()).hexdigest(),
            'services':admit_frames(physical,review['selected_portions']['learning']['fit'],capacities),
            'model_scores_used':False,'calibration_used_for_dose_selection':False,'evaluation_used':False,'faults_used':False,
            'live_access':False,'measurement_note':'Observed minimum positive fit change is an empirical resolution proxy, not independent instrument calibration; constant series remain unavailable.',
            'runtime_admission_still_required':True}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open('x',encoding='utf-8') as stream:json.dump(result,stream,indent=2,allow_nan=False);stream.write('\n')
    print(json.dumps({'output':str(args.output),'fit_only':True,'services':{
        s:{d:{k:c['status'] for k,c in p['cells'].items()} for d,p in v['profiles'].items()}
        for s,v in result['services'].items()}}))


if __name__=='__main__':main()
