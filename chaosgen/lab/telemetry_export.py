"""Fixed approved seven-channel lab export; aggregate only, one attempt per query."""
import json
import math
from pathlib import Path
import re

from chaosgen.lab.approved_bridge import write, pin

QUERIES = {'resources': 'max by '
              '(job,instance,cluster,namespace,pod,node,id,source_metric) '
              '(label_replace({__name__=~"container_cpu_system_seconds_total|container_cpu_usage_seconds_total|container_cpu_user_seconds_total|container_memory_usage_bytes|container_memory_working_set_bytes",namespace="default",pod=~"(recommendationservice|productcatalogservice|paymentservice|shippingservice)-.+",container="",job=~"k3s-cadvisor.*",id=~".*/kubepods-burstable-pod[^/]+[.]slice"},"source_metric","$1","__name__","(.*)"))',
 'resources_clock': 'min by '
                    '(job,instance,cluster,namespace,pod,node,id,source_metric) '
                    '(label_replace(timestamp(container_cpu_system_seconds_total{namespace="default",pod=~"(recommendationservice|productcatalogservice|paymentservice|shippingservice)-.+",container="",job=~"k3s-cadvisor.*",id=~".*/kubepods-burstable-pod[^/]+[.]slice"}),"source_metric","container_cpu_system_seconds_total","",".*") '
                    'or '
                    'label_replace(timestamp(container_cpu_usage_seconds_total{namespace="default",pod=~"(recommendationservice|productcatalogservice|paymentservice|shippingservice)-.+",container="",job=~"k3s-cadvisor.*",id=~".*/kubepods-burstable-pod[^/]+[.]slice"}),"source_metric","container_cpu_usage_seconds_total","",".*") '
                    'or '
                    'label_replace(timestamp(container_cpu_user_seconds_total{namespace="default",pod=~"(recommendationservice|productcatalogservice|paymentservice|shippingservice)-.+",container="",job=~"k3s-cadvisor.*",id=~".*/kubepods-burstable-pod[^/]+[.]slice"}),"source_metric","container_cpu_user_seconds_total","",".*") '
                    'or '
                    'label_replace(timestamp(container_memory_usage_bytes{namespace="default",pod=~"(recommendationservice|productcatalogservice|paymentservice|shippingservice)-.+",container="",job=~"k3s-cadvisor.*",id=~".*/kubepods-burstable-pod[^/]+[.]slice"}),"source_metric","container_memory_usage_bytes","",".*") '
                    'or '
                    'label_replace(timestamp(container_memory_working_set_bytes{namespace="default",pod=~"(recommendationservice|productcatalogservice|paymentservice|shippingservice)-.+",container="",job=~"k3s-cadvisor.*",id=~".*/kubepods-burstable-pod[^/]+[.]slice"}),"source_metric","container_memory_working_set_bytes","",".*"))',
 'network': 'max by '
            '(job,instance,cluster,namespace,pod,node,container,interface,source_metric) '
            '(label_replace({__name__=~"container_network_receive_bytes_total|container_network_transmit_bytes_total",namespace="default",pod=~"(recommendationservice|productcatalogservice|paymentservice|shippingservice)-.+",interface!="lo",job=~"k3s-cadvisor.*"},"source_metric","$1","__name__","(.*)"))',
 'network_clock': 'min by '
                  '(job,instance,cluster,namespace,pod,node,container,interface,source_metric) '
                  '(label_replace(timestamp(container_network_receive_bytes_total{namespace="default",pod=~"(recommendationservice|productcatalogservice|paymentservice|shippingservice)-.+",interface!="lo",job=~"k3s-cadvisor.*"}),"source_metric","container_network_receive_bytes_total","",".*") '
                  'or '
                  'label_replace(timestamp(container_network_transmit_bytes_total{namespace="default",pod=~"(recommendationservice|productcatalogservice|paymentservice|shippingservice)-.+",interface!="lo",job=~"k3s-cadvisor.*"}),"source_metric","container_network_transmit_bytes_total","",".*"))'}
UNITS = {'cpu_usage_system': 'cores',
 'cpu_usage_total': 'cores',
 'cpu_usage_user': 'cores',
 'memory_usage': 'bytes',
 'memory_working_set': 'bytes',
 'rx_bytes': 'bytes_per_second',
 'tx_bytes': 'bytes_per_second'}


def export_session(control, directory, start, end, *, include_email=False, include_cart=False, include_redis=False,
                   include_remaining_chain=False):
    services={'recommendationservice','paymentservice','productcatalogservice','shippingservice'}
    queries=QUERIES
    if include_email:
        services.add('emailservice')
        queries={role:query.replace('paymentservice|shippingservice)', 'paymentservice|shippingservice|emailservice)')
                 for role,query in QUERIES.items()}
    if include_cart:
        services.add('cartservice')
        queries={role:query.replace('paymentservice|', 'paymentservice|cartservice|') for role,query in queries.items()}
    if include_redis:
        services.add('redis-cart')
        queries={role:query.replace('paymentservice|', 'paymentservice|redis-cart|') for role,query in queries.items()}
    if include_remaining_chain:
        services.update({'adservice','cartservice','checkoutservice','currencyservice','emailservice',
                         'frontend','loadgenerator','redis-cart'})
        original='recommendationservice|productcatalogservice|paymentservice|shippingservice'
        queries={role:query.replace(original,'|'.join(sorted(services))) for role,query in QUERIES.items()}
    pod_pattern=r'('+'|'.join(sorted(services))+r')-.+'
    directory=Path(directory)
    directory.mkdir(exist_ok=False)
    start, end=int(start//60)*60, int(end//60)*60
    if end<start:
        raise ValueError('Closed export interval required')
    result={'source':'http://10.50.1.220:9090','start':start,'end':end,'step_seconds':60,
            'units':UNITS,'retries':0,'quality':'EXPORT_ONLY; not calm certification','queries':queries,'files':[]}
    write(directory/'plan.json',result)
    try:
        for role,query in queries.items():
            response=control.get_json('/api/v1/query_range',{'query':query,'start':start,'end':end,'step':60,'timeout':'15s'})
            write(directory/(role+'.json'),response)
            if (response.get('status')!='success' or response.get('warnings') or response.get('infos')
                    or response['data']['resultType']!='matrix' or not response['data']['result']):
                raise ValueError('Aggregate export incomplete; no retry')
            count,nonfinite,short=0,0,0
            metrics={'container_network_receive_bytes_total','container_network_transmit_bytes_total'} if role.startswith('network') else {
                'container_cpu_system_seconds_total','container_cpu_usage_seconds_total','container_cpu_user_seconds_total',
                'container_memory_usage_bytes','container_memory_working_set_bytes'}
            seen=set()
            for row in response['data']['result']:
                labels=row['metric']
                pod=re.fullmatch(pod_pattern,labels.get('pod',''))
                if (pod is None or labels.get('namespace')!='default' or labels.get('source_metric') not in metrics
                        or set(labels)-{'job','instance','cluster','namespace','pod','node','id','source_metric','container','interface'}):
                    raise ValueError('Export escaped approved channel/label scope')
                seen.add((pod[1],labels['source_metric']))
                previous=None
                for tick,value in row['values']:
                    if not start<=tick<=end or tick%60 or previous is not None and tick<=previous:
                        raise ValueError('Export timestamp grid differs')
                    previous=tick
                    nonfinite+=not math.isfinite(float(value));count+=1
                short+=len(row['values'])!=(end-start)//60+1
            if seen!={(service,metric) for service in services for metric in metrics}:
                raise ValueError('Missing service/channel export coverage')
            result['files'].append({'role':role,'sha256':pin(directory/(role+'.json')),
                                    'samples':count,'nonfinite_samples':nonfinite,'short_series':short})
        result['status']='EXPORTED'
        write(directory/'result.json',result)
        return result
    except BaseException as exc:
        write(directory/'failure.json',{'exception_type':type(exc).__name__,'completed_roles':len(result['files']),'retries':0})
        raise
