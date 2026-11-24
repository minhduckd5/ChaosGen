"""Owner-approved no-fault recovery observation; never stages, arms, fits or unlocks."""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), 'H:/Project/AIO-Chaos-Tool/.venv/Lib/site-packages']
from chaosgen.lab.cpu_pilot import CpuPilotExecutor
from chaosgen.lab.error_safety import install
from chaosgen.lab.approved_bridge import write


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trial', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--owner', required=True)
    parser.add_argument('--until', required=True)
    parser.add_argument('--approved', action='store_true')
    args = parser.parse_args()
    if not args.approved or not args.owner.strip():
        raise PermissionError('Explicit named owner approval required for read-only recovery')
    until = datetime.fromisoformat(args.until)
    if until.tzinfo is None or until.timestamp()-time.time() < 1500:
        raise ValueError('Owner window must cover all recovery checks')
    trial = args.trial.resolve(); output = args.output.resolve()
    if not trial.is_relative_to(ROOT/'scratch') or not output.is_relative_to(ROOT/'scratch'):
        raise ValueError('Known local lab evidence paths required')
    state = json.loads((trial/'session.json').read_bytes())
    cell = trial/'memory-qualification-attempt-01'
    label = json.loads((cell/'actual-label.json').read_bytes())
    receipt = json.loads((cell/'controller-receipt.json').read_bytes())
    binding = json.loads((cell/'binding.json').read_bytes())
    assert state['phase'] == 'STOPPED_NO_RESUME' and len(state['cells']) == 1
    assert all(receipt[k] is True for k in ('completed', 'cleanup_confirmed', 'global_lock_released'))
    assert label['counted'] is False and label['kind'] == 'memory' and label['dose'] == 'full'
    assert 119 <= label['removed_monotonic']-label['onset_monotonic'] <= 125
    identity = binding['identity']; worker = 'k3s-worker1'
    if identity['service'] != 'recommendationservice' or identity['pod_uid'] != label['pod_uid']:
        raise ValueError('Only the recorded full-memory trial target is eligible')
    output.mkdir(parents=True, exist_ok=False)
    executor = CpuPilotExecutor(); install(executor.control, executor.first)
    control = executor.control; began = time.monotonic(); observations = 0
    result = {'status': 'OBSERVING_NO_FAULTS', 'episode': label['episode'], 'faults_injected': 0,
              'original_trial_status': state['phase'], 'original_trial_qualified': False,
              'actual_fault_expiry_cleanup_verified': True, 'owner': args.owner, 'until': args.until,
              'original_state_sha256': hashlib.sha256((trial/'session.json').read_bytes()).hexdigest()}
    stage = 'initial_workers_clear'
    try:
        if not control.workers_clear(): raise ValueError('Workers not clear; no automatic unlock')
        intervals = control.scrape_intervals()
        while True:
            if time.time() >= until.timestamp(): raise PermissionError('Owner window expired')
            stage = 'source_intervals'
            if control.scrape_intervals() != intervals: raise ValueError('Scrape configuration changed')
            stage = 'target_frontend_snapshot'
            value = control.snapshot(identity, worker, intervals)
            stage = 'target_frontend_health'
            control.healthy(value, time.time(), identity, binding['baseline_target'])
            stage = 'idle_global_lock'
            lock = control.kubectl('get', 'configmap', control.LOCK, '-o', 'json')['data']
            if lock != {'phase': 'idle', 'episode': '', 'worker': ''}: raise ValueError('Unexpected active lock')
            observations += 1
            elapsed = time.monotonic()-began
            with (output/'observations.jsonl').open('a', encoding='utf-8') as stream:
                stream.write(json.dumps(value, allow_nan=False)+'\n')
            write(output/'progress.json', {'elapsed_seconds': elapsed, 'observations': observations, 'latest': value})
            if elapsed >= 1320: break
            time.sleep(min(12, 1320-elapsed))
        stage = 'fresh_thirty_minute_history'
        if time.time()-datetime.fromisoformat(label['removed_utc']).timestamp() < 32*60:
            raise ValueError('Required post-fault clean gap is incomplete')
        history = executor.first.calm_history(identity, worker, intervals)
        write(output/'fresh-history.json', history)
        stage = 'source_clock_alignment'
        executor.clock(output)
        stage = 'final_workers_clear'
        if not control.workers_clear(): raise ValueError('Worker state uncertain')
        result.update(status='COMPLETE', elapsed_seconds=time.monotonic()-began, observations=observations,
                      fresh_thirty_minute_history_validated=True, workers_clear=True,
                      qualification='Separate no-fault recovery attestation; never rewrites or resumes the failed trial')
        print(json.dumps({k:v for k,v in result.items() if k!='original_state_sha256'}), flush=True)
        return 0
    except BaseException as exc:
        command = getattr(exc, 'cmd', None)
        result.update(status='FAILED_NO_RETRY', failed_stage=stage, exception_type=type(exc).__name__,
                      timeout_seconds=getattr(exc, 'timeout', None),
                      command_executable=Path(command[0]).name if isinstance(command, (list, tuple)) and command else None)
        raise
    finally:
        write(output/'result.json', result)


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({'status': 'RECOVERY_FAILED_NO_FAULT_OR_RETRY', 'exception_type': type(exc).__name__}), flush=True)
        raise SystemExit(2)
