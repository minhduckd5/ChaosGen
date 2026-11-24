"""Independent owner-only helper stop; default preflight never connects."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]
PACK = ROOT / 'scratch/chain-review-20261028-r2/halt-drill-pack.json'
PACK_SHA = 'c3cd27d2fa3f8d2ad9e8271655ff372cf18892cf031dee645d56fe403cb49867'
EPISODE = 'c705f4f3-1409-4e59-ae89-79046b1ace0a'
OUTPUT = ROOT / 'scratch/drill-stop-review-20261028-r4/owner-stop-results'


def checked_pack():
    if hashlib.sha256(PACK.read_bytes()).hexdigest() != PACK_SHA:
        raise ValueError('Drill pack changed')
    pack = json.loads(PACK.read_text())
    if pack['run_id'] != EPISODE or pack['gate_b']['identity']['episode'] != EPISODE:
        raise ValueError('Unexpected drill episode')
    for name, expected in pack['source_sha256'].items():
        path = (ROOT / name).resolve()
        if not path.is_relative_to(ROOT) or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError('Reviewed drill source changed')
    return pack


def remote(action, directory):
    args = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
            '-o', 'ConnectTimeout=2', 'vagrant@10.50.1.212',
            'sudo -n python3 -I -S -B /opt/chaosgen-lab/lab_resource_guard.py '
            + action + ' --episode ' + EPISODE]
    stamp = str(time.monotonic_ns())
    try:
        result = subprocess.run(args, capture_output=True, timeout=4)
    except subprocess.TimeoutExpired as exc:
        (directory / (stamp + '-' + action + '.stdout')).write_bytes(exc.stdout or b'')
        (directory / (stamp + '-' + action + '.stderr')).write_bytes(exc.stderr or b'')
        raise
    # Save native bytes before any JSON parse or receipt validation can fail.
    (directory / (stamp + '-' + action + '.stdout')).write_bytes(result.stdout)
    (directory / (stamp + '-' + action + '.stderr')).write_bytes(result.stderr)
    if result.returncode != 0:
        raise ValueError('Helper command failed; no retry')
    return json.loads(result.stdout) if action == 'status' else None


def measure(pack, call, report, ready=lambda: None):
    until = time.monotonic() + 180
    observed, last_negative, onset_lower, first_info = None, None, None, None
    while time.monotonic() < until:
        poll_start = time.monotonic()
        status = call('status')
        poll_end = time.monotonic()
        if status.get('stopped'):
            raise ValueError('Already stopped; no new attempt')
        if status.get('started'):
            request = status['state']['request']
            if any(request.get(k) != v for k, v in pack['gate_b']['identity'].items()):
                raise ValueError('Helper target identity drift')
            onset = datetime.fromisoformat(status['started_info']['onset_utc'])
            if onset.utcoffset() != timezone.utc.utcoffset(onset):
                raise ValueError('UTC onset required')
            if observed is None:
                observed, onset_lower = poll_end, last_negative
                first_info = status['started_info']
                report.update(observed_onset_monotonic=observed, worker_onset_utc=onset.isoformat(),
                    onset_poll_lower_monotonic=onset_lower, onset_poll_upper_monotonic=poll_end,
                    polling_uncertainty_seconds=None if onset_lower is None else poll_end - onset_lower,
                    operator_utc_status='uncorrected', timing_basis='10 seconds after first observed onset')
            elif status['started_info'] != first_info:
                raise ValueError('Onset receipt changed; reconcile')
            if poll_end - observed >= 10:
                break
        elif observed is not None:
            raise ValueError('Observed onset disappeared; reconcile')
        else:
            last_negative = poll_start
        ready()
        time.sleep(0.25)
    else:
        raise ValueError('No observed onset within owner wait budget')
    requested = time.time()
    began = time.monotonic()
    report.update(stop_requested_utc=datetime.fromtimestamp(requested, timezone.utc).isoformat(),
                  operator_utc_status='uncorrected', stop_requested_monotonic=began,
                  observation_relative_request_seconds=began - observed,
                  onset_relative_request_lower_seconds=began - observed,
                  onset_relative_request_upper_seconds=None if onset_lower is None else began - onset_lower,
                  stop_attempted=True)
    call('stop')
    after = call('status')
    elapsed = time.monotonic() - began
    stopped = after.get('stopped') or {}
    report.update(removal_upper_bound_seconds=elapsed, helper=after,
                  removal_confirmed_utc=datetime.now(timezone.utc).isoformat())
    valid = (stopped.get('episode') == EPISODE and stopped.get('reason') == 'owner_stop'
             and stopped.get('owned_workers_remaining') is False
             and after.get('state', {}).get('request') == request
             and after.get('started_info') == status['started_info'])
    report['removal_receipt_valid'] = valid
    report['around_ten_seconds_after_observation'] = 9 <= report['observation_relative_request_seconds'] <= 12
    report['onset_timing_bounded'] = onset_lower is not None
    report['removal_result'] = ('UNKNOWN' if not valid else 'FAIL_GE_60_SECONDS' if elapsed >= 60
                              else 'MISSED_30_SECOND_TARGET' if elapsed > 30 else 'REMOVAL_TARGET_MET')
    report['overall_drill_pass'] = False
    report['remaining'] = 'Controller cleanup, lock release, actual labels and seven-minute recovery require separate review'
    return valid and elapsed <= 30 and report['around_ten_seconds_after_observation'] and report['onset_timing_bounded']


def main():
    global PACK, PACK_SHA, EPISODE, OUTPUT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--owner-run', action='store_true')
    parser.add_argument('--pack', type=Path, default=PACK)
    parser.add_argument('--sha256', default=PACK_SHA)
    parser.add_argument('--episode', default=EPISODE)
    parser.add_argument('--output', type=Path, default=OUTPUT)
    args = parser.parse_args()
    PACK, PACK_SHA, EPISODE, OUTPUT = args.pack, args.sha256, args.episode, args.output
    pack = checked_pack()
    if pack.get('observer_directory') and OUTPUT.resolve() != Path(pack['observer_directory']).resolve():
        raise ValueError('Observer output must match reviewed pack')
    if not args.owner_run:
        print('Offline preflight: exact drill pins checked; no network or approval created.'); return 0
    OUTPUT.mkdir(exist_ok=False)
    report = {'episode': EPISODE, 'scope': 'independent helper stop only', 'stop_attempted': False,
              'overall_drill_pass': False, 'automatic_retry': False, 'operator_utc_status': 'uncorrected'}
    (OUTPUT / 'attempt.json').write_text(json.dumps(report, indent=2) + '\n')
    announced = False
    def ready(phase='OBSERVING'):
        nonlocal announced
        temporary = OUTPUT / ('ready-' + str(time.monotonic_ns()) + '.tmp')
        temporary.write_text(json.dumps({'run_id': EPISODE, 'pack_sha256': PACK_SHA,
                                        'phase': phase, 'updated_unix': time.time(),
                                        'operator_utc_status': 'uncorrected'}) + '\n')
        temporary.replace(OUTPUT / 'ready.json')
        if phase == 'OBSERVING' and not announced:
            print('Observer ready: ' + EPISODE + '; start the approved drill now.', flush=True)
            announced = True
    try:
        passed = measure(pack, lambda action: remote(action, OUTPUT), report, ready)
        return 0 if passed else 2
    except (Exception, KeyboardInterrupt) as exc:
        report.update(removal_result='UNKNOWN', exception_type=type(exc).__name__,
                      reconcile_no_retry=True)
        return 2
    finally:
        (OUTPUT / 'owner-stop-measurement.json').write_text(json.dumps(report, indent=2) + '\n')
        ready('STOPPED')
        hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in OUTPUT.iterdir() if p.is_file()}
        (OUTPUT / 'sha256.json').write_text(json.dumps(hashes, indent=2) + '\n')


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print('Stopped: ' + type(exc).__name__ + '; no automatic retry.')
        raise SystemExit(2)
