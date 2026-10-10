"""Export approved synthetic source observation fixtures; never collect live metadata."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from chaosgen.ingestion.lab_domain_metadata import (
    build_fixture_document,
    export_fixture_observation,
    read_fixture_document,
)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("fixture", "assemble-fixture"))
    for name in (
        "registration",
        "registration-sha256",
        "primary",
        "backup",
        "run-id",
        "challenge",
    ):
        parser.add_argument(f"--{name}", required=True)
    parser.add_argument("--phase", choices=("before", "after"), required=True)
    parser.add_argument("--earliest", type=float, required=True)
    parser.add_argument("--latest", type=float, required=True)
    for name in ("input", "core", "configuration", "observations", "previous"):
        parser.add_argument(f"--{name}")
        parser.add_argument(f"--{name}-sha256")
    parser.add_argument("--fixture-clock", type=float)
    args = parser.parse_args(argv)
    required = (
        ("input",)
        if args.mode == "fixture"
        else ("core", "configuration", "observations")
    )
    for name in required:
        if getattr(args, name) is None or getattr(args, name + "_sha256") is None:
            parser.error(f"{args.mode} requires --{name} and --{name}-sha256")
    if args.previous is not None and args.previous_sha256 is None:
        parser.error("--previous requires --previous-sha256")
    try:
        registration = read_fixture_document(
            args.registration, args.registration_sha256
        )
        if args.mode == "assemble-fixture":
            options = {}
            if args.fixture_clock is not None:
                ticks = iter(args.fixture_clock + i * 0.001 for i in range(65))
                options["clock"] = lambda: next(ticks)
            if args.previous is not None:
                options["previous_observation"] = read_fixture_document(
                    args.previous, args.previous_sha256
                )
            document = build_fixture_document(
                registration,
                lambda: read_fixture_document(args.core, args.core_sha256),
                lambda: read_fixture_document(
                    args.configuration, args.configuration_sha256
                ),
                lambda: read_fixture_document(
                    args.observations, args.observations_sha256
                ),
                phase=args.phase,
                run_id=args.run_id,
                challenge=args.challenge,
                earliest=args.earliest,
                latest=args.latest,
                **options,
            )
            read_document = lambda: document
        else:
            read_document = lambda: read_fixture_document(args.input, args.input_sha256)
        receipt = export_fixture_observation(
            registration,
            read_document,
            args.primary,
            args.backup,
            phase=args.phase,
            run_id=args.run_id,
            challenge=args.challenge,
            earliest=args.earliest,
            latest=args.latest,
        )
    except (OSError, ValueError, TypeError, KeyError, PermissionError):
        # Do not echo arbitrary input values or paths into an error log.
        print(
            "Metadata export rejected; no live adapter or fallback is available.",
            file=sys.stderr,
        )
        return 2
    print(json.dumps(receipt, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
