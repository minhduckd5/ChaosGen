"""GO-gated operator worker; never invoke directly or from synthetic tests."""
import json
import hashlib
from pathlib import Path
import sys


def validate_source_pin(packet):
    root = Path(__file__).resolve().parents[1]
    names = {path.relative_to(root).as_posix() for path in (root / "chaosgen").rglob("*.py")} | {
        "scripts/lab_domain_reader_worker.py", "scripts/read_lab_domain_metadata.py", "scripts/read_lab_vm_metadata.py"}
    expected = packet.get("code_sha256")
    if not isinstance(expected, dict) or set(expected) != names:
        raise ValueError("Complete reader package source inventory required")
    if any(hashlib.sha256((root / name).read_bytes()).hexdigest() != expected[name] for name in names):
        raise ValueError("Reader package source changed before import")


def main():
    if not sys.flags.isolated or not sys.flags.no_site or len(sys.argv) != 1:
        return 2
    if sys.stdin.buffer.readline(4) != b"GO\n":
        return 2
    payload = sys.stdin.buffer.readline(2**20 + 2)
    if len(payload) > 2**20 + 1:
        return 2
    sys.dont_write_bytecode = True
    try:
        packet = json.loads(payload)
        validate_source_pin(packet)
        dependencies = packet["dependencies"]
        if not isinstance(dependencies, list) or len(dependencies) > 4 or any(not isinstance(path, str) or not Path(path).is_absolute() or Path(path).name != "site-packages" or not Path(path).is_dir() for path in dependencies):
            return 2
        sys.path[:0] = [str(Path(__file__).resolve().parents[1]), *dependencies]
        from chaosgen.ingestion import lab_domain_reader_runtime as r
        print(json.dumps(r.acquire_one(packet), sort_keys=True, separators=(",", ":"), allow_nan=False))
        return 0
    except Exception:
        # No credential, raw response, stderr or exception content is emitted.
        print('{"status":"rejected"}')
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
