"""Offline seven-channel replay only; never calls an AI provider or lab."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path[:0] = [str(ROOT), str(Path(sys.executable).parent.parent / 'Lib/site-packages')]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--manifest-sha256', required=True)
    parser.add_argument('--csv', type=Path, required=True)
    parser.add_argument('--metadata', type=Path, required=True)
    parser.add_argument('--metadata-sha256', required=True)
    args = parser.parse_args()
    if hashlib.sha256(args.metadata.read_bytes()).hexdigest() != args.metadata_sha256:
        raise ValueError('Replay metadata changed')
    metadata = json.loads(args.metadata.read_text())
    if hashlib.sha256(args.csv.read_bytes()).hexdigest() != metadata['csv_sha256']:
        raise ValueError('Replay input changed')
    import pandas as pd
    from chaosgen.advisor.lab_replay_adapter import LabReplayAdapter
    raw = pd.read_csv(args.csv, index_col=0, parse_dates=True)
    result = LabReplayAdapter.load(args.bundle, manifest_sha256=args.manifest_sha256).infer(
        raw, service=metadata['service'], binding=metadata['binding'])
    result['input_provenance'] = metadata['input_provenance']
    print(json.dumps(result, sort_keys=True, allow_nan=False))


if __name__ == '__main__':
    main()
