"""Explicitly approved, bounded lab numeric export; no logs, secrets or retries."""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import time
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
SOURCE = 'http://10.50.1.220:9090'
ALLOWED = set('job instance cluster namespace pod node container interface source_metric uid owner_name owner_kind replicaset deployment resource unit condition service_name service_namespace le http_response_status_code rpc_response_status_code id'.split())
REQUIRED = {'container_resources', 'container_network', 'container_limits', 'container_lifecycle',
            'pod_identity', 'pod_owner', 'replicaset_owner', 'deployment_state',
            'http_server_request_duration_seconds', 'scrape_up'}
REQUIRED |= {n+'_sample_clock' for n in ('container_resources', 'container_network', 'container_limits',
              'container_lifecycle', 'deployment_state', 'http_server_request_duration_seconds')}


def write(path, value):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, indent=2, allow_nan=False); stream.write('\n')


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalogue', type=Path, required=True)
    parser.add_argument('--catalogue-sha256', required=True)
    parser.add_argument('--start', required=True)
    parser.add_argument('--end', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--approved', action='store_true')
    args = parser.parse_args()
    dates = [datetime.fromisoformat(v) for v in (args.start, args.end)]
    if any(v.tzinfo is None or v.second or v.microsecond for v in dates):
        raise ValueError('Explicit timezone-aware closed minute interval required')
    start, end = (int(v.timestamp()) for v in dates)
    if not 0 <= end-start <= 7*86400 or end > time.time()-60:
        raise ValueError('Closed export range of at most seven days required')
    content = args.catalogue.read_bytes()
    if hashlib.sha256(content).hexdigest() != args.catalogue_sha256:
        raise ValueError('Reviewed query catalogue changed')
    entries = {r['name']: r for r in json.loads(content)['catalogue'] if r['name'] in REQUIRED}
    if set(entries) != REQUIRED or any(r['source'] != 'prometheus' for r in entries.values()):
        raise ValueError('Complete numeric Prometheus catalogue required')
    old = json.loads((ROOT/'scratch/gate-c-review-20261030/export-plan.json').read_bytes())
    pod = {r['role']: r['query'] for r in old['requests']}
    entries.update({name: {'name': name, 'source': 'prometheus', 'query': pod[role]}
                    for name, role in [('pod_resources', 'resources'), ('pod_resources_sample_clock', 'resources_clock')]})
    if not args.approved:
        print(json.dumps({'status': 'REVIEW_REQUIRED', 'queries': len(entries), 'network': False})); return
    if not args.output.resolve().is_relative_to((ROOT/'scratch').resolve()):
        raise ValueError('Local isolated scratch output required')
    args.output.mkdir(parents=True, exist_ok=False)
    manifest = {'schema': 'aggregate-baseline-export/1', 'source': SOURCE, 'start_epoch': start,
                'end_epoch': end, 'step_seconds': 60, 'files': [], 'failures': [], 'catalogue': list(entries.values()),
                'raw_logs_exported': False, 'training_performed': False, 'source_binding_verified': False,
                'catalogue_sha256': args.catalogue_sha256, 'retries': 0, 'status': 'COLLECTING'}
    write(args.output/'manifest.initial.json', manifest)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    began = time.monotonic()
    try:
        for name, entry in entries.items():
            folder = args.output/'prometheus'/name; folder.mkdir(parents=True)
            for index, a in enumerate(range(start, end+1, 86400)):
                if time.monotonic()-began > 900:
                    raise TimeoutError('Export total budget exceeded')
                b = min(a+86400-60, end)
                params = {'query': entry['query'], 'start': a, 'end': b, 'step': 60, 'timeout': '10s'}
                with opener.open(SOURCE+'/api/v1/query_range?'+urllib.parse.urlencode(params), timeout=15) as response:
                    raw = response.read(16*2**20+1)
                if len(raw) > 16*2**20:
                    raise ValueError('Numeric response exceeds budget')
                body = json.loads(raw)
                if (body.get('status') != 'success' or body.get('warnings') or body.get('infos')
                        or body['data']['resultType'] != 'matrix'):
                    raise ValueError('Partial/nonmatrix response')
                for row in body['data']['result']:
                    if set(row['metric'])-ALLOWED:
                        raise ValueError('Unapproved label returned')
                    ticks = [tick for tick, value in row['values']]
                    if any(t < a or t > b or t % 60 for t in ticks) or ticks != sorted(set(ticks)):
                        raise ValueError('Numeric grid escaped requested range')
                target = folder/f'{index:02d}-{a}-{b}.json'
                target.write_bytes(raw)
                manifest['files'].append({'path': target.relative_to(args.output).as_posix(),
                    'sha256': hashlib.sha256(raw).hexdigest(), 'start': a, 'end': b,
                    'series': len(body['data']['result']), 'bytes': len(raw)})
            print(json.dumps({'query_saved': name, 'chunks': index+1}), flush=True)
        manifest['status'] = 'EXPORTED_WITH_COVERAGE_REVIEW_REQUIRED'
    except BaseException as exc:
        manifest['status'] = 'PARTIAL_STOPPED_NO_RETRY'
        manifest['failures'].append({'exception_type': type(exc).__name__})
        raise
    finally:
        write(args.output/'manifest.json', manifest)


if __name__ == '__main__':
    main()
