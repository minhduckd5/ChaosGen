"""Print a D1/D2 plan/review from explicitly supplied, pinned sanitized JSON.

No source acquisition, credential discovery, model loading or output-file writes.
"""
from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Load this stdlib-only module directly: ingestion.__init__ eagerly imports
# optional HTTP dependencies, which this offline CLI must not initialize.
SPEC = importlib.util.spec_from_file_location(
    "_offline_lab_domain_measurement", ROOT / "chaosgen/ingestion/lab_domain_measurement.py")
m = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(m)


def read_input(path, expected):
    # This denylist is defense in depth, not a sensitive-data classifier. The
    # operator must supply sanitized projections, never raw source/secret files.
    path = Path(path)
    forbidden = {".ssh", ".kube", "secrets", "backups", "sensitive",
                 "prospective-holdout", "lab-domain-test-b", "baseline-attestation"}
    if path.is_symlink() or path.suffix.lower() != ".json" or any(part.lower() in forbidden for part in path.resolve().parts):
        raise ValueError("Explicit sanitized JSON outside protected paths required")
    m.sha(expected)
    with path.open("rb") as handle:
        payload = handle.read(m.MAX_BYTES + 1)
    return m.pinned_json(payload, expected)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--projection", type=Path)
    parser.add_argument("--projection-sha256")
    parser.add_argument("--capture", type=Path)
    parser.add_argument("--capture-sha256")
    args = parser.parse_args(argv)
    if (args.projection is None) != (args.projection_sha256 is None):
        parser.error("Projection path and SHA256 must be supplied together")
    if (args.capture is None) != (args.capture_sha256 is None):
        parser.error("Capture path and SHA256 must be supplied together")
    if args.capture is not None and args.projection is not None:
        parser.error("Choose saved capture or supplied projection")
    try:
        manifest = read_input(args.manifest, args.manifest_sha256)
        if args.capture is not None:
            result = m.project(manifest, read_input(args.capture, args.capture_sha256))
        else:
            result = (m.prepare(manifest) if args.projection is None else
                      m.review(manifest, read_input(args.projection, args.projection_sha256)))
    except (ValueError, OSError, TypeError, OverflowError):
        # Never echo untrusted source values, file content or exception text.
        print('{"status":"BLOCKED","reason":"invalid_or_unavailable_pinned_input"}')
        return 2
    print(m.canonical(result).decode("ascii"))
    return 2 if result.get("status") == "BLOCKED" else 0


if __name__ == "__main__":
    raise SystemExit(main())
