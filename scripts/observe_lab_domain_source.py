"""Observe hash-bound synthetic source fixtures; no live mode or discovery."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ingestion import lab_domain_metadata as m
from chaosgen.ingestion import lab_domain_observer as o


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("fixture",))
    for name in ("registration", "catalogue", "plan", "review", "approval", "responses"):
        parser.add_argument("--" + name, required=True)
        parser.add_argument("--" + name + "-sha256", required=True)
    for name in ("primary", "backup"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--phase", choices=("before", "after"), required=True)
    parser.add_argument("--earliest", type=float, required=True)
    parser.add_argument("--latest", type=float, required=True)
    parser.add_argument("--fixture-clock", type=float, required=True)
    parser.add_argument("--previous")
    parser.add_argument("--previous-sha256")
    args = parser.parse_args(argv)
    if bool(args.previous) != bool(args.previous_sha256):
        parser.error("--previous and --previous-sha256 must be supplied together")
    try:
        documents = {
            key: m.read_fixture_document(getattr(args, key), getattr(args, key + "_sha256")) for key in ("registration", "catalogue", "plan", "review", "approval")
        }
        hashes = {key: getattr(args, key + "_sha256") for key in documents}
        fixture = m.read_fixture_document(args.responses, args.responses_sha256)
        o.closed(fixture, {"schema", "provenance", "responses"})
        if (
            (
                fixture["schema"] != "lab-domain-observer-responses/1"
                or fixture["provenance"] != "synthetic_fixture"
            )
        ):
            raise PermissionError("Explicit synthetic responses required")
        reads = iter(fixture["responses"])

        def transport(request, *, timeout, maximum_bytes):
            record = next(reads)
            o.closed(record, {"request", "response"})
            if record["request"] != request or len(b.canonical(record["response"])) > maximum_bytes:
                raise ValueError("Fixture request or response byte budget mismatch")
            return record["response"]

        ticks = iter(args.fixture_clock + i * 0.001 for i in range(2 * o.MAX_READS + 2))
        previous = m.read_fixture_document(args.previous, args.previous_sha256) if args.previous else None
        result = o.observe_fixture(
            **documents,
            hashes=hashes,
            primary=args.primary,
            backup=args.backup,
            transport=transport,
            phase=args.phase,
            earliest=args.earliest,
            latest=args.latest,
            clock=lambda: next(ticks),
            monotonic=lambda: 0.0,
            previous=previous
        )
    except (OSError, ValueError, TypeError, KeyError, PermissionError, TimeoutError, StopIteration):
        print("Source observation rejected; no live transport or fallback.", file=sys.stderr)
        return 2
    print(
        json.dumps(
            {
                "schema": result["schema"],
                "result_sha256": b.digest(result),
                "observation_sha256": b.digest(result["observation"]),
                "live_proof": False,
                "scoring_allowed": False
            },
            sort_keys=True
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
