"""Preview fixed local VM commands or project invented fixtures; no SSH/dispatch."""
from __future__ import annotations
import argparse
import json

from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ingestion import lab_domain_vm_reader as v


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("plan", "fixture"))
    parser.add_argument("--spec", required=True)
    parser.add_argument("--spec-sha256", required=True)
    parser.add_argument("--responses")
    parser.add_argument("--responses-sha256")
    args = parser.parse_args(argv)
    try:
        spec = b.read_hashed_json(args.spec, args.spec_sha256, maximum_bytes=2**20)
        v.validate_spec(spec)
        if args.mode == "plan":
            result = {"schema": "lab-domain-vm-read-preview/1", "spec_sha256": b.digest(spec),
                      "container_read": v.docker_argv(spec, "container"), "execution_authorized": False}
        else:
            if not args.responses or not args.responses_sha256:
                raise ValueError("Pinned invented VM fixture required")
            raw = b.read_hashed_json(args.responses, args.responses_sha256, maximum_bytes=8 * 2**20)
            if set(raw) != {"schema", "provenance", "responses"} or raw["schema"] != "lab-domain-vm-response-fixture/1" or raw["provenance"] != "synthetic_fixture":
                raise ValueError("Invented VM fixture required")
            result = v.fixture_document(spec, raw["responses"])
        print(json.dumps(result, sort_keys=True, allow_nan=False))
        return 0
    except (ValueError, TypeError, KeyError, AttributeError, OSError):
        print('{"status":"rejected","execution_authorized":false}')
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
