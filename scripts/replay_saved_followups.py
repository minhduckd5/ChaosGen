"""Offline replay of retained successful follow-up samples; no outcome relabeling."""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), 'H:/Project/AIO-Chaos-Tool/.venv/Lib/site-packages']
from chaosgen.lab import error_safety
from chaosgen.lab.counted_admission import load_rehearsed


SITTINGS = (
    'scratch/gate-c-start-20261031/gate-c-amended7',
    'scratch/gate-c-relaunch-20261031',
    'scratch/memory-standalone-20261031',
    'scratch/memory-counter-v3-20261031',
    'scratch/gate-c-20261101T0825',
)


def replay_snapshot(observation, identity, baseline, original_healthy):
    tick = observation['collected_at']
    error_safety.check_recovery_signals(observation['signals'], tick, observation['scrape_intervals'], tick)
    counts = copy.deepcopy(observation['error_counts'])
    counts['policy'] = error_safety.VERSION
    error_safety.require_safe(counts)
    projected = {**observation, 'signals': {**observation['signals'], 'errors': 0.0}}
    original_healthy(projected, tick, identity, baseline)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists() or not args.output.resolve().is_relative_to((ROOT/'scratch').resolve()):
        raise ValueError('Exclusive local scratch output required')
    control = load_rehearsed('lab_safety_control')
    rows = []
    for location in SITTINGS:
        folder = ROOT/location
        candidates = [folder/'pack-v2.json', folder/'pack.json']
        path = next((p for p in candidates if p.exists()), None)
        if path is None: raise ValueError('Expected saved pack missing')
        pack = json.loads(path.read_bytes()); run = folder/'run'
        initial = sorted(run.glob('*/PRE_CALM-observations.jsonl'))
        if not initial: raise ValueError('Expected saved baseline missing')
        first = json.loads(initial[0].read_text(encoding='utf-8').splitlines()[0])
        baselines = {o['service']: o['target'] for o in first['observations']}
        inventory = {source['series_sha256']: source['status'] for o in first['observations']
                     for source in o['error_counts']['slow']['sources']}
        identities = {c['identity']['service']: c['identity'] for c in pack['cells']}
        windows = sorted(run.glob('*/FOLLOWUP-observations.jsonl'))
        if not windows: raise ValueError('Expected saved follow-up missing')
        for file in windows:
            count = 0
            for line in file.read_text(encoding='utf-8').splitlines():
                sample = json.loads(line)
                for observation in sample['observations']:
                    service = observation['service']
                    replay_snapshot(observation, identities[service], baselines[service], control.healthy)
                    current = {source['series_sha256']: source['status']
                               for source in observation['error_counts']['slow']['sources']}
                    if set(inventory)-set(current) or not any(status.startswith('5') for status in current.values()):
                        raise ValueError('Retained follow-up counter inventory is incomplete')
                    inventory.update(current)
                    count += 1
            rows.append({'path': file.relative_to(ROOT).as_posix(),
                         'sha256': hashlib.sha256(file.read_bytes()).hexdigest(), 'service_snapshots': count})
    output = {'status': 'PASS_RETAINED_SUCCESSFUL_SNAPSHOTS_ONLY', 'windows': rows,
              'window_count': len(rows), 'service_snapshot_count': sum(r['service_snapshots'] for r in rows),
              'historical_records_changed': False, 'detector_scoring': False, 'network_access': False,
              'counter_inventory_checked_against_retained_precall_baseline': True,
              'limitations': ['Original failed responses were not retained and cannot be replayed.',
                              'Recorded observations are successful snapshots only; no failure-rate estimate.',
                              'Collection-time timestamp is used, so real end-to-end latency is not replayed.',
                              'Policy label is changed only on an in-memory copy; historical outcomes are not reclassified.']}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(output, stream, indent=2, allow_nan=False); stream.write('\n')
    print(json.dumps({k: output[k] for k in ('status', 'window_count', 'service_snapshot_count')}))


if __name__ == '__main__': main()
