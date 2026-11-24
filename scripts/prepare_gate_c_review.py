"""Offline aggregate review and non-executable study skeleton; never fits or freezes."""
import argparse
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCAL = timezone(timedelta(hours=7))
SERVICES = ('recommendationservice', 'paymentservice', 'productcatalogservice', 'shippingservice')
EVIDENCE = ('cpu-pilot-success-20261030-b96f3f1f', 'memory-shipping-attempt02-20261030',
            'memory-recommendation-pilot-20261030', 'session-rehearsal-complete-20261030')


def digest(content):
    return hashlib.sha256(content).hexdigest()


def observations(value):
    if isinstance(value, dict):
        if 'signals' in value and 'collected_at' in value:
            yield value
        else:
            for child in value.values():
                yield from observations(child)
    elif isinstance(value, list):
        for child in value:
            yield from observations(child)


def estimate(observation):
    signals = observation['signals']
    ratio, rate = signals['errors'], signals['traffic']
    interval = observation['scrape_intervals']['otel-collector']
    if (any(type(v) not in (float, int) or not math.isfinite(v) for v in (ratio, rate, interval))
            or not 0 <= ratio <= 1 or rate <= 0 or not 0 < interval <= 30):
        raise ValueError('Unsupported saved health observation')
    window = math.ceil(4 * interval)
    return {'evaluation_local': datetime.fromtimestamp(observation['collected_at'], LOCAL).isoformat(),
            'ratio': ratio, 'window_seconds': window, 'requests_per_second': rate,
            'estimated_total': rate * window, 'estimated_5xx': ratio * rate * window,
            'raw_total': 'UNKNOWN', 'raw_5xx': 'UNKNOWN'}


def candidate(anchor, events):
    if anchor.tzinfo is None or anchor.second or anchor.microsecond:
        raise ValueError('Timezone-aware minute anchor required')
    rows = []
    for day in range(1, 8):
        start = anchor - timedelta(days=day)
        for role, minutes in (('learning', 104), ('healthy_evaluation', 127)):
            end = start + timedelta(minutes=minutes)
            overlap = [e['episode'] for e in events
                       if start.timestamp() - 90 <= e['conservative_exclude_end_epoch']
                       and end.timestamp() >= e['conservative_exclude_start_epoch']]
            rows.append({'role': role, 'start': start.isoformat(), 'end': end.isoformat(),
                         'known_exclusion_overlap': overlap, 'eligibility': 'UNKNOWN_PENDING_COMPLETE_SUPPORT'})
    return {'anchor': anchor.isoformat(), 'owner_window_end': (anchor + timedelta(hours=5)).isoformat(),
            'selected': False, 'support_candidates': rows}


def save(path, payload):
    content = (json.dumps(payload, indent=2, sort_keys=True, allow_nan=False) + '\n').encode()
    save_bytes(path, content)


def save_bytes(path, content):
    if path.exists():
        if path.read_bytes() != content:
            raise ValueError('Review output differs; choose a new directory')
    else:
        with path.open('xb') as handle:
            handle.write(content)


def build(output):
    output = Path(output).resolve()
    if not output.is_relative_to((ROOT / 'docs').resolve()):
        raise ValueError('Review outputs must stay under repository docs')
    inputs, rows = {}, []

    def read(path):
        content = path.read_bytes()
        inputs[path.relative_to(ROOT).as_posix()] = digest(content)
        return content

    for name in EVIDENCE:
        root = ROOT / 'docs/evidence' / name / 'run'
        paths = sorted(set(root.rglob('*progress.json')) | set(root.rglob('*observations.jsonl'))
                       | set(root.rglob('admission-history.json')))
        for path in paths:
            content = read(path)
            values = [json.loads(line) for line in content.splitlines()] if path.suffix == '.jsonl' else [json.loads(content)]
            for value in values:
                for observation in observations(value):
                    rows.append({'episode_group': name, 'source': path.relative_to(ROOT).as_posix(), **estimate(observation)})
    # This historical query grid differs from the original live evaluation grid.
    baseline = json.loads(read(ROOT / 'scratch/oct30-readonly-review-20261030/response-00.json'))
    matrix = {row['metric']['signal']: dict(row['values']) for row in baseline['data']['result']}
    onset = datetime.fromisoformat('2026-10-30T09:11:11.165496+00:00').timestamp()
    for tick, value in matrix['errors'].items():
        if tick >= onset - 1:
            continue
        observation = {'collected_at': tick, 'scrape_intervals': {'otel-collector': 30},
                       'signals': {'errors': float(value), 'traffic': float(matrix['traffic'][tick])}}
        rows.append({'episode_group': 'pre_cpu_historical_grid', 'source': 'scratch/oct30-readonly-review-20261030/response-00.json', **estimate(observation)})
    summary = []
    for group in sorted({r['episode_group'] for r in rows}):
        selected = [r for r in rows if r['episode_group'] == group]
        peak = max(selected, key=lambda r: r['ratio'])
        summary.append({'episode_group': group, 'saved_evaluations_including_repeated_support': len(selected),
                        'peak': peak, 'min_estimated_total': min(r['estimated_total'] for r in selected),
                        'max_estimated_total': max(r['estimated_total'] for r in selected)})
    exclusions = json.loads(read(ROOT / 'docs/lab-chain-final-20261030/exclusions-snapshot.json'))
    ledger = json.loads(read(ROOT / 'docs/lab-chain-final-20261030/ACTIVITY_LEDGER.json'))
    pack = json.loads(read(ROOT / 'docs/evidence/session-rehearsal-complete-20261030/pack.json'))
    if any(Path(name).is_absolute() or '..' in Path(name).parts or Path(name).suffix != '.py'
           or not name.startswith(('chaosgen/', 'scripts/')) for name in pack['source_sha256']):
        raise ValueError('Source pins escaped repository Python scope')
    pins = {name: digest(read(ROOT / name)) for name in pack['source_sha256']}
    anchors = [candidate(datetime(2026, 11, day, 8, tzinfo=LOCAL), exclusions['events']) for day in (1, 2, 3)]
    skeleton = {'schema': 'lab-counted-preparation/1', 'status': 'NON_EXECUTABLE_NOT_FROZEN',
                'mode': 'gate-c', 'anchor_status': 'OWNER_SELECTION_REQUIRED',
                'dose_qualification_decision': 'OWNER_DECISION_REQUIRED', 'current_source_sha256': pins,
                'runtime_identity_requirements': ['fresh_unique_episode', 'pod_uid', 'container_id', 'target_cgroup',
                                                  'cpu_limit_cores', 'memory_limit_bytes', 'exact_worker_binding'],
                'freeze_roles_required': ['bundle_manifest', 'bundle_artifact', 'recipe', 'exclusions', 'splits', 'label_schema', 'fit_admission'],
                'remaining_gates': ['review_error_policy_and_implement_if_approved', 'owner_anchor',
                                    'authorized_complete_export_and_full_support_exclusion_mask',
                                    'calm_review_and_separate_fit_freeze_authorization',
                                    'fresh_runtime_identity_and_source_clock_admission', 'final_review_and_GO'],
                'cells': [{'slot': f'gate-c-attempt-{2*i+j+1:02d}', 'service': service,
                           'worker': 'k3s-worker1' if i < 2 else 'k3s-worker2', 'kind': kind,
                           'dose': 'full' if i < 2 else 'low', 'duration_seconds': 120,
                           'execution_status': 'NOT_RUN'}
                          for i, service in enumerate(SERVICES) for j, kind in enumerate(('cpu', 'memory'))]}
    output.mkdir(parents=True, exist_ok=True)
    save(output / 'error-evidence.json', {'raw_counts': 'NOT_RECORDED_IN_THESE_OBSERVATIONS',
         'interpretation': 'rate times window is extrapolated, noninteger and overlapping; never sum windows or infer raw counts from a reciprocal ratio',
         'summary': summary})
    stream = io.StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=list(rows[0])); writer.writeheader(); writer.writerows(rows)
    save_bytes(output / 'error-windows.csv', stream.getvalue().encode())
    save(output / 'anchors.json', {'candidates': anchors, 'qualified_windows': [],
         'ledger_coverage': ledger['coverage'], 'selection_executed': False})
    save(output / 'eight-cell-skeleton.json', skeleton)
    save(output / 'input-hashes.json', inputs)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    build(parser.parse_args().output)
