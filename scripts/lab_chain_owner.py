"""Default offline preview; all remote actions require explicit owner launch."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path[:0] = [str(ROOT), str(Path(sys.executable).parent.parent / 'Lib/site-packages')]


def main():
    from chaosgen.lab.approved_bridge import Bridge, RehearsedExecutor, checked_pack
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['preview', 'preflight', 'approve', 'start', 'halt'])
    parser.add_argument('--pack', type=Path, required=True)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--run-directory', type=Path, required=True)
    parser.add_argument('--owner', default='')
    parser.add_argument('--owner-approved', action='store_true')
    args = parser.parse_args()
    pack = checked_pack(args.pack, args.sha256)
    if args.action == 'preview':
        print(json.dumps({'run_id': pack['run_id'], 'network_accessed': False,
                          'target_readback': 'NOT_VERIFIED_LIVE', 'status': 'REVIEW_REQUIRED'})); return 0
    if not args.owner_approved:
        raise ValueError('Owner-only command; review and GO required')
    bridge = Bridge(args.pack, args.sha256, args.run_directory)
    if args.action == 'preflight':
        from chaosgen.lab.approved_bridge import write
        import time
        directory = Path(pack['preflight_directory'])
        if directory.resolve() == args.run_directory.resolve():
            raise ValueError('Preflight evidence must be outside the approval directory')
        directory.mkdir(parents=True, exist_ok=False)
        result = {'run_id': pack['run_id'], 'pack_sha256': args.sha256, 'passed': False, 'remote_read_only': True,
                  'operator_utc_status': 'uncorrected'}
        try:
            RehearsedExecutor().preflight(pack, directory)
            result['passed'] = True
        except Exception as exc:
            result['exception_type'] = type(exc).__name__
            raise
        finally:
            result['finished_unix'] = time.time()
            write(directory / 'result.json', result)
        print(json.dumps(result))
    elif args.action == 'approve':
        bridge.approve(args.owner)
    elif args.action == 'start':
        bridge.start(RehearsedExecutor())
        state = json.loads((args.run_directory / 'state.json').read_text())
        print(json.dumps({'run_id': pack['run_id'], 'phase': state['phase']}))
        return 0 if state['phase'] == 'COMPLETE' else 2
    else:
        result = bridge.halt(RehearsedExecutor())
        print(json.dumps(result))
        return 0 if result.get('confirmed') else 2
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({'status': 'STOPPED_NO_RETRY', 'exception_type': type(exc).__name__,
                          'reconcile_before_any_new_episode': True}))
        raise SystemExit(2)
