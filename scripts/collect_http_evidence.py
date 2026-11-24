"""CLI: collect per-minute entry-point error, latency and traffic series (read-only).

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
from chaosgen.ingestion.live_evidence import PROVENANCE, QUERIES, collect_http as collect  # noqa: E402,F401


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=int, required=True, help="UTC epoch seconds, minute aligned")
    parser.add_argument("--end", type=int, required=True, help="UTC epoch seconds, minute aligned")
    parser.add_argument("--provenance", default=PROVENANCE)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    source = load_source(ROOT, SOURCE_APPROVAL_SHA256)
    document = collect(source["origin"], args.start, args.end, args.provenance)
    args.out.write_text(json.dumps(document, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    counts = {name: {k: len(v) for k, v in signals.items()} for name, signals in document["services"].items()}
    print(json.dumps({"out": str(args.out), "points": counts}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
