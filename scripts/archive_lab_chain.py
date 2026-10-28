"""Owner backup of bridge evidence to a fresh D: directory, with SHA-256 checks."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil


def archive(source, destination):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if destination.exists() or destination.is_relative_to(source):
        raise ValueError('Fresh separate backup directory required')
    files = []
    for path in source.rglob('*'):
        if path.is_symlink() or not path.resolve().is_relative_to(source):
            raise ValueError('External evidence path denied')
        if path.is_file():
            if path.name.lower().startswith('.env') or path.suffix.lower() in ('.key', '.pem'):
                raise ValueError('Unexpected credential file; backup stopped')
            files.append(path)
    if not files:
        raise ValueError('Empty evidence directory')
    destination.mkdir(parents=True, exist_ok=False)
    hashes = {}
    for path in files:
        relative = path.relative_to(source)
        pin = hashlib.sha256(path.read_bytes()).hexdigest()
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        if hashlib.sha256(target.read_bytes()).hexdigest() != pin or hashlib.sha256(path.read_bytes()).hexdigest() != pin:
            raise ValueError('Backup or source changed; preserve partial evidence')
        hashes[relative.as_posix()] = pin
    receipt = {'source': str(source), 'sha256': hashes, 'verified': True, 'physical_drive_independence': 'not verified'}
    with (destination / 'backup-verification.json').open('x', encoding='utf-8') as stream:
        json.dump(receipt, stream, sort_keys=True, indent=2)
    return receipt


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--destination', type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1] / 'scratch/chain-review-20261027'
    if not args.source.resolve().is_relative_to(root.resolve()) or not args.destination.resolve().is_relative_to(Path('D:/ChaosGen-evidence').resolve()):
        raise ValueError('Backup scope must be this review pack to D:/ChaosGen-evidence')
    result = archive(args.source, args.destination)
    print(json.dumps({'verified': result['verified'], 'files': len(result['sha256'])}))
