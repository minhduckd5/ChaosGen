"""Explicit, bounded Eadro TT local-only experiment. No extraction or live I/O.

Start with an existing interpreter using -I -S and explicit --dependencies.
The approved numeric paths are admitted by a separate scoped audit boundary;
the repository synthetic verification boundary is never relaxed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
HEALTHY = ("TT.2022-04-21T105158D2022-04-21T130705", "TT.2022-04-21T153246D2022-04-21T174753")
RUN_NAME = re.compile(r"TT\.\d{4}-\d{2}-\d{2}T\d{6}D\d{4}-\d{2}-\d{2}T\d{6}")
SERVICE = re.compile(r"ts-[a-z0-9-]+-service")


def _save_json(path, value):
    payload = (json.dumps(value, indent=2, allow_nan=False) + "\n").encode("utf-8")
    if len(payload) > 64 * 2**20:
        raise ValueError("Output byte budget exceeded")
    with Path(path).open("xb") as stream:
        stream.write(payload)
    return hashlib.sha256(payload).hexdigest()


def _read(path, maximum):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > maximum:
        raise ValueError("Unlinked regular bounded input required")
    before = path.stat()
    with path.open("rb") as stream:
        payload = stream.read(maximum + 1)
    after = path.stat()
    if len(payload) > maximum or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError("Input changed or exceeded budget")
    return payload


def read_label(path):
    payload = _read(path, 8192)
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate label key")
            result[key] = value
        return result
    value = json.loads(payload, object_pairs_hook=unique)
    if (not isinstance(value, dict) or set(value) != {"start", "end", "faults"}
            or not all(isinstance(value[k], (float, int)) and math.isfinite(value[k]) for k in ("start", "end"))
            or value["end"] <= value["start"] or not isinstance(value["faults"], list)
            or len(value["faults"]) > 64):
        raise ValueError("Unsupported acquisition label schema")
    previous_end = value["start"]
    for fault in value["faults"]:
        if (set(fault) != {"name", "fault", "start", "duration"}
                or not isinstance(fault["name"], str)
                or fault["fault"] not in {"cpu_load", "network_delay", "network_loss"}
                or any(not isinstance(fault[k], (int, float)) or not math.isfinite(fault[k]) for k in ("start", "duration"))
                or not 0 < fault["duration"] <= 3600 or fault["start"] < previous_end
                or fault["start"] + fault["duration"] > value["end"]):
            raise ValueError("Unsupported, overlapping or out-of-scope fault labels")
        previous_end = fault["start"] + fault["duration"]
    return value, hashlib.sha256(payload).hexdigest()


def directory_metrics(path):
    paths = list(path.iterdir())
    if len(paths) > 64:
        raise ValueError("Metric file count budget exceeded")
    metrics = {}
    for item in sorted(paths):
        if item.name == ".DS_Store":
            continue
        if item.suffix != ".csv" or not SERVICE.fullmatch(item.stem):
            raise ValueError("Unexpected metric input name")
        metrics[item.stem] = _read(item, 2 * 2**20)
    return metrics


def archive_metrics(path, acquisition):
    if path.is_symlink() or path.stat().st_size > 4 * 2**20:
        raise ValueError("Archive compressed budget exceeded")
    metrics, inventory, total = {}, [], 0
    with tarfile.open(path, "r:xz") as archive:
        for member in archive:
            name = PurePosixPath(member.name)
            total += member.size
            if (len(inventory) >= 256 or total > 128 * 2**20 or name.is_absolute()
                    or ".." in name.parts or member.issym() or member.islnk()):
                raise ValueError("Unsafe or excessive archive inventory")
            inventory.append(member)
        for member in inventory:
            name = PurePosixPath(member.name)
            if (not member.isfile() or len(name.parts) != 3 or name.parts[:2] != (acquisition, "metrics")
                    or name.suffix != ".csv"):
                continue  # Metadata only for logs, spans and directories.
            if not SERVICE.fullmatch(name.stem) or member.size > 2 * 2**20 or name.stem in metrics:
                raise ValueError("Unexpected or duplicate metric member")
            with archive.extractfile(member) as stream:
                payload = stream.read(2 * 2**20 + 1)
            if len(payload) != member.size:
                raise ValueError("Truncated or excessive metric member")
            metrics[name.stem] = payload
    if not metrics or len(metrics) > 40:
        raise ValueError("Bounded numeric archive members required")
    return metrics


def prepare(root):
    from chaosgen.evaluation.adaptive_benchmark import Acquisition, Portion, Profile
    from chaosgen.evaluation.corpus_contract import Window
    from chaosgen.evaluation.local_numeric import DOMAIN, NATIVE_VALUE_COLUMNS, assemble_local
    from chaosgen.evaluation.public_metric_adapters import Scope
    if root.name != "TT Dataset" or root.is_symlink():
        raise ValueError("Explicit Eadro TT Dataset root required")
    candidates, excluded = [], []
    for number, name in enumerate(HEALTHY):
        label_path = root / "no fault" / ("TT.fault-" + name[3:] + ".json")
        labels, pin = read_label(label_path)
        if labels["faults"]:
            raise ValueError("Declared healthy archive has nonempty fault labels")
        candidates.append((name, labels, pin, "fit_calibration" if number == 0 else "healthy_evaluation"))
    folders = sorted(path for path in (root / "data").iterdir() if path.is_dir())
    if len(folders) > 16:
        raise ValueError("Fault acquisition discovery budget exceeded")
    for folder in folders:
        if not RUN_NAME.fullmatch(folder.name) or folder.is_symlink():
            excluded.append({"acquisition": folder.name, "reason": "unsupported acquisition name/link"})
            continue
        label_path = root / "data" / ("TT.fault-" + folder.name[3:] + ".json")
        try:
            labels, pin = read_label(label_path)
            if not labels["faults"]:
                raise ValueError("fault candidate has no labeled episodes")
        except (OSError, ValueError, TypeError):
            excluded.append({"acquisition": folder.name, "reason": "missing/unsupported fault label metadata"})
            continue
        candidates.append((folder.name, labels, pin, "fault_evaluation"))
    # All metadata selection precedes numeric feature inspection and scoring.
    intervals = sorted((labels["start"], labels["end"]) for _, labels, _, _ in candidates)
    if any(left[1] > right[0] for left, right in zip(intervals, intervals[1:])):
        raise ValueError("Acquisition clock ranges overlap; independence requires review")
    acquisitions, inputs, expected_services, total_native_rows = [], [], None, 0
    for name, labels, pin, purpose in candidates:
        metrics = (archive_metrics(root / "no fault" / (name + ".tar.xz"), name)
                   if purpose != "fault_evaluation" else directory_metrics(root / "data" / name / "metrics"))
        if expected_services is None:
            expected_services = set(metrics)
        if set(metrics) != expected_services:
            excluded.append({"acquisition": name, "reason": "service inventory differs from declared healthy domain"})
            continue
        aliases = {"dockercomposemanifests_" + service + "_1": service for service in expected_services}
        if any(f["name"] not in aliases for f in labels["faults"]):
            excluded.append({"acquisition": name, "reason": "fault container lacks exact declared service alias"})
            continue
        scope = Scope("eadro", "train_ticket", name, math.ceil(labels["start"] / 60) * 60,
                      math.floor(labels["end"] / 60) * 60)
        result = assemble_local(scope, metrics, observation=Window(labels["start"], labels["end"]))
        total_native_rows += sum(item["stored_rows"] for item in result.report["inputs"])
        if total_native_rows > 3000000:
            raise ValueError("Global native-row budget exceeded")
        evidence = "user-approved local-native Eadro protocol 48a3129; pinned labels " + pin
        portions, healthy_support = [], ()
        if purpose == "fit_calibration":
            begin = scope.start + 420
            if begin + 1800 + 420 + 3600 > scope.end:
                raise ValueError("Healthy fitting/calibration support insufficient")
            portions = [Portion("target_fit", Window(begin, begin + 1800), evidence),
                        Portion("target_calibration", Window(begin + 2220, begin + 5820), evidence)]
            healthy_support = (Window(scope.start, scope.end),)
        elif purpose == "healthy_evaluation":
            portions = [Portion("healthy", Window(scope.start, scope.end), evidence)]
            healthy_support = (Window(scope.start, scope.end),)
        else:
            faults = labels["faults"]
            for i, fault in enumerate(faults):
                censor = min(result.report["observation_end_seconds"],
                             faults[i + 1]["start"] if i + 1 < len(faults) else float("inf"))
                start, end = math.ceil(fault["start"] / 60) * 60, math.floor(censor / 60) * 60
                if end <= start:
                    excluded.append({"acquisition": name, "episode": i + 1, "reason": "no full post-onset bin"})
                    continue
                overlap = bool(i and faults[i - 1]["start"] + faults[i - 1]["duration"] + 420 > fault["start"])
                portions.append(Portion("fault", Window(start, end), evidence, name + f"/fault-{i + 1}",
                                        fault["start"], censor, overlap))
        manifest = {"acquisition": name, "purpose": purpose, "label_sha256": pin, "labels": labels,
                    "metrics": result.report["inputs"], "scope": result.report["scope"],
                    "exact_container_service_aliases": aliases,
                    "portions": [{"purpose": p.purpose, "start": p.window.start, "end": p.window.end,
                                  "onset_seconds": p.onset_seconds, "followup_end_seconds": p.followup_end_seconds}
                                 for p in portions]}
        content_pin = hashlib.sha256(json.dumps(manifest, sort_keys=True, allow_nan=False).encode()).hexdigest()
        acquisitions.append(Acquisition(result, content_pin, "final_target", tuple(portions), evidence,
                                        name, healthy_support))
        inputs.append(manifest)
    if not acquisitions or not any(p.purpose == "fault" for a in acquisitions for p in a.portions):
        raise ValueError("No verifiable fault acquisitions")
    profile = Profile("eadro-native-pooled/1", NATIVE_VALUE_COLUMNS, lane="local_only_unknown", local_scope=DOMAIN)
    return tuple(acquisitions), profile, {"schema": "eadro-local-prepared-inputs/1",
        "protocol_commit": "48a3129", "local_scope": DOMAIN, "inputs": inputs, "excluded": excluded,
        "native_rows_read": total_native_rows, "raw_log_trace_members_opened": 0,
        "physical_units_verified": False, "input_selection_uses_scores": False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--dependencies", type=Path, action="append", required=True)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--followup", action="store_true", help="Run the predeclared service/coincidence diagnostic")
    parser.add_argument("--per-service", action="store_true", help="Add the predeclared per-service baseline")
    args = parser.parse_args(argv)
    if not args.execute:
        parser.error("Explicit --execute required for approved local fitting/calibration/scoring")
    if args.per_service and not args.followup:
        parser.error("--per-service requires --followup for unchanged reference measurements")
    data_root = args.data_root.resolve()
    dependencies = [p.resolve() for p in args.dependencies]
    if any(not p.is_dir() for p in dependencies):
        parser.error("Existing dependency directories required")
    protocol_payload = (_read(ROOT / "docs/eadro-local-followup-protocol-20261022.md", 8192)
                        if args.followup else None)
    service_protocol_payload = (_read(ROOT / "docs/eadro-per-service-protocol-20261022.md", 8192)
                                if args.per_service else None)
    run = Path(tempfile.mkdtemp(prefix="eadro-local-", dir=ROOT / "scratch"))
    essential = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "COMSPEC", "PATHEXT") if k in os.environ}
    os.environ.clear()
    os.environ.update(essential)
    os.environ.update({"HOME": str(run / "home"), "USERPROFILE": str(run / "home"),
        "APPDATA": str(run / "config"), "LOCALAPPDATA": str(run / "config"),
        "XDG_CONFIG_HOME": str(run / "config"), "XDG_CACHE_HOME": str(run / "cache"),
        "TEMP": str(run), "TMP": str(run), "MPLCONFIGDIR": str(run / "matplotlib"),
        "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "PYTHONDONTWRITEBYTECODE": "1"})
    sys.path[:0] = [str(ROOT), *map(str, dependencies)]
    sys.dont_write_bytecode = True
    from tests.synthetic_boundary import SyntheticBoundary
    class LocalMetricBoundary(SyntheticBoundary):
        def hook(self, event, event_args):
            if event == "open" and not isinstance(event_args[0], int):
                path = Path(event_args[0]).resolve()
                read_only = not (event_args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND))
                if read_only and path.is_relative_to(data_root):
                    parts = path.relative_to(data_root).parts
                    label = (len(parts) == 2 and parts[0] in {"data", "no fault"}
                             and parts[1].startswith("TT.fault-") and path.suffix == ".json")
                    metric = (len(parts) == 4 and parts[0] == "data" and RUN_NAME.fullmatch(parts[1])
                              and parts[2] == "metrics" and path.suffix == ".csv" and SERVICE.fullmatch(path.stem))
                    archive = (len(parts) == 2 and parts[0] == "no fault" and parts[1] in {n + ".tar.xz" for n in HEALTHY})
                    if label or metric or archive:
                        return
            if event in {"os.listdir", "os.scandir"}:
                path = Path(event_args[0]).resolve()
                if path == data_root / "data" or (path.is_relative_to(data_root / "data")
                        and path.name == "metrics" and RUN_NAME.fullmatch(path.parent.name)):
                    return
            return super().hook(event, event_args)
    boundary = LocalMetricBoundary(ROOT, run, dependencies)
    sys.addaudithook(boundary.hook)
    print("Local Eadro run: " + str(run), flush=True)
    protocol_pin = None
    service_protocol_pin = None
    if args.followup:
        from chaosgen.evaluation.eadro_followup import PROTOCOL_SHA256
        protocol_pin = hashlib.sha256(protocol_payload).hexdigest()
        if protocol_pin != PROTOCOL_SHA256:
            raise ValueError("Follow-up protocol byte pin mismatch; stop before numeric preparation")
    if args.per_service:
        from chaosgen.evaluation.per_service_baseline import PROTOCOL_SHA256 as SERVICE_PROTOCOL_SHA256
        service_protocol_pin = hashlib.sha256(service_protocol_payload).hexdigest()
        if service_protocol_pin != SERVICE_PROTOCOL_SHA256:
            raise ValueError("Per-service protocol byte pin mismatch; stop before numeric preparation")
    from chaosgen.evaluation.adaptive_benchmark import Recipe, run_comparison
    acquisitions, profile, manifest = prepare(data_root)
    def save(name, value):
        return _save_json(run / name, value)
    manifest_pin = save("prepared-inputs.json", manifest)
    result = run_comparison(acquisitions, profile, Recipe(mode="retrospective"))
    result["prepared_inputs_sha256"] = manifest_pin
    result["excluded_inputs"] = manifest["excluded"]
    result_pin = save("results.json", result)
    followup_pin = None
    service_pin = None
    if args.followup:
        from chaosgen.evaluation.eadro_followup import run_followup
        followup = run_followup(acquisitions, profile, Recipe(mode="retrospective"), manifest, result)
        followup_pin = save("followup.json", followup)
        if args.per_service:
            from chaosgen.evaluation.per_service_baseline import run_per_service
            service_pin = save("per-service.json", run_per_service(
                acquisitions, profile, Recipe(mode="retrospective"), manifest, result, followup))
    save("receipt.json", {"schema": "eadro-local-execution/1", "result_sha256": result_pin,
        "prepared_inputs_sha256": manifest_pin, "acquisitions": len(acquisitions),
        "fault_episodes": sum(p.purpose == "fault" for a in acquisitions for p in a.portions),
        "protocol_commit": "48a3129", "lane": profile.lane, "local_scope": profile.local_scope,
        "followup_protocol_sha256": protocol_pin, "followup_sha256": followup_pin,
        "per_service_protocol_sha256": service_protocol_pin, "per_service_sha256": service_pin,
        "network_allowed": False, "os_sandbox": False, "raw_log_trace_members_opened": 0,
        "denied_operations": boundary.denials,
        "code_sha256": {str(p.relative_to(ROOT)).replace("\\", "/"): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in [ROOT / "chaosgen/evaluation/adaptive_benchmark.py", ROOT / "chaosgen/evaluation/local_numeric.py",
                      Path(__file__).resolve(), *([ROOT / "chaosgen/evaluation/eadro_followup.py"] if args.followup else []),
                      *([ROOT / "chaosgen/evaluation/per_service_baseline.py"] if args.per_service else [])]}})
    print(json.dumps({"run": str(run), "acquisitions": len(acquisitions),
                      "result_sha256": result_pin, "public_local_scoring": True}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
