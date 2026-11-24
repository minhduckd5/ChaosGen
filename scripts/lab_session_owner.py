"""Reviewed session CLI; offline preview is the default, no auto-resume."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), 'H:/Project/AIO-Chaos-Tool/.venv/Lib/site-packages']
from chaosgen.lab.counted_executor import (
    CPU_CHAIN_MODE, CPU_CHAIN_REMAINING_TARGETS, CPU_DEMO_MODE, CPU_DIAGNOSTIC_MODES, CountedExecutor, CountedSession,
    CpuChainSession, CpuDemoSession, MEMORY_CHAIN_MODE, MemoryChainSession, MemoryQualificationSession,
    RehearsalSession, reviewed_pack,
)
from chaosgen.lab.counted_session import failure_diagnostic
from chaosgen.lab.approved_bridge import write
from chaosgen.lab.telemetry_export import export_session
from chaosgen.lab.stop_alert import notify_stop


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pack', type=Path, required=True)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--owner-approved', action='store_true')
    parser.add_argument('--owner', default='')
    parser.add_argument('--until')
    parser.add_argument('--cancel', action='store_true')
    args = parser.parse_args()
    pack = reviewed_pack(args.pack, args.sha256)
    directory = Path(pack['evidence_directory'])
    if not args.owner_approved:
        print(json.dumps({'status': 'REVIEW_REQUIRED', 'mode': pack['mode'], 'cells': len(pack['cells']), 'network_accessed': False}))
        return 0
    if not args.owner.strip():
        raise PermissionError('Named reachable owner required')
    if args.cancel:
        if not directory.exists():
            raise ValueError('No session exists to cancel')
        write(directory/'cancel.json', {'session_id': pack['session_id'], 'owner': args.owner})
        state = json.loads((directory/'session.json').read_bytes())
        confirmed = None
        if state['phase'] == 'EXECUTING':
            cell = next(c for c in pack['cells'] if c['slot'] == state['active_slot'])
            control = CountedExecutor(args.pack, args.sha256).control
            control.remote(cell['worker'], 'stop', '--episode', cell['identity']['episode'])
            status = control.remote(cell['worker'], 'status', '--episode', cell['identity']['episode'])
            confirmed = bool(status.get('stopped') and status['stopped']['owned_workers_remaining'] is False
                             and status['stopped']['episode'] == cell['identity']['episode'])
        print(json.dumps({'status': 'CANCEL_REQUESTED', 'removal_confirmed': confirmed,
                          'qualification': 'Inspect session/worker cleanup; cancellation is not proof of removal'}))
        return 0 if confirmed is not False else 2
    until = datetime.fromisoformat(args.until) if args.until else None
    seconds = {'rehearsal': 3900, 'memory-qualification': 3600, CPU_DEMO_MODE: 3600,
               CPU_CHAIN_MODE: 7200, MEMORY_CHAIN_MODE: 10800}.get(pack['mode'], 18000)
    full_remaining_chain = pack['mode'] == CPU_CHAIN_MODE and len(pack['cells']) == len(CPU_CHAIN_REMAINING_TARGETS)
    if full_remaining_chain:
        seconds = 10800
    if until is None or until.tzinfo is None or (until-datetime.now(timezone.utc)).total_seconds() < seconds:
        raise ValueError('Insufficient explicit owner window for the complete session')
    not_before = pack.get('not_before_unix')
    if not_before is not None and time.time() < not_before:
        raise ValueError('Required post-fault clean gap has not elapsed')
    for record in pack.get('prerequisites', []):
        from chaosgen.lab.approved_bridge import pin
        path = (ROOT/record['path']).resolve()
        if not path.is_relative_to(ROOT) or pin(path) != record['sha256']:
            raise ValueError('Prerequisite evidence changed')
        prior = json.loads(path.read_bytes())
        if prior.get('status') != 'COMPLETE' or prior.get('episode') != record['episode']:
            raise ValueError('Required pilot did not qualify')
    runner_type = {'rehearsal': RehearsalSession, 'memory-qualification': MemoryQualificationSession,
                   CPU_DEMO_MODE: CpuDemoSession, CPU_CHAIN_MODE: CpuChainSession,
                   MEMORY_CHAIN_MODE: MemoryChainSession}.get(pack['mode'], CountedSession)
    runner = runner_type(pack['mode'], pack['cells'], directory)
    executor = CountedExecutor(args.pack, args.sha256)
    executor.owner_approval = {'owner': args.owner, 'pack_sha256': args.sha256,
                               'session_id': pack['session_id'], 'until': args.until,
                               'approved_at_utc_uncorrected': datetime.now(timezone.utc).isoformat(),
                               'approved_monotonic': time.monotonic()}
    # The runner creates its exclusive directory before the first observation.
    began = time.time()
    primary_failure = None
    try:
        result = runner.run(executor, owner_approved=True)
    except BaseException as exc:
        primary_failure = exc
        if directory.exists():
            write(directory/'session-failure.json', {'exception_type': type(exc).__name__,
                'timeout_seconds': getattr(exc, 'timeout', None), 'auto_resume': False,
                'diagnostic': failure_diagnostic(exc)})
            try:
                notify_stop(directory)
            except OSError:
                print(json.dumps({'status': 'STOP_ALERT_FAILED'}), flush=True)
        raise
    finally:
        if directory.exists():
            try:
                export_session(executor.control, directory/'telemetry', began-420, time.time()-60,
                               include_remaining_chain=full_remaining_chain or executor.retry_inventory or 'memory_scoring' in pack,
                               include_email=any(cell['identity']['service']=='emailservice' for cell in pack['cells']),
                               include_cart=any(cell['identity']['service']=='cartservice' for cell in pack['cells']),
                               include_redis=any(cell['identity']['service']=='redis-cart' for cell in pack['cells']))
            except Exception as exc:
                if primary_failure is None:
                    try:
                        notify_stop(directory)
                    except OSError:
                        print(json.dumps({'status': 'STOP_ALERT_FAILED'}), flush=True)
                    raise
                print(json.dumps({'export_exception_type': type(exc).__name__,
                                  'preserved_primary_exception_type': type(primary_failure).__name__}), flush=True)
    receipt = {'owner': args.owner, 'session_id': pack['session_id'],
               'phase': result['phase'], 'pack_sha256': args.sha256}
    if pack['mode'] in CPU_DIAGNOSTIC_MODES:
        receipt['counted'] = False
    write(directory/'owner-receipt.json', receipt)
    print(json.dumps({'status': result['phase'], 'cells': result['cells']}), flush=True)
    return 0 if result['phase'] in {'COMPLETE', 'COMPLETE_WITH_GAP'} else 2


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({'status': 'STOPPED_NO_RESUME', 'exception_type': type(exc).__name__}), flush=True)
        raise SystemExit(2)
