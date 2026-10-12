"""File-only operator metadata importer; no live dispatch or score computation."""
import argparse
import json
import time

from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ingestion import lab_domain_operator_import as i


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("policy", "policy-sha256", "plan", "metadata", "vm", "primary", "backup"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--previous")
    args = parser.parse_args(argv)
    try:
        value = i.import_files(args.policy, args.policy_sha256, args.plan, args.metadata, args.vm, args.primary, args.backup,
                               now=time.time(), previous_path=args.previous)
        print(json.dumps({"status": "metadata_admitted", "sha256": b.digest(value), "capture_authorized": False, "scoring_allowed": False}))
        return 0
    except (ValueError, TypeError, KeyError, OSError):
        print('{"status":"rejected","capture_authorized":false,"scoring_allowed":false}')
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
