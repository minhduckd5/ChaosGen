"""Explicit one-query read-only clock probe; no SSH, secrets, retries or staging."""
import argparse
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
from pathlib import Path
import time
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
SOURCE = 'http://10.50.1.220:9090'


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def save(directory, name, value):
    with (directory / name).open('x', encoding='utf-8') as stream:
        stream.write(json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--collect-approved', required=True, action='store_true')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    path = ROOT / 'chaosgen/lab/clock_alignment.py'
    spec = importlib.util.spec_from_file_location('lab_clock_alignment', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    request = {'source': SOURCE, 'job': module.JOB, 'query': module.query(),
               'attempts': 1, 'retries': 0, 'server_timeout_seconds': 5,
               'client_timeout_seconds': 8, 'maximum_bytes': 1048576,
               'source_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
               'probe_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
               'operator_utc_uncorrected': datetime.now(timezone.utc).isoformat(),
               'credential_loading': False, 'ssh': False}
    save(args.output, 'request.json', request)
    began = time.monotonic()
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        url = SOURCE + '/api/v1/query?' + urllib.parse.urlencode({'query': request['query'], 'timeout': '5s'})
        with opener.open(url, timeout=8) as response:
            payload = response.read(1048577)
        if len(payload) > 1048576:
            raise ValueError('Response byte budget exceeded')
        body = json.loads(payload)
        result = module.evaluate(body)
        # Persist only the narrow aggregate response with expected label keys.
        for row in body.get('data', {}).get('result', []):
            if set(row.get('metric', {})) - {'__name__', 'job', 'instance', 'fleet', 'clock_field'}:
                raise ValueError('Unexpected response labels; raw response not retained')
        save(args.output, 'response.json', body)
        result = module.qualify_transport(result, time.monotonic()-began)
        result.update(retries=0, response_sha256=hashlib.sha256(payload).hexdigest())
    except Exception as exc:
        result = {'schema': 'lab-source-clock-result/2', 'passed': False, 'status': 'UNKNOWN',
                  'exception_type': type(exc).__name__, 'http_status': getattr(exc, 'code', None),
                  'elapsed_seconds': time.monotonic()-began, 'retries': 0}
    save(args.output, 'result.json', result)
    print(json.dumps(result, sort_keys=True))
    return 0 if result['passed'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
