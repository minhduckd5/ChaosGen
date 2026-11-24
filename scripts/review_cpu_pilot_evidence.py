"""Reproducible local analysis and exclusions; no network client or source edits."""
from datetime import datetime, timezone, timedelta
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT/'docs/lab-study-20261030'
PILOT = ROOT/'docs/evidence/cpu-pilot-success-20261030-b96f3f1f'


def read(path):
    return json.loads(path.read_bytes())


def save(name, value):
    data = json.dumps(value, indent=2, sort_keys=True, allow_nan=False)+'\n'
    path = OUT/name
    if path.exists() and path.read_text(encoding='utf-8') != data:
        raise FileExistsError('Existing review differs; preserve it')
    if not path.exists():
        path.write_text(data, encoding='utf-8')


def main():
    OUT.mkdir(exist_ok=True)
    old = read(ROOT/'scratch/gate-c-review-20261030/exclusion-flags.json')
    label_path = PILOT/'run/actual-fault-label.json'
    label = read(label_path)
    events = [row['actual_label'] for row in old['events']] + [label]
    exclusions = []
    for event in events:
        assert event['counted'] is False
        onset = datetime.fromisoformat(event['onset_utc']).timestamp()
        end = datetime.fromisoformat(event['removed_utc']).timestamp()
        assert end > onset
        label_hash = hashlib.sha256(label_path.read_bytes()).hexdigest() if event['episode'] == label['episode'] else None
        exclusions.append({'actual_label': event, 'episode': event['episode'], 'label_sha256': label_hash,
            'label_source': str(label_path.relative_to(ROOT)) if label_hash else 'scratch/gate-c-review-20261030/exclusion-flags.json#events',
            'conservative_exclude_start_epoch': onset-420, 'conservative_exclude_end_epoch': end+840})
    assert len({e['episode'] for e in exclusions}) == len(exclusions) == 4
    save('exclusions.json', {'schema': 'manual-fault-exclusion-record/2', 'events': exclusions,
        'automatic_training_mask_applied': False, 'scope': 'all four study services; known application faults only',
        'rule': '7 min pre-onset purge, actual fault, 7 min recovery and 7 min re-warm. Also exclude any feature row whose full raw support overlaps a fault; use the wider union. Add all future pilots before any healthy selection. Unknown alignment/removal remains excluded.'})
    recovery = read(PILOT/'run/recovery.json')['observations']
    controls = [json.loads(line) for line in (PILOT/'run/control/health.jsonl').read_text().splitlines()]
    removed = datetime.fromisoformat(label['removed_utc']).timestamp()
    nonzero = [x for x in recovery if x['signals']['errors'] > 0]
    peak = max(recovery, key=lambda x: x['signals']['errors'])
    def row(x):
        at = x['collected_at']
        return {'collection_utc': datetime.fromtimestamp(at, timezone.utc).isoformat(),
            'collection_local': datetime.fromtimestamp(at, timezone.utc).astimezone(timezone(timedelta(hours=7))).isoformat(),
            'seconds_after_removal': at-removed, 'error_ratio': x['signals']['errors'],
            'source_count_timestamp': x['signals']['count_clock']}
    histories = [read(PILOT/name) for name in ('preflight-results/history.json', 'run/before-stage/history.json')]
    save('cpu-error-review.json', {'label': label, 'first_nonzero': row(nonzero[0]), 'peak': row(peak),
        'nonzero_recovery_observations': [row(x) for x in nonzero],
        'controller_observation_error_range': [min(x['signals']['errors'] for x in controls), max(x['signals']['errors'] for x in controls)],
        'calm_receipts': [{'start': h['start'], 'end': h['end'], 'validated_minute_snapshots': h['validated_minute_snapshots'],
                           'latest_error_ratio': h['latest']['signals']['errors']} for h in histories],
        'full_30_minute_error_series': 'NOT_RETAINED: calm_history validated 31 snapshots but saved only the latest and acceptance receipt',
        'conclusion': 'Nonzero collected readings appear well after removal. Temporal association alone cannot establish fault causation or ordinary background range. Full pre-fault range cannot be reconstructed offline. No lab query authorized or made.',
        'measurement_limit': 'Collection time and underlying source scrape time differ; rates are rolling windows, not instantaneous requests. Repeated reads are not independent samples.'})
    print(json.dumps({'exclusion_events': len(exclusions), 'pilot_label_sha256': exclusions[-1]['label_sha256'], 'error_peak': row(peak)}))


if __name__ == '__main__':
    main()
