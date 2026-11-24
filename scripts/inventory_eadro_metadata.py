"""List Eadro filenames/sizes only; never open telemetry, archives or label files."""

from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import re


def inventory(root: Path, *, limit: int = 1024) -> dict:
    if type(limit) is not int or limit <= 0:
        raise ValueError("Positive metadata entry budget required")
    records = []
    systems = []

    def record(path):
        if len(records) >= limit:
            raise ValueError("Metadata inventory entry budget exceeded")
        if path.is_symlink():
            raise ValueError("Linked Eadro metadata input refused")
        stat = path.stat()
        row = {"path": path.relative_to(root).as_posix(), "bytes": stat.st_size}
        match = re.search(r"(\d{4}-\d{2}-\d{2}T\d{6})D(\d{4}-\d{2}-\d{2}T\d{6})", path.name)
        if match:
            start, end = [datetime.strptime(value, "%Y-%m-%dT%H%M%S") for value in match.groups()]
            row["filename_wall_clock_duration_seconds"] = (end - start).total_seconds()
            row["clock_or_payload_coverage_verified"] = False
        records.append(row)

    for system, application in (("TT Dataset", "train_ticket"), ("SN Dataset", "social_network")):
        base = root / system
        healthy = base / "no fault"
        archives = []
        if healthy.is_dir() and not healthy.is_symlink():
            for path in sorted(healthy.iterdir()):
                if path.is_file() and path.name != ".DS_Store":
                    record(path)
                    if path.name.endswith((".txz", ".tar.xz", ".tgz", ".tar.gz")):
                        archives.append(path.relative_to(root).as_posix())
        acquisition_count = 0
        data = base / "data"
        if data.is_dir() and not data.is_symlink():
            for acquisition in sorted(data.iterdir()):
                if not acquisition.is_dir() or acquisition.is_symlink():
                    continue
                acquisition_count += 1
                metrics = acquisition / "metrics"
                if metrics.is_dir() and not metrics.is_symlink():
                    for path in sorted(metrics.iterdir()):
                        if path.is_file() and path.suffix.lower() == ".csv":
                            record(path)
        systems.append({"application": application, "healthy_archives_present": archives,
                        "fault_acquisition_directories": acquisition_count,
                        "documented_healthy_hours": 7.0 if application == "train_ticket" else 1.2,
                        "documented_duration_confirmed_from_payload": False,
                        "chronological_fit_calibration_eligibility": "UNAVAILABLE_UNVERIFIED_SUPPORT"})
    return {"schema": "eadro-metadata-inventory/1", "root": str(root), "systems": systems,
            "files": records, "files_listed": len(records), "payloads_opened": 0,
            "archive_members_opened": 0, "timestamps_or_healthy_labels_inferred": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = inventory(args.root)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"files_listed": report["files_listed"], "payloads_opened": 0,
                      "systems": report["systems"]}))


if __name__ == "__main__":
    main()
