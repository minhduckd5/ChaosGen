"""Operator CLI; default validation is offline and never opens a transport."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from chaosgen.ingestion import lab_domain_runner as runner


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "mode",
        nargs="?",
        default="validate",
        choices=("validate", "fixture", "capture", "seal"),
    )
    parser.add_argument("--registration", type=Path)
    parser.add_argument("--registration-sha256")
    parser.add_argument("--catalogue", type=Path)
    parser.add_argument("--catalogue-sha256")
    parser.add_argument("--approval", type=Path)
    parser.add_argument("--approval-sha256")
    parser.add_argument("--before", type=Path)
    parser.add_argument("--before-sha256")
    parser.add_argument("--after", type=Path)
    parser.add_argument("--after-sha256")
    parser.add_argument("--observer-before", type=Path)
    parser.add_argument("--observer-before-sha256")
    parser.add_argument("--observer-after", type=Path)
    parser.add_argument("--observer-after-sha256")
    parser.add_argument("--primary", type=Path)
    parser.add_argument("--backup", type=Path)
    parser.add_argument("--capture-sha256")
    parser.add_argument("--fixture-responses", type=Path)
    parser.add_argument("--fixture-responses-sha256")
    args = parser.parse_args(argv)

    def required(*names):
        if any(getattr(args, name) is None for name in names):
            parser.error("Required explicit arguments: " + ", ".join(names))

    def observer_document(phase):
        path = getattr(args, "observer_" + phase)
        digest = getattr(args, "observer_" + phase + "_sha256")
        if path is None and digest is None:
            return None
        required("observer_" + phase, "observer_" + phase + "_sha256")
        return runner.checked_json(path, digest, maximum_bytes=9 * 2**20)

    if args.mode == "seal":
        required("primary", "backup", "capture_sha256", "after", "after_sha256")
        after = runner.checked_json(args.after, args.after_sha256)
        result = runner.seal(args.primary, args.backup, args.capture_sha256, after,
                             observer_after=observer_document("after"), now=time.time)
    else:
        required(
            "registration",
            "registration_sha256",
            "catalogue",
            "catalogue_sha256",
            "approval",
            "approval_sha256",
        )
        hashes = {
            "registration": args.registration_sha256,
            "catalogue": args.catalogue_sha256,
            "approval": args.approval_sha256,
        }
        registration = runner.checked_json(args.registration, hashes["registration"])
        catalogue = runner.checked_json(args.catalogue, hashes["catalogue"])
        approval = runner.checked_json(args.approval, hashes["approval"])
        result = runner.validate_inputs(
            registration, catalogue, approval, hashes, now=time.time()
        )
        if args.mode in ("fixture", "capture"):
            required("primary", "backup", "before", "before_sha256")
            before = runner.checked_json(args.before, args.before_sha256)
            transport = None
            if args.mode == "fixture":
                required("fixture_responses", "fixture_responses_sha256")
                if registration["context"] != "fixture":
                    raise PermissionError(
                        "Fixture CLI cannot admit actual registration"
                    )
                data = runner.checked_json(
                    args.fixture_responses, args.fixture_responses_sha256
                )
                if (
                    set(data) != {"schema", "provenance", "responses"}
                    or data["schema"] != "lab-domain-fixture-responses/1"
                    or data["provenance"] != "synthetic_fixture"
                ):
                    raise PermissionError(
                        "Explicit synthetic response fixture required"
                    )

                def transport(request):
                    return data["responses"][runner.b.digest(request)]
            elif (
                registration["context"] == "fixture"
                or args.fixture_responses is not None
            ):
                raise PermissionError(
                    "Actual capture mode requires separate approved actual inputs"
                )
            result = runner.capture(
                registration,
                catalogue,
                approval,
                hashes,
                before,
                args.primary,
                args.backup,
                transport=transport,
                observer_before=observer_document("before"),
                now=time.time,
            )
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, PermissionError, OSError, KeyError, TypeError) as exc:
        # Do not echo raw operator input, source responses or credentials.
        print("BLOCKED: " + type(exc).__name__, file=sys.stderr)
        raise SystemExit(2)
