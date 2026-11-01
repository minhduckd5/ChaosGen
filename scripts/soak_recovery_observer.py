"""Explicit no-fault soak of the same post-removal observer; read-only remote commands only."""
import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), 'H:/Project/AIO-Chaos-Tool/.venv/Lib/site-packages']
from chaosgen.lab.counted_executor import CountedExecutor, CountedSession, SESSION_MEMORY_READ, reviewed_pack
from chaosgen.lab.counted_session import failure_diagnostic
from chaosgen.lab.approved_bridge import write


def allowed_command(args, hosts):
    """Closed remote command set; forbids stage, arm, stop and lock mutation."""
    if not isinstance(args, (list, tuple)) or not args: return False
    args = list(args)
    if args[0] == 'ssh':
        if len(args) != 10 or args[1:8] != ['-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes', '-o', 'ConnectTimeout=5']:
            return False
        if args[8] not in {'vagrant@'+v for v in hosts.values()}: return False
        return args[9] in {
            'sudo -n python3 -I -S -B /opt/chaosgen-lab/lab_resource_guard.py inventory',
            'sudo -n python3 -I -S -B -c '+shlex.quote(SESSION_MEMORY_READ),
        }
    if args[0] != 'kubectl': return False
    if args[1:7] == ['--context', 'default', '--namespace', 'default', '--request-timeout=5s', 'get']:
        return (len(args) == 12 and args[7:9] == ['pods', '-l'] and
                args[9] in {'app=recommendationservice', 'app=paymentservice', 'app=productcatalogservice', 'app=shippingservice'}
                and args[10] == '-o' and args[11].startswith('jsonpath='))
    return (args[1:7] == ['--request-timeout=5s', '--context', 'default', '--namespace', 'chaosgen-lab-rehearsal', 'get']
            and args[7:] == ['configmap', 'lab-resource-global', '-o', 'json'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pack', type=Path, required=True)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--duration', type=int, required=True)
    parser.add_argument('--approved', action='store_true')
    args = parser.parse_args()
    if not args.approved or not 3600 <= args.duration <= 5400:
        raise ValueError('Explicit approval and 60–90 minute duration required')
    pack = reviewed_pack(args.pack, args.sha256)
    directory = Path(pack['evidence_directory'])
    marker = directory/'SOAK_ONLY.json'
    if not directory.is_relative_to(ROOT/'scratch') or not marker.is_file() or not pack.get('soak_only'):
        raise ValueError('Precreated exclusive SOAK_ONLY evidence directory required')
    if hashlib.sha256(Path(__file__).read_bytes()).hexdigest() != pack.get('soak_source_sha256'):
        raise ValueError('Soak source pin differs')
    if any((directory/n).exists() for n in ('session.json', 'soak-result.json', 'SOAK-attempts.jsonl')):
        raise ValueError('Soak output already exists; no resume or retry')
    executor = CountedExecutor(args.pack, args.sha256)
    executor.owner_approval = {'owner': 'A', 'pack_sha256': args.sha256, 'session_id': pack['session_id'],
        'until': (datetime.now(timezone.utc)+timedelta(seconds=args.duration+1800)).isoformat(),
        'approved_at_utc_uncorrected': datetime.now(timezone.utc).isoformat(), 'approved_monotonic': time.monotonic()}
    binding_path = ROOT/pack['soak_binding']['path']
    if hashlib.sha256(binding_path.read_bytes()).hexdigest() != pack['soak_binding']['sha256']:
        raise ValueError('Saved read-only binding differs')
    binding = json.loads(binding_path.read_bytes())
    first = pack['cells'][0]
    if binding['identity'] != first['identity']: raise ValueError('Soak identity differs from saved binding')
    executor.bindings[first['identity']['episode']] = binding
    baseline_path = ROOT/pack['soak_baselines']['path']
    if hashlib.sha256(baseline_path.read_bytes()).hexdigest() != pack['soak_baselines']['sha256']:
        raise ValueError('Saved baseline differs')
    first_snapshot = json.loads(baseline_path.read_text(encoding='utf-8').splitlines()[0])
    executor.baselines = {o['service']: o['target'] for o in first_snapshot['observations']}
    if set(executor.baselines) != {c['identity']['service'] for c in pack['cells']}:
        raise ValueError('Exact four-service baseline required')
    for observation in first_snapshot['observations']:
        for source in observation['error_counts']['slow']['sources']:
            executor.control._frontend_series_inventory[source['series_sha256']] = source['status']
    if not any(status.startswith('5') for status in executor.control._frontend_series_inventory.values()):
        raise ValueError('Prior observed 5xx counter inventory required for soak')
    original_popen = subprocess.Popen
    def guarded_popen(args, *positional, **keywords):
        if not allowed_command(args, executor.control.HOSTS):
            raise PermissionError('Soak forbids non-read-only subprocess commands')
        return original_popen(args, *positional, **keywords)
    subprocess.Popen = guarded_popen
    runner = CountedSession(pack['mode'], pack['cells'], directory)
    began = time.monotonic()
    result = {'status': 'RUNNING', 'faults_injected': 0, 'staging': False, 'arming': False,
              'lock_mutation': False, 'requested_seconds': args.duration, 'pack_sha256': args.sha256}
    try:
        outcome = runner.observe(executor, directory, 'SOAK', args.duration)
        if outcome is None: raise ValueError('Expected post-removal policy was not active')
        result.update(status='PASS_WITH_GAPS' if outcome['gaps'] else 'PASS',
                      elapsed_seconds=time.monotonic()-began, gaps=outcome['gaps'],
                      total_gap_seconds=outcome['gap_seconds'])
        return 0
    except BaseException as exc:
        result.update(status='FAILED_NO_RETRY', exception_type=type(exc).__name__,
                      diagnostic=failure_diagnostic(exc), elapsed_seconds=time.monotonic()-began)
        raise
    finally:
        subprocess.Popen = original_popen
        events_path = directory/'SOAK-attempts.jsonl'
        events = [json.loads(line) for line in events_path.read_text(encoding='utf-8').splitlines()] if events_path.exists() else []
        attempts = [x for x in events if x['event'] == 'attempt']
        result['attempt_count'] = len(attempts)
        result['handled_transient_count'] = sum(x['category'] in {'TransientReadError', 'CounterIntervalError'} for x in attempts)
        result['gap_episodes'] = sum(x['event'] == 'gap_open' for x in events)
        result['open_gap_at_end'] = result['gap_episodes'] > sum(x['event'] == 'gap_closed' for x in events)
        result['gap_rate_per_hour'] = result['gap_episodes']*3600/result['elapsed_seconds'] if result['elapsed_seconds'] else 0
        result['read_events'] = sum(x['event'] == 'read' for x in events)
        result['unhandled_exception_count'] = 0 if result['status'] in {'PASS', 'PASS_WITH_GAPS'} else 1
        write(directory/'soak-result.json', result)
        print(json.dumps(result), flush=True)


if __name__ == '__main__':
    try: raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({'status': 'SOAK_FAILED', 'exception_type': type(exc).__name__}), flush=True)
        raise SystemExit(2)
