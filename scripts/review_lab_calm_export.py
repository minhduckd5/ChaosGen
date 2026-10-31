"""Offline eligibility review of the one approved numeric lab export; no model imports."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

EXPORT = Path('H:/Project/.web/microservices-demo-1/local/observability-fetch/exports/7d-20261023T024200Z-baseline-candidate-aggregates')
LOCAL = timezone(timedelta(hours=7))
CUTOFF = int(datetime(2026, 10, 17, tzinfo=LOCAL).timestamp())
TARGETS = {'recommendationservice':'k3s-worker1', 'paymentservice':'k3s-worker1',
           'productcatalogservice':'k3s-worker2', 'shippingservice':'k3s-worker2'}
QUERIES = {'container_resources','container_network','container_limits',
           'container_lifecycle','pod_identity','pod_owner','replicaset_owner','deployment_state',
           'http_server_request_duration_seconds','scrape_up'}
CLOCKS = {'container_resources','container_network','container_limits',
          'container_lifecycle','deployment_state','http_server_request_duration_seconds'}


def local(tick):
    return datetime.fromtimestamp(tick, LOCAL).isoformat()


def quantile(buckets, count):
    if not buckets or not math.isfinite(count) or count <= 0 or buckets[-1][0] != math.inf:
        raise ValueError('unsupported_histogram')
    if not math.isclose(buckets[-1][1], count, rel_tol=1e-8, abs_tol=1e-6):
        raise ValueError('bucket_count_mismatch')
    previous_bound, previous_count = 0., 0.
    answer = None
    for bound, value in buckets:
        if value < previous_count or not math.isfinite(value) or value < 0:
            raise ValueError('invalid_bucket')
        if answer is None and value >= .95 * count and value > previous_count:
            if not math.isfinite(bound):
                raise ValueError('unbounded_quantile')
            answer = previous_bound + (bound-previous_bound)*(.95*count-previous_count)/(value-previous_count)
        previous_bound, previous_count = bound, value
    if answer is None:
        raise ValueError('empty_histogram')
    return answer


def stretches(ticks):
    runs=[]
    for tick in sorted(ticks):
        if not runs or tick != runs[-1][1]+60:
            runs.append([tick-60,tick])
        else:
            runs[-1][1]=tick
    return runs


def percentile(values, p):
    values=sorted(values)
    index=(len(values)-1)*p
    lower=int(index)
    upper=min(lower+1,len(values)-1)
    return values[lower]+(values[upper]-values[lower])*(index-lower)


def select_recent(candidates, session_start, export_end):
    if session_start is None:
        return None
    if session_start.tzinfo is None or session_start.second or session_start.microsecond:
        raise ValueError('timezone_aware_minute_session_start_required')
    anchor=session_start.astimezone(LOCAL)
    earliest=max(CUTOFF,int(anchor.timestamp())-7*86400)
    def eligible(start, duration):
        return (start>=earliest and start+duration<=min(export_end,int(anchor.timestamp()))
                and any(c['start_epoch']<=start and c['end_epoch']>=start+duration for c in candidates))
    for eval_day in range(1,8):
        b=int((anchor-timedelta(days=eval_day)).timestamp())
        if not eligible(b,7620): continue
        for fit_day in range(eval_day+1,8):
            a=int((anchor-timedelta(days=fit_day)).timestamp())
            if not eligible(a,6240) or a+6240+420>b: continue
            return {'learning':{'start':local(a),'end':local(a+6240),
                'warmup':[local(a),local(a+420)],'fit':[local(a+420),local(a+2220)],
                'purge':[local(a+2220),local(a+2640)],'calibration':[local(a+2640),local(a+6240)]},
                'healthy_evaluation':{'start':local(b),'end':local(b+7620),
                'warmup':[local(b),local(b+420)],'evaluate':[local(b+420),local(b+7620)]}}
    return None


def self_test():
    assert math.isclose(quantile([(1.,100.),(math.inf,100.)],100.),.95)
    for buckets,count in [([(1.,10.)],10.), ([(1.,20.),(math.inf,10.)],10.),
                          ([(1.,0.),(math.inf,10.)],10.)]:
        try: quantile(buckets,count)
        except ValueError: pass
        else: raise AssertionError('bad histogram accepted')
    assert stretches([60,120,240]) == [[0,120],[180,240]]
    assert local(CUTOFF) == '2026-10-17T00:00:00+07:00'
    assert percentile([0.,10.],.5)==5.
    anchor=datetime(2026,10,23,15,14,tzinfo=LOCAL)
    full=[{'start_epoch':CUTOFF,'end_epoch':int(anchor.timestamp())}]
    pair=select_recent(full,anchor,int(anchor.timestamp()))
    assert pair['healthy_evaluation']['start']=='2026-10-22T15:14:00+07:00'
    assert pair['learning']['start']=='2026-10-21T15:14:00+07:00'
    assert select_recent([],anchor,int(anchor.timestamp())) is None
    assert select_recent(full,None,int(anchor.timestamp())) is None
    # Data ending before the latest candidate is complete must choose an earlier day.
    earlier=select_recent(full,anchor,int(datetime(2026,10,22,16,tzinfo=LOCAL).timestamp()))
    assert earlier['healthy_evaluation']['start']=='2026-10-21T15:14:00+07:00'
    late=datetime(2026,11,10,15,14,tzinfo=LOCAL)
    assert select_recent(full,late,int(anchor.timestamp())) is None
    try: select_recent(full,anchor.replace(tzinfo=None),int(anchor.timestamp()))
    except ValueError: pass
    else: raise AssertionError('Naive session time accepted')
    global load
    original_load=load
    try:
        empty={q:{} for q in QUERIES | {q+'_sample_clock' for q in CLOCKS}}
        load=lambda: ({'end_epoch':CUTOFF+60,'_manifest_sha256':'0'*64},empty,0)
        result=review()
        assert result['selected_portions'] is None
        assert result['eligible_minute_bins']==0
        assert result['quality_rejected_bins_by_first_reason']=={'scrape_inventory_missing':1}
    finally:
        load=original_load
    print('PASS: p95 arithmetic, invalid histograms, gap isolation, timezone cutoff')


def load(export=EXPORT):
    export=Path(export)
    payload=(export/'manifest.json').read_bytes()
    manifest=json.loads(payload)
    manifest['_manifest_sha256']=hashlib.sha256(payload).hexdigest()
    data={q:{} for q in QUERIES | {q+'_sample_clock' for q in CLOCKS}}
    verified=0
    for entry in manifest['files']:
        path=(export/entry['path']).resolve()
        if not path.is_relative_to(export.resolve()): raise ValueError('out_of_scope_path')
        name=path.parent.name
        if name not in data: continue
        # Chunks entirely before the allowed support are not opened.
        if entry['end'] < CUTOFF: continue
        payload=path.read_bytes()
        if hashlib.sha256(payload).hexdigest()!=entry['sha256']: raise ValueError('hash_mismatch')
        verified+=1
        body=json.loads(payload)
        if body['data']['resultType']!='matrix': raise ValueError('numeric_matrix_required')
        for row in body['data']['result']:
            labels=row['metric']
            key=json.dumps(labels,sort_keys=True,separators=(',',':'))
            record=data[name].setdefault(key,{'labels':labels,'values':{}})
            for tick,value in row['values']:
                if tick < CUTOFF: continue
                if tick in record['values']: raise ValueError('duplicate_point')
                record['values'][int(tick)]=float(value)
    return manifest,data,verified


def exclusion_intervals(payload):
    record=json.loads(payload)
    if record['schema']!='manual-fault-exclusion-record/2' or not record['events']:
        raise ValueError('Explicit nonempty current exclusion ledger required')
    intervals=[]
    for event in record['events']:
        start,end=(event['conservative_exclude_'+name+'_epoch'] for name in ('start','end'))
        onset,removed=(datetime.fromisoformat(event['actual_label'][name]) for name in ('onset_utc','removed_utc'))
        if (any(type(v) not in (int,float) or not math.isfinite(v) for v in (start,end))
                or onset.tzinfo is None or removed.tzinfo is None or removed<onset
                or start>onset.timestamp()-420 or end<removed.timestamp()+840):
            raise ValueError('Unknown or insufficient fault exclusion support')
        intervals.append((start,end))
    return intervals


def support_excluded(tick,intervals):
    # Two one-minute endpoints can each refer to a source sample up to 90 seconds old.
    return any(tick-150<=end and tick>=start for start,end in intervals)


def review(session_start=None, *, export=None, exclusions=None):
    manifest,data,verified=load() if export is None else load(export)
    exclusion_bytes=None if exclusions is None else Path(exclusions).read_bytes()
    intervals=[] if exclusion_bytes is None else exclusion_intervals(exclusion_bytes)
    reasons=Counter()
    good=[]
    slis={}
    def fail(reason): raise ValueError(reason)
    def value(row,tick):
        val=row['values'].get(tick)
        if val is None or not math.isfinite(val): fail('missing_or_nonfinite')
        return val
    def rows(query,**labels):
        return [r for r in data[query].values() if all(r['labels'].get(k)==v for k,v in labels.items())]
    def one(query,**labels):
        matches=rows(query,**labels)
        if len(matches)!=1: fail('missing_or_ambiguous_series')
        return matches[0]
    def stable(row,tick):
        before,after=value(row,tick-60),value(row,tick)
        if before!=after: fail('restart_rollout_capacity_or_identity_change')
        return after
    required_resource={'container_cpu_usage_seconds_total','container_memory_working_set_bytes'}
    required_network={'container_network_receive_bytes_total','container_network_transmit_bytes_total'}
    for tick in range(CUTOFF+60,manifest['end_epoch']+1,60):
        try:
            if support_excluded(tick,intervals): fail('raw_support_overlaps_fault_exclusion')
            for query in CLOCKS:
                for row in data[query+'_sample_clock'].values():
                    for stamp in (tick-60,tick):
                        age=stamp-value(row,stamp)
                        if age < 0 or age > 90: fail('stale_source_clock')
            for row in data['scrape_up'].values():
                if stable(row,tick)!=1: fail('scrape_down')
            if len(data['scrape_up']) < 6: fail('scrape_inventory_missing')
            for row in data['container_lifecycle'].values():
                metric=row['labels'].get('source_metric')
                current=stable(row,tick)
                if metric=='kube_pod_container_status_ready' and current!=1: fail('not_ready')
            if len(rows('container_lifecycle',source_metric='kube_pod_container_status_ready'))!=12:
                fail('workload_inventory_missing')
            for row in data['deployment_state'].values():
                stable(row,tick)
                label=row['labels']
                if label.get('source_metric')=='kube_deployment_spec_replicas':
                    observed=one('deployment_state',deployment=label['deployment'],source_metric='kube_deployment_status_replicas_available')
                    if value(observed,tick)!=value(row,tick): fail('deployment_unavailable')
                if label.get('source_metric')=='kube_deployment_metadata_generation':
                    observed=one('deployment_state',deployment=label['deployment'],source_metric='kube_deployment_status_observed_generation')
                    if value(observed,tick)!=value(row,tick): fail('generation_unobserved')
            for service,node in TARGETS.items():
                identities=[r for r in rows('pod_identity',node=node) if r['labels'].get('pod','').startswith(service+'-')]
                if len(identities)!=1: fail('target_identity_missing_or_ambiguous')
                identity=identities[0]
                if stable(identity,tick)!=1: fail('identity_changed')
                pod=identity['labels']['pod']
                owner=one('pod_owner',pod=pod,uid=identity['labels']['uid'])
                if stable(owner,tick)!=1: fail('ownership_changed')
                deployment=one('replicaset_owner',replicaset=owner['labels']['owner_name'],owner_name=service,owner_kind='Deployment')
                if stable(deployment,tick)!=1: fail('deployment_ownership_changed')
                for query,metrics in [('container_resources',required_resource),('container_network',required_network)]:
                    for metric in metrics:
                        row=one(query,pod=pod,source_metric=metric)
                        if value(row,tick)<0 or value(row,tick-60)<0: fail('negative_resource')
                        if metric.endswith('_total') and value(row,tick)<value(row,tick-60): fail('counter_reset')
                for resource in ('cpu','memory'):
                    limit=one('container_limits',pod=pod,resource=resource,source_metric='kube_pod_container_resource_limits')
                    if stable(limit,tick)<=0: fail('invalid_capacity')
            hist=rows('http_server_request_duration_seconds',service_name='frontend')
            if not hist: fail('frontend_missing')
            count=errors=0.
            buckets={}
            statuses=set()
            for row in hist:
                labels=row['labels']
                delta=value(row,tick)-value(row,tick-60)
                if delta<0: fail('frontend_counter_reset')
                clock=one('http_server_request_duration_seconds_sample_clock',**labels)
                if value(clock,tick)<=value(clock,tick-60): fail('frontend_clock_not_advanced')
                metric=labels['source_metric']
                if metric.endswith('_count'):
                    status=labels.get('http_response_status_code','')
                    if not status.isdigit(): fail('http_status_unsupported')
                    statuses.add(status)
                    count+=delta
                    if status.startswith('5'): errors+=delta
                if metric.endswith('_bucket'):
                    bound=float(labels['le'])
                    buckets[bound]=buckets.get(bound,0.)+delta
            if not statuses or count<=0: fail('frontend_no_traffic')
            latency=quantile(sorted(buckets.items()),count)
            fraction=errors/count
            if latency>=1: fail('frontend_p95_at_least_1s')
            if fraction>=.01: fail('frontend_5xx_at_least_1pct')
            good.append(tick)
            slis[tick]=(latency,fraction,count/60)
        except ValueError as exc:
            reasons[str(exc)]+=1
    candidates=[]
    for start,end in stretches(good):
        minutes=(end-start)//60
        if minutes>=104:
            candidates.append({'start_epoch':start,'end_epoch':end,'start_local':local(start),
                               'end_local':local(end),'minutes':minutes,'fit_eligible':True,
                               'evaluation_eligible':minutes>=127})
    selected=select_recent(candidates,session_start,manifest['end_epoch'])
    dose_checks={}
    if selected:
        fit_start=int(datetime.fromisoformat(selected['learning']['fit'][0]).timestamp())
        fit_end=int(datetime.fromisoformat(selected['learning']['fit'][1]).timestamp())
        for service in TARGETS:
            identity=next(r for r in data['pod_identity'].values() if r['labels']['pod'].startswith(service+'-'))
            pod=identity['labels']['pod']
            cpu=one('container_resources',pod=pod,source_metric='container_cpu_usage_seconds_total')
            clock=one('container_resources_sample_clock',**cpu['labels'])
            memory=one('container_resources',pod=pod,source_metric='container_memory_working_set_bytes')
            usage=one('container_resources',pod=pod,source_metric='container_memory_usage_bytes')
            cpu_limit=one('container_limits',pod=pod,resource='cpu',source_metric='kube_pod_container_resource_limits')
            mem_limit=one('container_limits',pod=pod,resource='memory',source_metric='kube_pod_container_resource_limits')
            cpu_values=[]
            mem_values=[]
            usage_values=[]
            for tick in range(fit_start+60,fit_end+1,60):
                elapsed=value(clock,tick)-value(clock,tick-60)
                if elapsed<=0: fail('dose_cpu_clock_unsupported')
                cpu_values.append((value(cpu,tick)-value(cpu,tick-60))/elapsed)
                mem_values.append(value(memory,tick))
                usage_values.append(value(usage,tick))
            def stats(values):
                return {'rows':len(values),'p05':percentile(values,.05),'median':percentile(values,.5),
                        'p95':percentile(values,.95),'maximum':max(values)}
            cpu_dose=.25*value(cpu_limit,fit_end)
            mem_dose=math.floor(.1*value(mem_limit,fit_end))
            cpu_spread=percentile(cpu_values,.95)-percentile(cpu_values,.05)
            memory_spread=percentile(mem_values,.95)-percentile(mem_values,.05)
            dose_checks[service]={'source':'selected30-minute fit portion only','cpu_cores':stats(cpu_values),
                'memory_working_set_bytes':stats(mem_values),'memory_usage_bytes':stats(usage_values),
                'cpu_proposed_dose_cores':cpu_dose,'memory_proposed_dose_bytes':mem_dose,
                'cpu_dose_to_p95_p05_ratio':None if cpu_spread==0 else cpu_dose/cpu_spread,
                'memory_dose_to_p95_p05_ratio':None if memory_spread==0 else mem_dose/memory_spread,
                'cpu_exceeds_twice_p95_p05':cpu_dose>2*(percentile(cpu_values,.95)-percentile(cpu_values,.05)),
                'memory_exceeds_twice_p95_p05':mem_dose>2*(percentile(mem_values,.95)-percentile(mem_values,.05)),
                'cpu_headroom_below_80pct':max(cpu_values)+cpu_dose<=.8*value(cpu_limit,fit_end),
                'memory_headroom_below_80pct_excluding_injector_overhead':max(usage_values)+mem_dose<=.8*value(mem_limit,fit_end),
                'instrument_resolution_and_actuator_caps_verified':False,
                'network_dose_status':'DEFERRED_FUTURE_WORK: not included in16-attempt CPU/memory study'}
    selected_slis={}
    if selected:
        for name,part in selected.items():
            start=int(datetime.fromisoformat(part['start']).timestamp())
            end=int(datetime.fromisoformat(part['end']).timestamp())
            observations=[v for t,v in slis.items() if start<t<=end]
            selected_slis[name]={'maximum_frontend_p95_seconds':max(v[0] for v in observations),
                'maximum_frontend_5xx_fraction':max(v[1] for v in observations),
                'minimum_requests_per_second':min(v[2] for v in observations),
                'maximum_requests_per_second':max(v[2] for v in observations)}
    return {'schema':'lab-calm-eligibility-review/2','model_scoring':False,'live_access':False,
        'exclusions_sha256':None if exclusion_bytes is None else hashlib.sha256(exclusion_bytes).hexdigest(),
        'raw_support_exclusion_seconds':150,
        'exclusion_scope':'known ledger only; activity completeness remains an admission requirement',
        'selection_rule':'most_recent_matched_time_within7days',
        'provisional_session_anchor':None if session_start is None else session_start.astimezone(LOCAL).isoformat(),
        'cutoff':local(CUTOFF),'manifest_sha256':manifest['_manifest_sha256'],
        'reviewed_numeric_files_hash_verified':verified,'quality_rejected_bins_by_first_reason':dict(reasons),
        'eligible_minute_bins':len(good),'candidate_stretches':candidates,'selected_portions':selected,
        'selected_portion_sli_summary':selected_slis,'selected_fit_dose_checks':dose_checks,
        'fresh_collection_numerically_required':selected is None,
        'source_binding_verified':False,'admission_status':'OBSERVED_RULE_CANDIDATES_ONLY',
        'limitations':['No source authenticity/ownership proof','One-minute snapshots may miss brief events',
                      '60-second counter differences, not exact Prometheus rate extrapolation',
                      'Steady request load and deployment provenance need acceptance before fitting']}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--self-test',action='store_true')
    parser.add_argument('--output',type=Path)
    parser.add_argument('--export',type=Path,default=EXPORT,help='Saved aggregate export; never fetches data')
    parser.add_argument('--exclusions',type=Path,help='Current pinned actual-label exclusion ledger')
    parser.add_argument('--session-start',help='Explicit ISO8601 timezone-aware minute; selection only, never starts a session')
    args=parser.parse_args()
    if args.self_test:
        self_test()
        return
    if args.output is None: parser.error('--output is required; existing output is never overwritten')
    if args.exclusions is None: parser.error('--exclusions is required for prospective window selection')
    if args.output.exists(): parser.error('output already exists')
    if not args.session_start: parser.error('--session-start is required before replacement-window selection')
    try:
        session_start=datetime.fromisoformat(args.session_start)
        if session_start.tzinfo is None or session_start.second or session_start.microsecond:
            raise ValueError('invalid session timestamp')
    except ValueError:
        parser.error('--session-start requires a timezone and whole-minute precision')
    result=review(session_start,export=args.export,exclusions=args.exclusions)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open('x',encoding='utf-8') as handle:
        json.dump(result,handle,indent=2,allow_nan=False)
        handle.write('\n')
    print(json.dumps({'output':str(args.output),'stretches':len(result['candidate_stretches']),
                     'eligible_bins':result['eligible_minute_bins'],'selected_portions':result['selected_portions'],
                     'rejections':result['quality_rejected_bins_by_first_reason']}))


if __name__=='__main__':
    main()
