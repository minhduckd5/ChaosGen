"""CLI: collect a lab-pod-resource-capture/1 file from the pinned lab Prometheus (read-only).

The collector lives in chaosgen.ingestion.live_evidence and is shared with the Analyze API.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from chaosgen.ingestion.frozen_prometheus import SOURCE_APPROVAL_SHA256, load_source  # noqa: E402
from chaosgen.ingestion.live_evidence import (  # noqa: E402,F401
    ROSTER, Prometheus, collect_resources as collect, inventory,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=int, required=True, help="UTC epoch seconds, minute aligned")
    parser.add_argument("--end", type=int, required=True, help="UTC epoch seconds, minute aligned")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    source = load_source(ROOT, SOURCE_APPROVAL_SHA256)
    capture = collect(Prometheus(source["origin"]), args.start, args.end)
    with args.out.open("x", encoding="utf-8") as stream:
        json.dump(capture, stream, separators=(",", ":"), allow_nan=False)
    print(json.dumps({"out": str(args.out), "services": sorted(capture["bindings"]), "items": len(capture["items"])}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
