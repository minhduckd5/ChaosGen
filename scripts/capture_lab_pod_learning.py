"""Read-only numeric Pod-root supplement for the explicitly pinned learning window."""
import argparse
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path
import urllib.parse
import urllib.request

METRICS=('container_cpu_system_seconds_total','container_cpu_usage_seconds_total',
         'container_cpu_user_seconds_total','container_memory_usage_bytes','container_memory_working_set_bytes')
ALLOWED={'job','instance','cluster','namespace','pod','node','id','source_metric'}
SERVICES='recommendationservice|productcatalogservice|paymentservice|shippingservice'


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--review',type=Path,required=True)
    parser.add_argument('--review-sha256',required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--collect',action='store_true')
    args=parser.parse_args()
    if not args.collect:parser.error('Explicit --collect required for the approved aggregate read')
    if args.output.exists():parser.error('Output exists; no overwrite')
    content=args.review.read_bytes()
    if hashlib.sha256(content).hexdigest()!=args.review_sha256:parser.error('Review pin mismatch')
    review=json.loads(content)
    part=review['selected_portions']['learning']
    start,end=(int(datetime.fromisoformat(part[k]).timestamp()) for k in ('start','end'))
    cutoff=int(datetime.fromisoformat('2026-10-17T00:00:00+07:00').timestamp())
    if start<cutoff or end-start!=6240:parser.error('Reviewed104-minute post-cutoff learning portion required')
    selector=f'namespace="default",pod=~"({SERVICES})-.+",container="",job=~"k3s-cadvisor.*",id=~".*/kubepods-burstable-pod[^/]+[.]slice"'
    raw=f'label_replace({{__name__=~"'+ '|'.join(METRICS)+f'",{selector}}},"source_metric","$1","__name__","(.*)")'
    clocks=' or '.join(f'label_replace(timestamp({metric}{{{selector}}}),"source_metric","{metric}","",".*")' for metric in METRICS)
    group='job,instance,cluster,namespace,pod,node,id,source_metric'
    queries={'pod_resources':f'max by ({group}) ({raw})',
             'pod_resources_sample_clock':f'min by ({group}) ({clocks})'}
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    output={'schema':'pod-calm-resource-supplement/1','review_sha256':args.review_sha256,
            'export_manifest_sha256':review['manifest_sha256'],'start':start,'end':end,'step':60,
            'source':'http://10.50.1.220:9090','resource_scope':'Pod-root only',
            'healthy_evaluation_queried':False,'raw_logs_or_traces':False,'queries':queries,'results':{}}
    for role,query in queries.items():
        params={'query':query,'start':start,'end':end,'step':60,'timeout':'15s'}
        url=output['source']+'/api/v1/query_range?'+urllib.parse.urlencode(params)
        with opener.open(url,timeout=20) as response:payload=response.read(16*2**20+1)
        if len(payload)>16*2**20:raise ValueError('Response budget exceeded')
        body=json.loads(payload)
        if body.get('status')!='success' or body.get('warnings') or body.get('data',{}).get('resultType')!='matrix':
            raise ValueError('Complete numeric matrix required')
        rows=body['data']['result']
        if len(rows)!=20:raise ValueError('Exactly five Pod-root channels for four services required')
        for row in rows:
            if set(row)!={'metric','values'} or set(row['metric'])-ALLOWED:
                raise ValueError('Unexpected response field/label; no raw payload persisted')
            if row['metric'].get('source_metric') not in METRICS:raise ValueError('Unexpected channel')
            if len(row['values'])!=105:raise ValueError('Incomplete learning grid')
            for index,(tick,value) in enumerate(row['values']):
                if tick!=start+index*60:raise ValueError('Timestamp grid mismatch')
                if not isinstance(value,str):raise ValueError('Numeric matrix required')
                number=float(value)
                if not math.isfinite(number) or number<0:raise ValueError('Finite nonnegative support required')
        output['results'][role]={'status':'success','data':{'resultType':'matrix','result':rows}}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    encoded=(json.dumps(output,sort_keys=True,indent=2,allow_nan=False)+'\n').encode()
    with args.output.open('xb') as handle:handle.write(encoded)
    print(json.dumps({'output':str(args.output),'sha256':hashlib.sha256(encoded).hexdigest(),
                      'resource_series':20,'clock_series':20,'samples':4200,'healthy_evaluation_queried':False}))


if __name__=='__main__':main()
