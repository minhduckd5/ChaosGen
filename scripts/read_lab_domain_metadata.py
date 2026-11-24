"""Emit a closed operator read plan or project explicit invented fixture bytes.

Neither mode launches kubectl/HTTP. Real operator acquisition is a separate mode
added only with its bounded supervisor; this CLI has no ambient live default.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path

from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ingestion import lab_domain_read_policy as p
from chaosgen.ingestion import lab_domain_reader_runtime as r


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("plan", "fixture", "operator"))
    parser.add_argument("--plan", required=True)
    parser.add_argument("--plan-sha256", required=True)
    parser.add_argument("--responses")
    parser.add_argument("--responses-sha256")
    parser.add_argument("--kubectl")
    parser.add_argument("--kubectl-sha256")
    parser.add_argument("--kubeconfig", help="Operator-local single-context JSON; never send this file to AI")
    parser.add_argument("--kubeconfig-sha256")
    parser.add_argument("--dependencies", action="append", default=[])
    parser.add_argument("--code-sha256")
    parser.add_argument("--operator-approval")
    parser.add_argument("--operator-read-authorized", action="store_true")
    parser.add_argument("--output")
    args = parser.parse_args(argv)
    try:
        plan = b.read_hashed_json(args.plan, args.plan_sha256, maximum_bytes=2**20)
        requests = p.planned_requests(plan)
        if args.mode == "plan":
            result = {"schema": "lab-domain-operator-read-preview/1", "plan_sha256": b.digest(plan),
                      "code_sha256": r.code_hashes(), "code_binding_sha256": b.digest(r.code_hashes()),
                      "requests": requests, "execution_authorized": False}
        elif args.mode == "operator":
            if args.plan_sha256 != b.digest(plan):
                raise ValueError("Canonical JSON plan bytes required for immutable import")
            if not args.operator_read_authorized or not args.operator_approval or not args.code_sha256 or not args.output:
                raise ValueError("Separate operator authority, code pin and new output required")
            import sys
            if getattr(sys, "_repository_synthetic_guard", False):
                raise PermissionError("Real acquisition forbidden in synthetic validation")
            output = Path(args.output)
            if not output.is_absolute() or output.exists():
                raise ValueError("New absolute output required")
            with output.with_name(output.name + ".claim.json").open("xb") as claim:
                claim.write(b.canonical({"plan_sha256": b.digest(plan), "code_binding_sha256": args.code_sha256,
                                         "operator_approval": args.operator_approval, "scope": "metadata_only"}))
            result = r.collect(plan, local={key: getattr(args, key) for key in ("kubectl", "kubectl_sha256", "kubeconfig", "kubeconfig_sha256")},
                               dependencies=args.dependencies, expected_code=args.code_sha256, operator_approval=args.operator_approval)
            b.write_new(output, b.canonical(result))
            print(json.dumps({"status": "projected", "sha256": b.file_digest(output), "capture_authorized": False}))
            return 0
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
    except r.CollectionFailure as failure:
        return retain_failure(args.output, failure)
    except (ValueError, TypeError, KeyError, OSError):
        print('{"status":"rejected","execution_authorized":false}')
        return 2


def retain_failure(output, failure):
    reference = None
    try:
        path = Path(output).with_name(Path(output).name + ".failure.json")
        b.write_new(path, b.canonical(failure.evidence)); reference = b.file_digest(path)
    except (OSError, ValueError, TypeError):
        pass
    print(json.dumps({"status": "rejected", "failure_sha256": reference, "capture_authorized": False, "scoring_allowed": False}))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
