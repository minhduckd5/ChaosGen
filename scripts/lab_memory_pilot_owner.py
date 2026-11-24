"""Memory pilot CLI; preview is offline and every other action requires explicit GO."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), 'H:/Project/AIO-Chaos-Tool/.venv/Lib/site-packages']
from chaosgen.lab.memory_pilot import MemoryPilot, MemoryExecutor, observe


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('preview', 'preflight', 'approve', 'observe', 'start'))
    parser.add_argument('--pack', type=Path, required=True)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--owner', default='')
    parser.add_argument('--owner-approved', action='store_true')
    args = parser.parse_args()
    pilot = MemoryPilot(args.pack, args.sha256)
    if args.action == 'preview':
        print(json.dumps({'status': 'REVIEW_REQUIRED', 'run_id': pilot.pack['run_id'],
                          'service': pilot.pack['service'], 'worker': pilot.pack['worker'],
                          'dose': 'low', 'termination': pilot.pack['termination'], 'duration_seconds': 30, 'network_accessed': False,
                          'identity': 'UNBOUND_UNTIL_READ_ONLY_PREFLIGHT'}))
        return 0
    if not args.owner_approved:
        raise PermissionError('Explicit owner GO required; pack preparation is not live approval')
    if args.action == 'approve':
        pilot.approve(args.owner)
        print(json.dumps({'status': 'APPROVED', 'run_id': pilot.pack['run_id'],
                          'binding': pilot.pack['binding'], 'expires_seconds': 7200}))
    elif args.action == 'preflight':
        print(json.dumps(pilot.preflight(MemoryExecutor())))
    elif args.action == 'observe':
        print(json.dumps(observe(pilot, MemoryExecutor())))
    else:
        pilot.start(MemoryExecutor())
        state = json.loads((pilot.directory/'state.json').read_bytes())
        print(json.dumps(state))
        return 0 if state['phase'] == 'COMPLETE' else 2
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({'status': 'STOPPED_NO_RETRY', 'exception_type': type(exc).__name__,
                          'reconcile_before_any_new_episode': True}))
        raise SystemExit(2)
