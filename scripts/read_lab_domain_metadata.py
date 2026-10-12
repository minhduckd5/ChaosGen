"""Emit a closed operator read plan or project explicit invented fixture bytes.

Neither mode launches kubectl/HTTP. Real operator acquisition is a separate mode
added only with its bounded supervisor; this CLI has no ambient live default.
"""
from __future__ import annotations
import argparse
import json

from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ingestion import lab_domain_read_policy as p


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("plan", "fixture"))
    parser.add_argument("--plan", required=True)
    parser.add_argument("--plan-sha256", required=True)
    parser.add_argument("--responses")
    parser.add_argument("--responses-sha256")
    args = parser.parse_args(argv)
    try:
        plan = b.read_hashed_json(args.plan, args.plan_sha256, maximum_bytes=2**20)
        requests = p.planned_requests(plan)
        if args.mode == "plan":
            result = {"schema": "lab-domain-operator-read-preview/1", "plan_sha256": b.digest(plan),
                      "code_sha256": p.code_hashes(), "requests": requests, "execution_authorized": False}
        else:
            if not args.responses or not args.responses_sha256:
                raise ValueError("Pinned invented response fixture required")
            fixture = b.read_hashed_json(args.responses, args.responses_sha256, maximum_bytes=8 * 2**20)
            if set(fixture) != {"schema", "provenance", "responses"} or fixture["schema"] != "lab-domain-operator-response-fixture/1" or fixture["provenance"] != "synthetic_fixture":
                raise ValueError("Invented response fixture required")
            payloads = {key: b.canonical(value) for key, value in fixture["responses"].items()}
            result = p.projected_document(plan, payloads)
        print(json.dumps(result, sort_keys=True, allow_nan=False))
        return 0
    except (ValueError, TypeError, KeyError, OSError):
        print('{"status":"rejected","execution_authorized":false}')
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
