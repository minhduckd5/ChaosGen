"""One bounded GAIA cycle: canonical observations and explicit certification blockers."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import re
import zipfile
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scripts.audit_gaia_micross import read_member
from scripts.extract_clean_live import save, sealed, sha


# --- START MODIFICATION ---
# Canonicalize only agreeing duplicates; preserve ambiguous clocks/taxonomy as uncertified.
def canonical_metric(raw: bytes) -> tuple[list[dict], dict]:
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    if reader.fieldnames != ["timestamp", "value"]:
        raise ValueError("GAIA metric schema mismatch")
    observations, conflicts, order_errors, duplicates, agreeing = {}, set(), 0, 0, 0
    previous = None
    for row in reader:
        stamp, value = float(row["timestamp"]), float(row["value"])
        if not math.isfinite(stamp) or not 1e12 <= stamp < 1e13 or not math.isfinite(value):
            raise ValueError("Invalid epoch-ms or value")
        if previous is not None and stamp < previous:
            order_errors += 1
        previous = stamp
        if stamp in observations:
            duplicates += 1
            if observations[stamp] != value:
                conflicts.add(stamp)
            else:
                agreeing += 1
        observations[stamp] = value
    rows = [{"timestamp": t/1000, "value": observations[t]} for t in sorted(observations) if t not in conflicts]
    return rows, {"agreeing_duplicate_rows": agreeing, "duplicate_rows": duplicates,
                  "conflicting_timestamps_quarantined": sorted(t/1000 for t in conflicts),
                  "out_of_order_transitions": order_errors, "accepted_numeric_rows": len(rows)}


def parse_runs(raw: bytes) -> dict:
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    if not {"datetime", "service", "message"}.issubset(reader.fieldnames or []):
        raise ValueError("Run schema mismatch")
    pattern = re.compile(r"\[(memory_anomalies|cpu_anomalies)\].*?start at ([\d-]+ [\d:.]+).*?lasts (\d+(?:\.\d+)?) seconds", re.DOTALL)
    events, bindings, unparsed, tags = [], Counter(), 0, Counter()
    for index, row in enumerate(reader):
        # Keep identifiers and fault fields only; never persist business tokens/messages.
        pieces = [part.strip() for part in row["message"].split("|")]
        if (len(pieces) >= 6 and pieces[4] == row["service"]
                and re.fullmatch(r"\d+\.\d+\.\d+\.\d+", pieces[2])):
            bindings[(row["service"], pieces[2])] += 1
        labels = re.findall(r"\[([^\]]+_anomalies)\]", row["message"])
        tags.update(labels)
        match = pattern.search(row["message"])
        if not match:
            unparsed += bool(labels)
            continue
        tag, start, duration = match.groups()
        parsed = datetime.fromisoformat(start)
        seconds = float(duration)
        if parsed.tzinfo is not None or not math.isfinite(seconds) or seconds <= 0:
            raise ValueError("Unexpected run clock/duration schema")
        events.append({"row_number": index+2, "service": row["service"], "fault_label": tag,
                       "start_civil_time": start, "duration_seconds": seconds,
                       "timezone": None, "epoch_start": None, "certified_episode": False,
                       "candidate_family": "resource_saturation",
                       "duration_verified": False, "source_row_sha256": hashlib.sha256(row["message"].encode()).hexdigest()})
    return {"events": events, "tag_counts": dict(tags), "unparsed_anomaly_rows": unparsed,
            "service_ip_evidence": [{"service": s, "node_ip": ip, "rows": n} for (s, ip), n in sorted(bindings.items())]}


def audit(source: Path, prior_path: Path, output: Path) -> dict:
    approval = json.loads((output / "approval.json").read_bytes())
    amendment = output / "gaia-cycle3-amendment-20261008.md"
    if sha(amendment) != approval["amendment_sha256"]:
        raise ValueError("Approved GAIA amendment hash mismatch")
    # MODIFIED: A closed final cycle can only return its verified checkpoint, never re-audit.
    closed = list(output.glob("gaia-cycle3-*.json"))
    if closed:
        if len(closed) != 1:
            raise ValueError("Ambiguous closed GAIA cycle")
        cached = sealed(closed[0])
        if cached["prior_checkpoint_sha256"] != sha(prior_path) or cached["approval_sha256"] != sha(output / "approval.json"):
            raise ValueError("Closed GAIA cycle authorization/input mismatch")
        for ref in (*cached["metric_evidence"], *cached["run_event_files"]):
            if sha(Path(ref["path"])) != ref["sha256"]:
                raise ValueError("Closed GAIA evidence mismatch")
        return {"path": str(closed[0].resolve()), "sha256": sha(closed[0]), "status": cached["status"],
                **{k: cached[k] for k in ("canonical_numeric_rows", "actual_identity_matched_members",
                                         "parsed_fault_records", "unparsed_anomaly_rows")}}
    started = datetime.fromisoformat(approval["recorded_at_utc"])
    deadline = min(datetime.fromisoformat(approval["deadline_utc"]), started+timedelta(days=1))
    if datetime.now(timezone.utc) >= deadline:
        raise ValueError("GAIA cycle deadline expired; do not start another audit")
    prior = sealed(prior_path)
    for ref in prior["sources"]:
        if sha(Path(ref["path"])) != ref["sha256"]:
            raise ValueError("Locked GAIA archive hash mismatch")
    revision = save(output, "parser-revision", {
        "recorded_at_utc": datetime.now(timezone.utc).isoformat(), "script_sha256": sha(Path(__file__)),
        "cycle": 3, "changes": ["sort epoch-ms observations and quarantine conflicting duplicate timestamps",
                                  "recognize fractional CPU duration without treating it as verified ground truth",
                                  "extract actual run service/node-IP identity fields; no prefix-based join",
                                  "preserve naive civil time and refuse guessed timezone"],
        "starts_new_cycle": False, "amendment_sha256": sha(amendment)})
    runs, event_refs = [], []
    run_archive = source / "run/run.zip"
    with zipfile.ZipFile(run_archive) as archive:
        for item in archive.infolist():
            if item.filename.endswith(".csv"):
                raw = read_member(run_archive, item)
                parsed = parse_runs(raw)
                runs.append(parsed)
                event_path = save(output, "run-events", {"member": item.filename,
                                 "member_sha256": hashlib.sha256(raw).hexdigest(), **parsed})
                event_refs.append({"path": str(event_path.resolve()), "sha256": sha(event_path)})
    bindings = {(r["service"], r["node_ip"]) for run in runs for r in run["service_ip_evidence"]}
    metric_archive = source / "metric/metric_split.zip"
    rows, conflicts, joins = 0, 0, 0
    evidence = []
    with zipfile.ZipFile(metric_archive) as archive:
        for prior_member in prior["metric_evidence"]:
            item = archive.getinfo(prior_member["member"])
            raw = read_member(metric_archive, item)
            if hashlib.sha256(raw).hexdigest() != prior_member["member_sha256"]:
                raise ValueError("Locked stratified member changed")
            canonical, review = canonical_metric(raw)
            entity, ip = Path(item.filename).name.split("_", 2)[:2]
            matched = (entity, ip) in bindings
            joins += matched
            rows += len(canonical)
            conflicts += len(review["conflicting_timestamps_quarantined"])
            path = save(output, "canonical-metric", {"member": item.filename,
                        "member_sha256": prior_member["member_sha256"], "rows": canonical})
            evidence.append({"member": item.filename, "entity": entity, "node_ip": ip,
                             "actual_run_identity_match": matched, "unit_mapping_verified": False,
                             "path": str(path.resolve()), "sha256": sha(path), **review})
    for ref in prior["sources"]:
        if sha(Path(ref["path"])) != ref["sha256"]:
            raise ValueError("GAIA archives changed during audit")
    events = [e for run in runs for e in run["events"]]
    result = {
        "schema": "gaia-cycle3-checkpoint/1", "cycle": 3, "started_at_utc": started.isoformat(),
        "finished_at_utc": datetime.now(timezone.utc).isoformat(), "deadline_utc": deadline.isoformat(),
        "amendment_sha256": sha(amendment), "approval_sha256": sha(output / "approval.json"),
        "prior_checkpoint_sha256": sha(prior_path), "parser_revision_sha256": sha(revision),
        "metric_evidence": evidence, "run_event_files": event_refs, "canonical_numeric_rows": rows,
        "conflicting_timestamps": conflicts, "actual_identity_matched_members": joins,
        "parsed_fault_records": len(events), "fault_tag_counts": dict(sum((Counter(r["tag_counts"]) for r in runs), Counter())),
        "unparsed_anomaly_rows": sum(r["unparsed_anomaly_rows"] for r in runs),
        "certified_healthy_windows": 0, "certified_timestamped_episodes": 0,
        "go_no_go": {"canonical_sort_dedup": True, "independent_timezone": False,
                     "all_selected_service_ip_joins": joins == len(evidence),
                     "verified_fault_start_duration_taxonomy": False, "healthy_windows": False,
                     "two_application_families_and_episode_support_manual_review": False},
        "timezone_evidence": "Local source README has no timezone declaration; bounded official issue14/15 inspection supplies no independently verified timezone. No offset inferred from anomaly shape.",
        "reason_codes": ["independent_timezone_unproven", "unit_mapping_unverified",
                         "fault_duration_semantics_unverified", "healthy_windows_unverified",
                         "only_resource_fault_family_candidate", "manual_review_pending"],
        "status": "partial", "fit_eligible": False, "evaluation_eligible": False,
        "holdout_eligible": False, "fit_pool_included": False, "cycle_closed": True,
        "full_source_audit": False, "training_started": False, "script_sha256": sha(Path(__file__)),
    }
    path = save(output, "gaia-cycle3", result)
    return {"path": str(path.resolve()), "sha256": sha(path), "status": "partial",
            "canonical_numeric_rows": rows, "actual_identity_matched_members": joins,
            "parsed_fault_records": len(events), "unparsed_anomaly_rows": result["unparsed_anomaly_rows"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path("data/public-datasets/GAIA-DataSet-main/MicroSS"))
    parser.add_argument("--prior", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("scratch/gaia-cycle3-20261008"))
    args = parser.parse_args()
    print(json.dumps(audit(args.source, args.prior, args.output)))
# --- END MODIFICATION ---
