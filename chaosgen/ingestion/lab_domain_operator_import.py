"""Separate file-only metadata admission; never certification/capture/scoring.

Operator-published hashes are an assertion, not authenticated source evidence.
Actual acquisition, clocks, source quality and final A1 contract remain gates.
"""
from __future__ import annotations

import copy
from contextlib import ExitStack
import math
from pathlib import Path
import re

from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ingestion import lab_domain_observer as o
from chaosgen.ingestion import lab_domain_read_policy as p
from chaosgen.ingestion import lab_domain_reader_runtime as r
from chaosgen.ingestion import lab_domain_source as s
from chaosgen.ingestion import lab_domain_vm_reader as v
from chaosgen.ingestion import lab_domain_vm_bridge as vb
from chaosgen.storage.atomic_io import ExclusiveFileLock

POLICY = "lab-domain-operator-import-policy/1"
SCHEMA = "lab-domain-operator-metadata-admission/1"
POLICY_FIELDS = {"schema", "run_id", "phase", "challenge", "namespace", "plan_sha256", "vm_spec", "code_sha256", "source_proof", "review",
                 "support_start", "support_end", "operator_approval", "metadata_sha256", "vm_sha256", "published_at", "previous_sha256"}
RESULT_FIELDS = {"schema", "provenance", "plan_sha256", "code_sha256", "run_id", "phase", "challenge", "operator_approval", "receipts", "elapsed_seconds",
                 "source_independently_authenticated", "capture_authorized", "scoring_allowed"}
VM_FIELDS = {"schema", "provenance", "spec_sha256", "code_sha256", "run_id", "phase", "challenge", "support_start", "support_end", "operator_approval",
             "started_at", "ended_at", "raw_bytes", "deadline", "projection", "effective_loaded_config_verified", "source_independently_authenticated", "capture_authorized", "scoring_allowed"}
RECEIPT = {"name", "kind", "request_sha256", "started_at", "ended_at", "projection_sha256", "raw_bytes", "deadline", "value"}


def policy_shape(policy):
    version_two = isinstance(policy, dict) and policy.get("schema") == vb.POLICY
    o.closed(policy, POLICY_FIELDS | ({"vm_reader"} if version_two else set()))
    return version_two


def finite(value, limit):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= limit:
        raise ValueError("Finite bounded evidence duration required")
    return value


def deadline(value):
    o.closed(value, {"elapsed_seconds", "deadline_seconds", "pid", "reaped", "owned_tree_cleanup", "stdout_bytes", "stderr_bytes", "mechanism"})
    budget = finite(value["deadline_seconds"], o.REQUEST_SECONDS)
    if budget <= 0 or finite(value["elapsed_seconds"], o.REQUEST_SECONDS + 1) > budget + 1 or value["reaped"] is not True or value["owned_tree_cleanup"] is not True or value["mechanism"] not in {"windows_job", "owned_process_group"}:
        raise ValueError("Measured owned reader cleanup required")
    for key, maximum in (("pid", 2**32), ("stdout_bytes", o.MAX_BYTES), ("stderr_bytes", 65536)):
        if type(value[key]) is not int or not 0 <= value[key] <= maximum:
            raise ValueError("Reader count/output evidence rejected")
    if value["pid"] == 0:
        raise ValueError("Owned worker PID required")


def projected(entry, value, namespace):
    """Reconstruct only the public projection shape and require exact equality."""
    kind = entry["kind"]
    if kind in {"flags", "buildinfo", "prometheus_series", "loki_series"}:
        raw = {"status": "success", "data": value}
    elif kind == "vm_container":
        raw = value
    else:
        raw = {"kind": {"namespace": "Namespace", "deployment": "Deployment", "replicaset": "ReplicaSet", "pod": "Pod"}[kind],
               "metadata": {key: value[key] for key in ("name", "uid", "resourceVersion")}}
        if kind != "namespace": raw["metadata"]["namespace"] = value["namespace"]
        if value["name"] != entry["resource"]: raise ValueError("Named resource projection mismatch")
        if kind == "deployment":
            raw["metadata"]["generation"] = value["generation"]
            raw["spec"] = {"replicas": value["replicas"], "template": {"spec": {"containers": value["containers"]}}}
        elif kind in {"replicaset", "pod"}:
            raw["metadata"]["ownerReferences"] = [{**value["owner"], "controller": True}]
            if kind == "pod":
                raw["spec"] = {"nodeName": value["node"]}
                raw["status"] = {"containerStatuses": [{"name": x["name"], "containerID": x["container_id"], "imageID": x["image_id"],
                                                         "ready": x["ready"], "restartCount": x["restarts"]} for x in value["containers"]]}
    normalized = o.project(kind, raw, namespace=namespace, allowed_labels=entry["allowed_labels"])
    if normalized != value:
        raise ValueError("Extra or noncanonical projected field")
    if kind in {"prometheus_series", "loki_series"}:
        selector = entry["selector"]
        required = dict(re.findall(r'([a-zA-Z_][a-zA-Z0-9_]*)="([A-Za-z0-9_.:/-]+)"', selector))
        if kind == "prometheus_series": required["__name__"] = selector.split("{", 1)[0]
        if any(any(item.get(key) != expected for key, expected in required.items()) for item in value):
            raise ValueError("Projected series outside registered selector")
    return value


def admit(policy, plan, result, vm, *, now, previous=None):
    version_two = policy_shape(policy); p.planned_requests(plan); v.validate_spec(policy["vm_spec"])
    o.closed(result, RESULT_FIELDS)
    o.closed(vm, (VM_FIELDS - {"code_sha256"}) | vb.EXTRA_VM_FIELDS if version_two else VM_FIELDS)
    if policy["schema"] != (vb.POLICY if version_two else POLICY) or result["schema"] != r.SCHEMA or vm["schema"] != (vb.VM_SCHEMA if version_two else r.VM_SCHEMA) or result["provenance"] != p.PROVENANCE or vm["provenance"] != p.PROVENANCE:
        raise ValueError("Separate operator provenance/schema required")
    for key in ("run_id", "phase", "challenge", "operator_approval"):
        if result[key] != policy[key] or vm[key] != policy[key]: raise ValueError("Operator run/phase/challenge/approval mismatch")
    for key in ("run_id", "phase", "challenge", "namespace", "support_start", "support_end"):
        if plan[key] != policy[key]: raise ValueError("Registered plan binding mismatch")
    for key in ("support_start", "support_end"):
        if vm[key] != policy[key]: raise ValueError("VM support window mismatch")
    s.bounded_name(policy["operator_approval"])
    if result["plan_sha256"] != b.digest(plan) or policy["plan_sha256"] != b.digest(plan) or vm["spec_sha256"] != b.digest(policy["vm_spec"]):
        raise ValueError("Read plan/spec hash mismatch")
    local_maps = (policy["code_sha256"], result["code_sha256"]) if version_two else (policy["code_sha256"], result["code_sha256"], vm["code_sha256"])
    if any(value != r.code_hashes() for value in local_maps):
        raise ValueError("Reader source closure mismatch")
    if policy["metadata_sha256"] != b.digest(result) or policy["vm_sha256"] != b.digest(vm):
        raise ValueError("Owner-published document content mismatch")
    published, now = s.timestamp(policy["published_at"]), s.timestamp(now)
    if not policy["support_start"] <= published <= now <= policy["support_end"] or now - published > 120:
        raise ValueError("Fresh owner publication before admission required")
    if any(value[key] is not False for value in (result, vm) for key in ("source_independently_authenticated", "capture_authorized", "scoring_allowed")) or vm["effective_loaded_config_verified"] is not False:
        raise ValueError("Unproved source/config/authority claim")
    receipts = result["receipts"]
    if not isinstance(receipts, list) or len(receipts) != len(plan["reads"]) or len(receipts) * 2 + 10 > o.MAX_READS:
        raise ValueError("Exact pass inventory and two-pass read budget required")
    total = 0; earliest = policy["support_end"]; latest = policy["support_start"]; values = []; receipt_ids = []; end = policy["support_start"]
    for entry, receipt in zip(plan["reads"], receipts):
        o.closed(receipt, RECEIPT); deadline(receipt["deadline"])
        if receipt["name"] != entry["name"] or receipt["kind"] != entry["kind"] or receipt["request_sha256"] != b.digest(p.request_for(entry, plan)) or receipt["projection_sha256"] != b.digest(receipt["value"]):
            raise ValueError("Receipt request/value binding mismatch")
        left, right = s.timestamp(receipt["started_at"]), s.timestamp(receipt["ended_at"])
        if not end <= left <= right <= published: raise ValueError("Nonsequential/stale read receipt")
        end = right; earliest = min(earliest, left); latest = max(latest, right)
        if type(receipt["raw_bytes"]) is not int or not 0 < receipt["raw_bytes"] <= o.MAX_BYTES: raise ValueError("Raw response budget rejected")
        total += receipt["raw_bytes"]; values.append(projected(entry, receipt["value"], plan["namespace"])); receipt_ids.append(b.digest(receipt))
    deadline(vm["deadline"])
    if version_two: vb.validate(policy["vm_reader"], vm)
    left, right = s.timestamp(vm["started_at"]), s.timestamp(vm["ended_at"])
    if not policy["support_start"] <= left <= right <= published: raise ValueError("VM read outside published support")
    earliest = min(earliest, left); latest = max(latest, right)
    if latest - earliest > o.PASS_SECONDS or finite(result["elapsed_seconds"], o.PASS_SECONDS) < sum(x["deadline"]["elapsed_seconds"] for x in receipts) - 0.05:
        raise ValueError("Measured pass/support duration rejected")
    if type(vm["raw_bytes"]) is not int or not 0 < vm["raw_bytes"] <= 5 * o.MAX_BYTES: raise ValueError("VM raw budget rejected")
    total += vm["raw_bytes"]
    if total > o.TOTAL_BYTES or len(b.canonical(result)) + len(b.canonical(vm)) > o.TOTAL_BYTES: raise ValueError("Total phase metadata byte limit")
    vm_entry = {"name": "vm_container", "kind": "vm_container", "resource": policy["vm_spec"]["name"], "selector": "", "allowed_labels": []}
    projected(vm_entry, vm["projection"], plan["namespace"])
    if vm["projection"]["host"] != policy["vm_spec"]["host"] or vm["projection"]["name"] != policy["vm_spec"]["name"]: raise ValueError("VM container/host binding mismatch")
    review = o.closed(policy["review"], {"schema", "provenance", "configuration_evidence", "native_http_unsampled", "source_fingerprint", "cluster_fingerprint", "http_source", "pipeline_labels", "explanation"})
    if review["schema"] != "lab-domain-operator-semantic-review/1" or review["provenance"] != "operator_supplied_review" or review["native_http_unsampled"] is not True:
        raise ValueError("Separate operator semantic review required")
    o.text(review["explanation"], 4096)
    for reference in review["configuration_evidence"]:
        o.closed(reference, {"name", "sha256"}); s.bounded_name(reference["name"]); s.sha256(reference["sha256"])
    s.validate_core(policy["source_proof"])
    if policy["source_proof"]["namespace"] != plan["namespace"]: raise ValueError("Source namespace mismatch")
    proof = o.reconstruct({"source_proof": policy["source_proof"]}, review, plan["reads"] + [vm_entry], values + [vm["projection"]])
    identities = {entry["name"]: {key: value[key] for key in ("uid", "owner", "containers", "generation", "replicas", "node") if key in value}
                  for entry, value in zip(plan["reads"], values) if entry["kind"] in {"namespace", "deployment", "replicaset", "pod"}}
    identity = b.digest({"identities": identities, "vm": vm["projection"], "proof": proof})
    receipt_ids.append(b.digest(vm))
    if len(set(receipt_ids)) != len(receipt_ids): raise ValueError("Duplicated read receipt")
    if policy["phase"] == "before":
        if previous is not None or policy["previous_sha256"] != "": raise ValueError("BEFORE cannot have ancestor")
    else:
        if not isinstance(previous, dict) or previous.get("schema") != SCHEMA or previous.get("phase") != "before" or previous.get("run_id") != policy["run_id"] or previous.get("challenge") != policy["challenge"] or previous.get("identity_sha256") != identity or policy["previous_sha256"] != b.digest(previous) or earliest <= previous.get("latest_read", float("inf")) or set(receipt_ids) & set(previous.get("receipt_sha256", [])):
            raise ValueError("AFTER ancestry/identity/config/copied receipt rejected")
        if previous.get("scope") != "metadata_only" or previous.get("provenance") != p.PROVENANCE or previous.get("reader_code_sha256") != r.code_hashes() or any(previous.get(key) is not False for key in ("capture_authorized", "scoring_allowed", "fit_certified", "source_independently_authenticated", "effective_loaded_config_verified")):
            raise ValueError("Invalid metadata-only ancestor authority/code")
        if previous.get("vm_reader") != policy.get("vm_reader"):
            raise ValueError("VM reader version/pins changed between phases")
        prior_bytes = previous.get("raw_bytes")
        if type(prior_bytes) is not int or not 0 < prior_bytes <= o.TOTAL_BYTES or prior_bytes + total > o.TOTAL_BYTES:
            raise ValueError("Combined BEFORE/AFTER raw byte limit")
    return {"schema": SCHEMA, "provenance": p.PROVENANCE, "scope": "metadata_only", "run_id": policy["run_id"], "phase": policy["phase"], "challenge": policy["challenge"],
            **({"vm_reader": copy.deepcopy(policy["vm_reader"])} if version_two else {}),
            "policy_sha256": b.digest(policy), "plan_sha256": b.digest(plan), "reader_code_sha256": r.code_hashes(),
            "importer_code_sha256": {name: b.file_digest(p.ROOT / name) for name in ("chaosgen/ingestion/lab_domain_operator_import.py", "chaosgen/ingestion/lab_domain_vm_bridge.py", "scripts/import_lab_domain_operator_metadata.py", "chaosgen/storage/atomic_io.py")},
            "identity_sha256": identity, "source_proof": copy.deepcopy(proof), "configuration_evidence": copy.deepcopy(review["configuration_evidence"]),
            "receipt_sha256": receipt_ids, "earliest_read": earliest, "latest_read": latest, "raw_bytes": total, "previous_sha256": policy["previous_sha256"],
            "source_independently_authenticated": False, "effective_loaded_config_verified": False, "fit_certified": False,
            "capture_authorized": False, "scoring_allowed": False}


def import_files(policy_path, policy_sha256, plan_path, metadata_path, vm_path, primary, backup, *, now, previous_path=None, allow_synthetic_same_volume=False):
    policy = b.read_hashed_json(policy_path, policy_sha256, maximum_bytes=o.MAX_BYTES)
    policy_shape(policy)
    roots = b.validate_roots({"context": "fixture" if allow_synthetic_same_volume else "read_only_demo"}, Path(primary), Path(backup))
    if allow_synthetic_same_volume:
        import sys
        if not getattr(sys, "_repository_synthetic_guard", False): raise PermissionError("Same-volume exemption is synthetic only")
    stem = s.bounded_name(policy["run_id"]) + "-" + s.bounded_name(policy["phase"])
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", policy["run_id"]) or policy["phase"] not in {"before", "after"}:
        raise ValueError("Safe immutable phase filename required")
    with ExitStack() as locks:
        for root in sorted(roots, key=lambda value: str(value).casefold()):
            locks.enter_context(ExclusiveFileLock(root / (stem + ".lock")))
        if any((root / (stem + ".claim.json")).exists() or (root / (stem + ".admission.json")).exists() for root in roots):
            raise ValueError("Consumed or partial metadata phase; no implicit retry")
        b.mirrored_write(*roots, stem + ".claim.json", {"policy_sha256": policy_sha256, "scope": "metadata_only"})
        try:
            plan = b.read_hashed_json(plan_path, policy["plan_sha256"], maximum_bytes=o.MAX_BYTES)
            metadata = b.read_hashed_json(metadata_path, policy["metadata_sha256"], maximum_bytes=o.TOTAL_BYTES)
            vm = b.read_hashed_json(vm_path, policy["vm_sha256"], maximum_bytes=o.MAX_BYTES)
            previous = b.read_hashed_json(previous_path, policy["previous_sha256"], maximum_bytes=o.MAX_BYTES) if previous_path is not None else None
            value = admit(policy, plan, metadata, vm, now=now, previous=previous)
            for name, document in (("metadata", metadata), ("vm", vm), ("admission", value)):
                b.mirrored_write(*roots, stem + "." + name + ".json", document)
            return value
        except (ValueError, TypeError, KeyError, OSError):
            b.mirrored_write(*roots, stem + ".failure.json", {"status": "rejected", "policy_sha256": policy_sha256, "capture_authorized": False})
            raise ValueError("Operator metadata admission rejected; claim retained") from None
