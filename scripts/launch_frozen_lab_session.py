"""Bounded, cancelable launch at the frozen anchor; the owner controller owns all faults."""
import argparse
from datetime import datetime
import json
import math
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), 'H:/Project/AIO-Chaos-Tool/.venv/Lib/site-packages']
from chaosgen.lab.counted_executor import reviewed_pack
from chaosgen.lab.approved_bridge import write
from chaosgen.lab.stop_alert import notify_stop


def alert_owner(slot, worker, evidence):
    message = (f'Gate C requires operator reconciliation: {slot} on {worker}.\n'
               'Execution cleanup or global-lock release is unconfirmed. Use the logged-in worker console '
               'and frozen stop/status commands. Do not clear the lock manually.\nEvidence: '+str(evidence))
    print(json.dumps({'status': 'OPERATOR_ACTION_REQUIRED', 'slot': slot, 'worker': worker,
                      'evidence': str(evidence)}), flush=True)
    if sys.platform == 'win32':
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, message, 'Gate C: worker console required', 0x10 | 0x10000)


def alert_stopped(evidence):
    """A separate process shows the dialog without blocking cleanup or export."""
    evidence = Path(evidence)
    try:
        notify_stop(evidence if evidence.is_dir() else evidence.parent/'launcher')
    except OSError:
        print(json.dumps({'status': 'STOP_ALERT_FAILED'}), flush=True)


def reconcile_alert(state, pack, directory):
    if not state.get('reconciliation_required') or not any(r['status'] == 'UNKNOWN' for r in state.get('cells', [])):
        return False
    slot = state.get('active_slot', 'UNRESOLVED_SLOT')
    cell = next((c for c in pack['cells'] if c['slot'] == slot), None)
    worker = cell['worker'] if cell else 'both workers'
    evidence = Path(pack['evidence_directory'])
    try:
        receipt = json.loads((evidence/slot/'control/receipt.json').read_bytes())
    except (OSError, json.JSONDecodeError):
        receipt = {}
    if all(receipt.get(k) is True for k in ('cleanup_confirmed', 'global_lock_released')):
        return False
    write(directory/'operator-alert.json', {'slot': slot, 'worker': worker, 'reason': 'Unconfirmed cleanup or lock release'})
    alert_owner(slot, worker, evidence)
    return True


def wait_anchor(anchor, until, cancel, *, clock=time):
    if type(anchor) not in (int, float) or not math.isfinite(anchor):
        raise ValueError('Finite frozen anchor required')
    wall, mono = clock.time(), clock.monotonic()
    if until-anchor < 18000 or anchor-wall < -60:
        raise ValueError('Late anchor or insufficient owner window; no automatic reschedule')
    while True:
        now = clock.time()
        current_mono = clock.monotonic()
        if cancel.exists(): raise PermissionError('Scheduled launch cancelled; no auto-resume')
        if abs((now-wall)-(current_mono-mono)) > .1:
            raise ValueError('Operator wall clock stepped; no clock changes or automatic reschedule')
        wall, mono = now, current_mono
        if until-now < 18000:
            raise ValueError('Owner window no longer covers the session')
        if now >= anchor:
            if now-anchor > 60: raise ValueError('Frozen anchor missed; no automatic reschedule')
            return
        clock.sleep(min(1, anchor-now))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pack', type=Path, required=True)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--owner', required=True)
    parser.add_argument('--until', required=True)
    parser.add_argument('--owner-approved', action='store_true')
    args = parser.parse_args()
    pack = reviewed_pack(args.pack, args.sha256)
    if pack['mode'] not in {'gate-c-amended7', 'gate-d'}:
        raise ValueError('Only the reviewed seven-cell Gate C or eight-cell Gate D can be scheduled here')
    until = datetime.fromisoformat(args.until)
    if until.tzinfo is None or not args.owner.strip():
        raise ValueError('Named reachable owner and timezone-aware window required')
    anchor = pack['not_before_unix']
    if not args.owner_approved:
        print(json.dumps({'status': 'SCHEDULE_REVIEW_REQUIRED', 'network_accessed': False,
                          'anchor': pack['freeze']['anchor'], 'cells': len(pack['cells'])})); return 0
    if Path(pack['evidence_directory']).exists():
        raise ValueError('Session evidence already exists; never resume or duplicate')
    directory = args.pack.resolve().parent/'launcher'; directory.mkdir(exist_ok=False)
    record = {'status': 'WAITING_FOR_FROZEN_ANCHOR', 'pack_sha256': args.sha256,
              'session_id': pack['session_id'], 'owner': args.owner, 'until': args.until,
              'anchor': pack['freeze']['anchor'], 'faults_dispatched': False, 'automatic_retry': False}
    write(directory/'started.json', record)
    print(json.dumps(record), flush=True)
    child = None
    try:
        wait_anchor(anchor, until.timestamp(), args.pack.resolve().parent/'launch-cancel.json')
        reviewed_pack(args.pack, args.sha256)
        cancel = args.pack.resolve().parent/'launch-cancel.json'
        if Path(pack['evidence_directory']).exists() or cancel.exists():
            raise ValueError('Session consumed or scheduled launch cancelled')
        args_list = [sys.executable, '-u', '-I', '-S', '-B', str(ROOT/'scripts/lab_session_owner.py'),
                     '--pack', str(args.pack.resolve()), '--sha256', args.sha256, '--owner-approved',
                     '--owner', args.owner, '--until', args.until]
        with (directory/'controller.stdout').open('x', encoding='utf-8') as stdout, (directory/'controller.stderr').open('x', encoding='utf-8') as stderr:
            child = subprocess.Popen(args_list, stdout=stdout, stderr=stderr,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            record.pop('faults_dispatched')
            record.update(status='OWNER_CONTROLLER_DISPATCHED', controller_pid=child.pid)
            write(directory/'dispatched.json', record); print(json.dumps(record), flush=True)
            state_path = Path(pack['evidence_directory'])/'session.json'
            previous = None; alerted = False; stop_alerted = False
            while child.poll() is None:
                if cancel.exists() and state_path.parent.exists() and not (state_path.parent/'cancel.json').exists():
                    write(state_path.parent/'cancel.json', {'session_id': pack['session_id'], 'owner': args.owner})
                    record['cancel_forwarded'] = True
                if state_path.exists():
                    try:
                        state = json.loads(state_path.read_bytes())
                    except (OSError, json.JSONDecodeError):
                        state = {}
                    current = (state.get('phase'), state.get('active_slot'))
                    if current != previous:
                        print(json.dumps({'session_phase': current[0], 'active_slot': current[1]}), flush=True)
                        previous = current
                    if state.get('phase') == 'STOPPED_NO_RESUME' and not stop_alerted:
                        alert_stopped(state_path.parent); stop_alerted = True
                    if not alerted:
                        alerted = reconcile_alert(state, pack, directory)
                time.sleep(.25)
            code = child.wait()
        state_path = Path(pack['evidence_directory'])/'session.json'
        try:
            state = json.loads(state_path.read_bytes()) if state_path.exists() else {}
        except (OSError, json.JSONDecodeError):
            state = {'phase': 'LOCAL_STATE_UNREADABLE'}
            if not alerted: alert_owner('UNRESOLVED_SLOT', 'both workers', state_path.parent)
        if not alerted: reconcile_alert(state, pack, directory)
        if (code != 0 or state.get('phase') not in {'COMPLETE', 'COMPLETE_WITH_GAP'}) and not stop_alerted:
            alert_stopped(state_path.parent); stop_alerted = True
        record.update(status=state['phase'] if code == 0 and state.get('phase') in {'COMPLETE', 'COMPLETE_WITH_GAP'} else 'STOPPED_NO_RETRY',
                      exit_code=code, session_phase=state.get('phase'), cells=state.get('cells'))
        print(json.dumps(record), flush=True)
        return 0 if record['status'] in {'COMPLETE', 'COMPLETE_WITH_GAP'} else 2
    except BaseException as exc:
        if child is not None and getattr(child, 'returncode', None) is None:
            cancel = args.pack.resolve().parent/'launch-cancel.json'
            if not cancel.exists():
                write(cancel, {'session_id': pack['session_id'], 'owner': args.owner,
                               'reason': 'Launcher stopped; controller must cancel rather than orphan the session'})
        record.update(status='STOPPED_NO_RETRY', exception_type=type(exc).__name__)
        alert_stopped(Path(pack['evidence_directory']))
        raise
    finally:
        write(directory/'result.json', record)


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({'status': 'LAUNCH_STOPPED_NO_RETRY', 'exception_type': type(exc).__name__}), flush=True)
        raise SystemExit(2)
