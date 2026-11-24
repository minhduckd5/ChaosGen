"""One owner-launched advice request; default is credential-free offline preflight."""
import argparse
import hashlib
import importlib.util
import json
import logging
from pathlib import Path
import sys
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
REVIEW = ROOT / 'scratch/chain-review-20261028-r2'
LEGACY = ROOT / 'scratch/generator-only-baseline-20261027/review/run_six_owner.py'
sys.dont_write_bytecode = True
sys.path[:0] = [str(ROOT), str(Path(sys.executable).parent.parent / 'Lib/site-packages')]


def load():
    rules = json.loads((REVIEW / 'live-ai-review.json').read_text())
    for name, expected in rules['source_sha256'].items():
        path = (ROOT / name).resolve()
        if not path.is_relative_to(ROOT) or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError('Reviewed AI inputs/source changed')
    spec = importlib.util.spec_from_file_location('reviewed_six_helpers', LEGACY)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    expected, cases = module.load_run()
    if expected['expected_returned_model_id'] != rules['expected_returned_model_id']:
        raise ValueError('Returned model pin changed')
    return module, expected, cases[:1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--owner-run', action='store_true')
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    module, rules, cases = load()
    output = REVIEW / 'live-ai-owner-results'
    if output.exists():
        raise ValueError('Existing attempt; never retry or resume')
    if not args.owner_run:
        print('Offline preflight: one frozen synthetic request; no credentials or network.'); return 0
    output.mkdir(exist_ok=False)
    module.base.write_json(output / 'attempt.json', {'attempt': 1, 'retries': 0, 'scope': 'advice on synthetic replay only'})
    try:
        from chaosgen.config.secrets import load_secrets
        credentials = load_secrets()
        key = credentials.get('OPENAI_API_KEY')
        endpoint = (credentials.get('OPENAI_BASE_URL') or '').strip() or None
        if not key:
            raise ValueError('Credential not configured')
        if endpoint:
            url = urlparse(endpoint)
            if (url.scheme not in {'http', 'https'} or not url.hostname or url.username or url.password
                    or url.query or url.fragment or url.hostname.startswith('10.50.1.')):
                raise ValueError('Provider endpoint rejected')
        sensitive = tuple(value for name, value in credentials.items() if value and
                          (name.endswith('_KEY') or name.endswith('_TOKEN') or 'PASSWORD' in name))
        import httpx
        from openai import OpenAI
        with httpx.Client(transport=httpx.HTTPTransport(retries=0), follow_redirects=False,
                          trust_env=False, timeout=60) as transport:
            with OpenAI(api_key=key, base_url=endpoint, max_retries=0, timeout=60, http_client=transport) as client:
                results = module.execute(client, output, rules, cases, sensitive)
        passed = len(results) == 1 and results[0]['classification'] == 'EXPECTATION_MET'
        module.base.write_json(output / 'finished.json', {'passed': passed, 'fault_authorized': False,
                               'next': 'review actual advice and bind a new scenario pack; no cached fallback'})
        return 0 if passed else 2
    except (Exception, KeyboardInterrupt) as exc:
        module.base.write_json(output / 'finished.json', {'passed': False, 'exception_type': type(exc).__name__,
                               'do_not_repeat': True, 'fault_authorized': False})
        return 2
    finally:
        module.base.update_manifest(output)


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print('Stopped: ' + type(exc).__name__ + '; no automatic retry.')
        raise SystemExit(2)
