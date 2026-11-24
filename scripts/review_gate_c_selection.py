"""Pinned recorded validation aggregates only; no scoring, fitting or promotion."""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import sys

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--protocol',type=Path,required=True)
    parser.add_argument('--sha256',required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if hashlib.sha256(args.protocol.read_bytes()).hexdigest()!=args.sha256:
        raise ValueError('Selection protocol drift')
    protocol=json.loads(args.protocol.read_bytes())
    for record in protocol['input_pins']:
        p=(ROOT/record['path']).resolve()
        if not p.is_relative_to(ROOT) or hashlib.sha256(p.read_bytes()).hexdigest()!=record['sha256']:
            raise ValueError('Recorded validation/source pin changed')
    sys.path[:0]=[str(ROOT),'H:/Project/AIO-Chaos-Tool/.venv/Lib/site-packages']
    def deny(event,args):
        if event.startswith('socket.') or event=='subprocess.Popen':
            raise PermissionError('Offline aggregate review only')
    sys.addaudithook(deny)
    from chaosgen.evaluation.lab_model_selection import CANDIDATES,select_frozen_candidate
    source=json.loads((ROOT/protocol['validation_results']['path']).read_bytes())
    primary=next(s for s in source['sessions'] if s['name']=='primary')
    cells=primary['cells'];ids=[c['label']['episode'] for c in cells];records=[]
    for name in CANDIDATES:
        healthy=primary['healthy'][name];co=healthy['coincidence'];windows=[c['detectors'][name]['matched_service']['windows']['300'] for c in cells]
        delays=[w['confirmation_delay_seconds'] for w in windows if w['detected'] is True]
        records.append({'candidate':name,'split':'validation','episode_ids':ids.copy(),
            'right_service_hits_5min':sum(w['detected'] is True for w in windows),
            'healthy_incidents':len(healthy['grouped_incidents']),
            'healthy_hours':healthy['complete_wall_minutes']/60,
            'coverage':min([healthy['coverage'],*[c['detectors'][name]['matched_service']['coverage'] for c in cells]]),
            'coincidence_any_hits':co['any_service_hits'],'coincidence_assigned_hits':co['assigned_service_hits'],
            'coincidence_windows':co['eligible_windows'],'median_delay_seconds':statistics.median(delays) if delays else None,
            'healthy_cohort_sha256':protocol['healthy_cohort_sha256'],'coincidence_plan_sha256':co['plan_sha256']})
    evidence={'split':'validation','final_data_used':False,'episode_ids':ids,'final_episode_ids':[],
        'cpu_episodes':sum(c['label']['kind']=='cpu' for c in cells),
        'memory_episodes':sum(c['label']['kind']=='memory' for c in cells),'records':records}
    decision=select_frozen_candidate(evidence,protocol)
    assert decision['action']=='KEEP_CURRENT' and decision['reason']=='INSUFFICIENT_VALIDATION_EVIDENCE'
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open('xb') as stream:
        stream.write((json.dumps({'protocol_sha256':args.sha256,'evidence':evidence,'decision':decision,
            'model_loaded':False,'data_scored_again':False,'gate_d_used':False},indent=2)+'\n').encode())
    print(json.dumps(decision))


if __name__=='__main__':
    main()
