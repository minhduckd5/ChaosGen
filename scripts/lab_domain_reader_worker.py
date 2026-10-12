"""GO-gated operator worker; never invoke directly or from synthetic tests."""
import json
from pathlib import Path
import sys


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
