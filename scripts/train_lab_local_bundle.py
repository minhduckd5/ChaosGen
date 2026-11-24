"""Explicit training on the selected saved calm portion; no evaluation or network."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXPORT = Path('H:/Project/.web/microservices-demo-1/local/observability-fetch/exports/7d-20261023T024200Z-baseline-candidate-aggregates')


def prepare_physical(review,pod_data,export=EXPORT):
    import numpy as np
    import pandas as pd
    from chaosgen.evaluation.local_numeric import CHANNELS
    from chaosgen.ml import lab_local_bundle as b
    part = review['selected_portions']['learning']
    start, end = (int(datetime.fromisoformat(part[k]).timestamp()) for k in ('start','end'))
    if start < int(datetime.fromisoformat('2026-10-17T00:00:00+07:00').timestamp()) or end-start!=6240:
        raise ValueError('Explicit104-minute post-cutoff learning support required')
    export=Path(export)
    content = (export/'manifest.json').read_bytes()
    if hashlib.sha256(content).hexdigest()!=review['manifest_sha256']:
        raise ValueError('Reviewed export pin changed')
    manifest = json.loads(content)
    if (pod_data['schema']!='pod-calm-resource-supplement/1' or pod_data['start']!=start
            or pod_data['end']!=end or pod_data['export_manifest_sha256']!=review['manifest_sha256']):
        raise ValueError('Explicit pinned Pod-root learning supplement required')
    queries = {'container_network',
               'container_network_sample_clock','pod_identity','pod_owner','replicaset_owner'}
    data={q:{} for q in queries}
    inputs=[]
    for entry in manifest['files']:
        path = (export/entry['path']).resolve()
        if not path.is_relative_to(export.resolve()): raise ValueError('Export path escape')
        query=path.parent.name
        if query not in data or entry['end']<start or entry['start']>end: continue
        payload=path.read_bytes()
        if hashlib.sha256(payload).hexdigest()!=entry['sha256']: raise ValueError('Numeric input pin mismatch')
        inputs.append({'path':entry['path'],'sha256':entry['sha256']})
        body=json.loads(payload)
        if body['data']['resultType']!='matrix': raise ValueError('Numeric matrices only')
        for row in body['data']['result']:
            key=json.dumps(row['metric'],sort_keys=True)
            target=data[query].setdefault(key,{'labels':row['metric'],'values':{}})
            for tick,value in row['values']:
                if start<=tick<=end:
                    if tick in target['values']: raise ValueError('Duplicate numeric point')
                    target['values'][int(tick)]=float(value)
    for query,body in pod_data['results'].items():
        if query not in {'pod_resources','pod_resources_sample_clock'}:raise ValueError('Unexpected Pod query')
        data[query]={}
        for row in body['data']['result']:
            key=json.dumps(row['metric'],sort_keys=True)
            if key in data[query]:raise ValueError('Duplicate Pod channel')
            data[query][key]={'labels':row['metric'],'values':{int(t):float(v) for t,v in row['values']}}
    def one(query,**labels):
        matching=[r for r in data[query].values() if all(r['labels'].get(k)==v for k,v in labels.items())]
        if len(matching)!=1: raise ValueError('Ambiguous source/identity/channel; no fallback')
        return matching[0]
    frames,bindings={},{}
    mapping = ('container_cpu_system_seconds_total','container_cpu_usage_seconds_total',
               'container_cpu_user_seconds_total','container_memory_usage_bytes',
               'container_memory_working_set_bytes','container_network_receive_bytes_total',
               'container_network_transmit_bytes_total')
    for service in b.SERVICES:
        identities=[r for r in data['pod_identity'].values() if r['labels'].get('pod','').startswith(service+'-')]
        if len(identities)!=1: raise ValueError('Stable unique target pod required')
        identity=identities[0]
        labels=identity['labels']
        owner=one('pod_owner',pod=labels['pod'],uid=labels['uid'])
        deployment=one('replicaset_owner',replicaset=owner['labels']['owner_name'],owner_name=service)
        for row in (identity,owner,deployment):
            if any(row['values'].get(t)!=1 for t in range(start,end+1,60)):
                raise ValueError('Incomplete target ownership support')
        bindings[service]={'namespace':'default','pod':labels['pod'],'uid':labels['uid'],
                           'node':labels['node'],'replicaset':owner['labels']['owner_name'],'resource_scope':'pod'}
        pod_root=one('pod_resources',pod=labels['pod'],source_metric='container_cpu_usage_seconds_total')['labels']['id']
        if not pod_root.endswith('kubepods-burstable-pod'+labels['uid'].replace('-','_')+'.slice'):
            raise ValueError('Pod cgroup does not match reviewed UID')
        bindings[service]['pod_cgroup_id']=pod_root
        values=[]
        for tick in range(start+60,end+1,60):
            slot=[]
            for metric in mapping:
                query='container_network' if metric.startswith('container_network') else 'pod_resources'
                row=one(query,pod=labels['pod'],source_metric=metric)
                clock=one(query+'_sample_clock',**row['labels'])
                try:
                    now,before=row['values'][tick],row['values'][tick-60]
                    now_clock,old_clock=clock['values'][tick],clock['values'][tick-60]
                    fresh=(0<=tick-now_clock<=90 and 0<=tick-60-old_clock<=90)
                    if not fresh or not all(np.isfinite(v) for v in (now,before,now_clock,old_clock)):
                        raise ValueError('Incomplete/freshness-violating resource support')
                    if metric.endswith('_total'):
                        if now<before or now_clock<=old_clock: raise ValueError('Counter reset or clock reuse')
                        slot.append((now-before)/(now_clock-old_clock))
                    else: slot.append(now)
                except KeyError as exc: raise ValueError('Missing resource; never zero-fill') from exc
            values.append(slot)
        raw=pd.DataFrame(values,index=pd.to_datetime(list(range(start,end,60)),unit='s',utc=True),columns=CHANNELS)
        frames[service]=raw
    return frames,bindings,inputs


def prepare(review,pod_data,export=EXPORT):
    import pandas as pd
    from chaosgen.ml import lab_local_bundle as b
    physical,bindings,inputs=prepare_physical(review,pod_data,export)
    frames={service:b.features(raw) for service,raw in physical.items()}
    part=review['selected_portions']['learning']
    fitting,calibration={},{}
    for service,frame in frames.items():
        def selected(bounds):
            low,high=pd.Timestamp(bounds[0]),pd.Timestamp(bounds[1])
            return frame.loc[(frame.index>=low)&(frame.index<high),list(b.COLUMNS)].copy()
        fitting[service]=selected(part['fit'])
        calibration[service]=selected(part['calibration'])
        if len(fitting[service])!=30 or len(calibration[service])!=60:
            raise ValueError('Expected30 fit/60 calibration rows per service')
    return fitting,calibration,bindings,inputs


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--review',type=Path,required=True)
    parser.add_argument('--export',type=Path,default=EXPORT,help='Saved aggregate export matching the review hash')
    parser.add_argument('--exclusions',type=Path,help='Same exclusion ledger used by the prospective review')
    parser.add_argument('--review-sha256',required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--dependencies',type=Path,action='append',required=True)
    parser.add_argument('--pod-resources',type=Path,required=True)
    parser.add_argument('--pod-resources-sha256',required=True)
    parser.add_argument('--train',action='store_true')
    args=parser.parse_args()
    if not args.train: parser.error('Explicit --train required; inference never fits')
    if args.output.exists(): parser.error('Output exists; immutable bundle cannot be replaced')
    if any(p.name!='site-packages' or not p.is_dir() for p in args.dependencies):
        parser.error('Existing pinned dependency directories required')
    content=args.review.read_bytes()
    if hashlib.sha256(content).hexdigest()!=args.review_sha256: parser.error('Review pin mismatch')
    review=json.loads(content)
    if (not review.get('exclusions_sha256') or args.exclusions is None
            or hashlib.sha256(args.exclusions.read_bytes()).hexdigest()!=review['exclusions_sha256']):
        parser.error('Prospective training requires the reviewed exclusion ledger and its unchanged hash')
    if review['model_scoring'] or review['live_access'] or not review['selected_portions']:
        parser.error('Explicit no-score saved-data eligibility review required')
    sys.path[:0]=[str(ROOT),*[str(p.resolve()) for p in args.dependencies]]
    # This driver never exposes network operations, traces, raw logs or an evaluation mode.
    def denied(event,values):
        if event in {'socket.__new__','socket.connect','socket.bind','socket.getaddrinfo','socket.gethostbyname','socket.gethostbyaddr'}:
            raise PermissionError('Network is denied during saved-data training')
    sys.addaudithook(denied)
    from chaosgen.ml import lab_local_bundle as b
    pod_content=args.pod_resources.read_bytes()
    if hashlib.sha256(pod_content).hexdigest()!=args.pod_resources_sha256:parser.error('Pod resource pin mismatch')
    pod_data=json.loads(pod_content)
    if pod_data['review_sha256']!=args.review_sha256:parser.error('Pod supplement/review mismatch')
    fitting,calibration,bindings,inputs=prepare(review,pod_data,args.export)
    evidence={'eligibility_review_sha256':args.review_sha256,'export_manifest_sha256':review['manifest_sha256'],
              'learning_portion':review['selected_portions']['learning'],'numeric_inputs':inputs,
              'pod_resource_supplement_sha256':args.pod_resources_sha256,
              'provisional_session_anchor':review.get('provisional_session_anchor'),
              'healthy_evaluation_read_for_training':False,'fault_data_used':False,
              'source_provenance':'owner-approved lab aggregates; observed-rule calm, not certified healthy',
              'runtime_promotion':False,'training_driver_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    bundle=b.train(fitting,calibration,bindings,evidence)
    pin=b.export(bundle,args.output)
    restored=b.load(args.output,manifest_sha256=pin)
    for service in b.SERVICES:
        original=b.score(bundle,calibration[service],service=service,binding=bindings[service])
        replay=b.score(restored,calibration[service],service=service,binding=bindings[service])
        if not original.equals(replay): raise RuntimeError('Saved bundle score parity failed')
    receipt={'schema':'lab-local-training-receipt/1','manifest_sha256':pin,
             'calibration_export_replay_exact':True,'support':bundle['support'],
             'thresholds':bundle['thresholds'],'healthy_evaluation_scored':False,
             'faults_scored':False,'network_allowed':False,'runtime_promotion':False}
    with (args.output/'training-receipt.json').open('x',encoding='utf-8') as handle:
        json.dump(receipt,handle,indent=2,allow_nan=False);handle.write('\n')
    print(json.dumps({'output':str(args.output),'manifest_sha256':pin,'export_replay_exact':True,
                      'fit_rows':120,'calibration_rows':240,'healthy_evaluation_scored':False}))


if __name__=='__main__': main()
