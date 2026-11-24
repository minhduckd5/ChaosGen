"""Offline explicit benchmark CLI; no discovery, archive extraction or live calls.

Invoke as python -m scripts.run_adaptive_benchmark with a reviewed hash-pinned
declaration. Only existing numeric adapter formats are accepted.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from chaosgen.evaluation.adaptive_benchmark import (
    Acquisition, Portion, Profile, Recipe, run_comparison,
)
from chaosgen.evaluation.corpus_contract import Window
from chaosgen.evaluation.public_metric_adapters import (
    Budget, Entity, MetricRule, Scope, adapt_eadro_csv, adapt_open5gs_csv, adapt_rcaeval,
)


def load_declaration(path: Path, sha256: str) -> dict:
    if path.suffix != ".json" or path.is_symlink():
        raise ValueError("Pinned JSON declaration required")
    with path.open("rb") as stream:
        payload = stream.read(1024 * 1024 + 1)
    if len(payload) > 1024 * 1024 or hashlib.sha256(payload).hexdigest() != sha256:
        raise ValueError("Declaration size or hash mismatch")

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate declaration key")
            result[key] = value
        return result

    value = json.loads(payload, object_pairs_hook=unique,
                       parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Nonfinite JSON")))
    if not isinstance(value, dict) or value.get("schema") != "adaptive-benchmark-input/2":
        raise ValueError("Unsupported declaration")
    return value


def execute(declaration: dict, root: Path) -> dict:
    """Caller explicitly authorizes offline fitting on these reviewed inputs."""
    if (declaration.get("schema") != "adaptive-benchmark-input/2"
            or declaration.get("data_classification") not in {"synthetic", "reviewed_testbed_numeric"}
            or not declaration.get("review_evidence")):
        raise ValueError("Reviewed synthetic or sanitized testbed numeric provenance required")
    specs = declaration["acquisitions"]
    if not isinstance(specs, list) or not 1 <= len(specs) <= 256:
        raise ValueError("Bounded explicit acquisitions required")
    profile_spec = declaration["profile"]
    profile = Profile(profile_spec["name"], tuple(profile_spec["columns"]),
                      tuple(profile_spec["physical_floors"]))
    recipe = Recipe(**declaration.get("recipe", {}))
    acquisitions, total_rows = [], 0
    root = root.resolve()
    for spec in specs:
        relative = Path(spec["path"])
        path = (root / relative).resolve()
        if relative.is_absolute() or not path.is_relative_to(root) or any(
                parent.is_symlink() for parent in [root / relative, *(root / relative).parents]
                if parent.is_relative_to(root)):
            raise ValueError("Explicit numeric input must remain inside declaration directory")
        scope = Scope(**spec["scope"])
        kwargs = {"sha256": spec["sha256"], "scope": scope,
                  "time_unit": spec["time_unit"], "budget": Budget()}
        if spec["adapter"] == "rcaeval":
            mappings = {name: (Entity(**item["entity"]), MetricRule(**item["rule"]))
                        for name, item in spec["mappings"].items()}
            result = adapt_rcaeval(path, mappings=mappings, **kwargs)
        elif spec["adapter"] == "eadro":
            result = adapt_eadro_csv(path, entity=Entity(**spec["entity"]),
                timestamp_column=spec["timestamp_column"],
                mappings={name: MetricRule(**rule) for name, rule in spec["mappings"].items()}, **kwargs)
        elif spec["adapter"] == "open5gs":
            # The existing Open5GS adapter fixes numeric seconds and also accepts
            # offset-bearing ISO strings; do not silently accept another unit.
            if spec["time_unit"] != "seconds":
                raise ValueError("Open5GS reader requires explicit seconds")
            kwargs.pop("time_unit")
            result = adapt_open5gs_csv(path, rule=MetricRule(**spec["rule"]),
                identity_fields=tuple(spec["identity_fields"]), namespace=spec["namespace"],
                kind=spec["kind"], entity_bindings={key: Entity(**value) for key, value in
                                                  spec.get("entity_bindings", {}).items()} or None,
                **kwargs)
        else:
            raise ValueError("Unsupported numeric adapter")
        total_rows += len(result.features)
        if total_rows > 250000 or total_rows * len(profile.columns) > 4000000:
            raise ValueError("Global benchmark budget exceeded")
        acquisitions.append(Acquisition(result, spec["sha256"], spec["role"],
            tuple(Portion(p["purpose"], Window(**p["window"]), p["evidence"], p.get("episode"),
                          p.get("onset_seconds"), p.get("followup_end_seconds"),
                          p.get("prior_fault_dependency_overlap", False))
                  for p in spec["portions"]), spec["review_evidence"], spec["independence_group"],
            tuple(Window(**w) for w in spec["healthy_support"])))
    output = run_comparison(tuple(acquisitions), profile, recipe)
    output["input_declaration_sha256"] = hashlib.sha256(json.dumps(
        declaration, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    output["data_classification"] = declaration["data_classification"]
    return output


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", required=True, type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--execute", action="store_true", help="Explicit offline fit/calibration/scoring operation")
    args = parser.parse_args(argv)
    if not args.execute:
        parser.error("Execution requires --execute; this CLI fits benchmark-only models")
    if args.output.exists():
        raise ValueError("Output already exists; refusing overwrite")
    declaration = load_declaration(args.spec, args.sha256)
    result = execute(declaration, args.spec.parent)
    result["input_file_sha256"] = args.sha256
    payload = json.dumps(result, indent=2, allow_nan=False)
    if len(payload.encode("utf-8")) > 64 * 1024 * 1024:
        raise ValueError("Benchmark output exceeds byte budget")
    with args.output.open("x", encoding="utf-8") as stream:
        stream.write(payload + "\n")
    print(json.dumps({"output": str(args.output), "declaration_sha256": result["declaration_sha256"],
                      "comparisons": len(result["results"])}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
