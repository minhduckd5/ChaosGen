"""Preview fixed local VM commands or project invented fixtures; no SSH/dispatch."""
from __future__ import annotations
import argparse
import json
from pathlib import Path

from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ingestion import lab_domain_vm_reader as v
from chaosgen.ingestion import lab_domain_reader_runtime as r


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("plan", "fixture", "operator"))
    parser.add_argument("--spec", required=True)
    parser.add_argument("--spec-sha256", required=True)
    parser.add_argument("--responses")
    parser.add_argument("--responses-sha256")
    parser.add_argument("--binding")
    parser.add_argument("--binding-sha256")
    parser.add_argument("--code-sha256")
    parser.add_argument("--dependencies", action="append", default=[])
    parser.add_argument("--operator-approval")
    parser.add_argument("--operator-read-authorized", action="store_true")
    parser.add_argument("--output")
    args = parser.parse_args(argv)
    try:
        spec = b.read_hashed_json(args.spec, args.spec_sha256, maximum_bytes=2**20)
        v.validate_spec(spec)
        if args.mode == "plan":
            result = {"schema": "lab-domain-vm-read-preview/1", "spec_sha256": b.digest(spec),
                      "container_read": v.docker_argv(spec, "container"), "code_sha256": r.code_hashes(),
                      "code_binding_sha256": b.digest(r.code_hashes()), "execution_authorized": False}
        elif args.mode == "operator":
            if not args.operator_read_authorized or not args.operator_approval or not args.code_sha256 or not args.output or not args.binding or not args.binding_sha256:
                raise ValueError("Explicit operator VM authority/binding/code/output required")
            import sys
            if getattr(sys, "_repository_synthetic_guard", False):
                raise PermissionError("Real VM acquisition forbidden in synthetic validation")
            binding = b.read_hashed_json(args.binding, args.binding_sha256, maximum_bytes=2**20)
            output = Path(args.output)
            if not output.is_absolute() or output.exists():
                raise ValueError("New absolute VM output required")
            with output.with_name(output.name + ".claim.json").open("xb") as claim:
                claim.write(b.canonical({"spec_sha256": b.digest(spec), "binding_sha256": b.digest(binding),
                                         "code_binding_sha256": args.code_sha256, "scope": "vm_metadata_only"}))
            result = r.collect_vm(spec, binding, dependencies=args.dependencies, expected_code=args.code_sha256,
                                  operator_approval=args.operator_approval)
            b.write_new(output, b.canonical(result))
            print(json.dumps({"status": "projected", "sha256": b.file_digest(output), "capture_authorized": False}))
            return 0
        else:
            if not args.responses or not args.responses_sha256:
                raise ValueError("Pinned invented VM fixture required")
            raw = b.read_hashed_json(args.responses, args.responses_sha256, maximum_bytes=8 * 2**20)
            if set(raw) != {"schema", "provenance", "responses"} or raw["schema"] != "lab-domain-vm-response-fixture/1" or raw["provenance"] != "synthetic_fixture":
                raise ValueError("Invented VM fixture required")
            result = v.fixture_document(spec, raw["responses"])
        print(json.dumps(result, sort_keys=True, allow_nan=False))
        return 0
    except r.CollectionFailure as failure:
        from scripts.read_lab_domain_metadata import retain_failure
        return retain_failure(args.output, failure)
    except (ValueError, TypeError, KeyError, AttributeError, OSError):
        print('{"status":"rejected","execution_authorized":false}')
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
