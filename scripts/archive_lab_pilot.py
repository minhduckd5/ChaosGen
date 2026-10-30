"""Preserve a closed, qualified academic pilot and verify its D: copy; no network."""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--review', type=Path, required=True)
    parser.add_argument('--name', required=True)
    args = parser.parse_args()
    if not re.fullmatch(r'[a-z0-9-]+', args.name):
        raise ValueError('Literal evidence name required')
    source = args.review.resolve()
    if not source.is_relative_to(ROOT/'scratch'):
        raise ValueError('Named workspace scratch review required')
    read = lambda p: json.loads(p.read_bytes())
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    pack = read(source/'pack.json')
    run, observer = Path(pack['run_directory']), Path(pack['observer_directory'])
    if read(run/'state.json')['phase'] != 'COMPLETE' or read(observer/'result.json')['passed'] is not True:
        raise ValueError('Qualified closed pilot required; preserve failures separately')
    output = ROOT/'docs/evidence'/args.name
    backup = Path('D:/ChaosGen-evidence')/args.name
    if output.exists() or backup.exists():
        raise FileExistsError('Evidence/backup exists; no overwrite')
    output.mkdir()
    for key in ('preflight_directory', 'observer_directory', 'run_directory', 'launcher_directory'):
        if key in pack:
            shutil.copytree(Path(pack[key]), output/key.removesuffix('_directory'))
    shutil.copyfile(source/'pack.json', output/'pack.json')
    recovery = read(run/'recovery.json')
    observations = recovery['observations']
    label = read(run/'actual-fault-label.json')
    report = {'status': 'COMPLETE', 'episode': pack['run_id'], 'service': pack['service'], 'worker': pack['worker'],
        'source_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
        'label': label, 'observer': read(observer/'result.json'), 'controller': read(run/'controller-receipt.json'),
        'postcheck': read(run/'postcheck.json'), 'binding': read(Path(pack['preflight_directory'])/'binding.json'),
        'recovery_seconds': recovery['elapsed_seconds'], 'recovery_observations': len(observations),
        'max_p95_ms': 1000*max(x['signals']['p95'] for x in observations),
        'max_error_ratio': max(x['signals']['errors'] for x in observations),
        'min_ready': min(x['signals']['ready_count'] for x in observations),
        'restart_values': sorted({x['target']['restarts'] for x in observations}),
        'duration_seconds': label['removed_monotonic']-label['onset_monotonic']}
    (output/'report.json').write_text(json.dumps(report, indent=2)+'\n', encoding='utf-8')
    (output/'SUMMARY.md').write_text('# '+args.name+'\n\nQualified uncounted memory pilot. '+pack['service']+' / '+pack['worker']+
        ', termination '+pack['termination']+', actual '+format(report['duration_seconds'], '.6f')+' s. Recovery '+format(report['recovery_seconds'], '.3f')+
        ' s, '+str(len(observations))+' observations, minimum ready '+str(report['min_ready'])+', maximum frontend error ratio '+str(report['max_error_ratio'])+
        ', maximum p95 '+str(report['max_p95_ms'])+' ms.\n\nSee report.json for page size, measured stop/expiry, caps, OOM/restarts, cleanup, lock and target readback. This is safety/qualification evidence, not detector evaluation or counted Gate C data.\n', encoding='utf-8')
    ledger = ROOT/'docs/lab-study-20261030/exclusions.json'
    exclusions = read(ledger)
    if any(e['episode'] == pack['run_id'] for e in exclusions['events']):
        raise ValueError('Episode already in exclusion ledger')
    label_path = output/'run/actual-fault-label.json'
    exclusions['events'].append({'episode': pack['run_id'], 'actual_label': label,
        'label_source': label_path.relative_to(ROOT).as_posix(), 'label_sha256': sha(label_path),
        'conservative_exclude_start_epoch': datetime.fromisoformat(label['onset_utc']).timestamp()-420,
        'conservative_exclude_end_epoch': datetime.fromisoformat(label['removed_utc']).timestamp()+840})
    ledger.write_text(json.dumps(exclusions, indent=2, sort_keys=True)+'\n', encoding='utf-8')
    (output/'sha256.json').write_text(json.dumps({p.relative_to(output).as_posix(): sha(p) for p in output.rglob('*') if p.is_file()}, indent=2)+'\n', encoding='utf-8')
    shutil.copytree(output, backup)
    files = [p for p in output.rglob('*') if p.is_file()]
    if not all(sha(p) == sha(backup/p.relative_to(output)) for p in files):
        raise ValueError('Recursive backup mismatch')
    verification = {'status': 'VERIFIED', 'files': len(files), 'destination': str(backup)}
    (output/'backup-verification.json').write_text(json.dumps(verification, indent=2)+'\n', encoding='utf-8')
    shutil.copyfile(output/'backup-verification.json', backup/'backup-verification.json')
    print(json.dumps({'summary': str(output/'SUMMARY.md'), **verification, 'duration': report['duration_seconds']}))


if __name__ == '__main__':
    main()
