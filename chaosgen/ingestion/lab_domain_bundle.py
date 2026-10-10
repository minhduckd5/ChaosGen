"""Bounded, aggregate-only evidence collection for a registered new window.

No scheduling, credentials, scoring, training, or infrastructure mutations.
Transport is supplied explicitly; fixture execution never admits HTTP transport.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

import requests


def canonical(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def file_digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


PROTECTED = ((1791522000.0, 1791781200.0),)  # Oct 9 noon--Oct 12 noon +07
ROLES = {
    "resource_raw",
    "resource_clock",
    "capacity_raw",
    "baseline_workload_ready",
    "pod_identity",
    "pod_owner",
    "replicaset_owner",
    "desired_replicas",
    "count",
    "count_sample_timestamp",
    "buckets",
    "bucket_sample_timestamp",
    "log_volume",
    "log_error_rate",
    "pipeline_up",
    "pipeline_drop",
    "pipeline_refuse",
    "pipeline_export_failures",
}
REQUIRED = ROLES - {"log_volume", "log_error_rate"}
BLOCKED_PATHS = (
    "prospective-holdout",
    "lab-domain-test-b",
    "baseline-attestation",
    "/.ssh/",
    "/.kube/",
    "/secrets/",
    "/backups/",
    "/sensitive/",
)


def safe_folder(path):
    path = Path(path).resolve()
    if any(part in path.as_posix().lower() for part in BLOCKED_PATHS):
        raise ValueError("Protected evidence path")
    return path


def duration_seconds(value):
    units = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
    tokens = re.findall(r"(\d+(?:\.\d+)?)(ms|s|m|h|d|w)", value)
    if not tokens or "".join(a + b for a, b in tokens) != value:
        raise ValueError("Unsupported query duration")
    return sum(float(a) * units[b] for a, b in tokens)


def query_support(query):
    """Conservative range + offset + ordinary selector lookback support."""
    if "@" in query or re.search(r"offset\s*-", query):
        raise ValueError("Absolute or forward query timestamps are closed")
    ranges = re.findall(r"\[([^\]]+)\]", query)
    if any(":" in item for item in ranges):
        raise ValueError("Subqueries require a separately reviewed planner")
    offsets = re.findall(r"\boffset\s+(\d+[a-z]+)", query)
    return max(300, sum(duration_seconds(x) for x in ranges)) + sum(
        duration_seconds(x) for x in offsets
    )


def validate_registration(registration, expected_hash):
    if digest(registration) != expected_hash:
        raise ValueError("Registration hash mismatch")
    if registration["context"] not in ("fixture", "read_only_demo", "demo_fault"):
        raise ValueError("Closed evaluation context")
    if registration["context"] != "fixture" and not registration.get(
        "collection_approved"
    ):
        raise PermissionError("Exact window collection approval required")
    start, end = registration["support_start"], registration["support_end"]
    if not all(math.isfinite(x) for x in (start, end)) or end <= start:
        raise ValueError("Invalid support interval")
    if registration["approved_at"] >= start:
        raise ValueError("No backdated registration")
    if (
        abs(start / 60 - round(start / 60)) > 1e-6
        or abs((end - start) / 60 - round((end - start) / 60)) > 1e-6
    ):
        raise ValueError("Registration must use whole 60-second bins")
    if any(start < b and a < end for a, b in PROTECTED):
        raise ValueError("Protected holdout overlap")
    queries = registration["queries"]
    roles = [q["role"] for q in queries]
    if (
        len(roles) != len(set(roles))
        or not REQUIRED.issubset(roles)
        or set(roles) - ROLES
    ):
        raise ValueError("Incomplete or duplicate query inventory")
    for q in queries:
        if q["service"] not in ("prometheus", "loki"):
            raise ValueError("Unsupported aggregate service")
        if (q["role"].startswith("log_")) != (q["service"] == "loki"):
            raise ValueError("Wrong aggregate service for role")
        if q["lookback_seconds"] < query_support(q["query"]):
            raise ValueError("Understated query support")
        if not q["allowed_labels"]:
            raise ValueError("Explicit sanitized label allowlist required")
    for url in registration["endpoints"].values():
        parsed = urlsplit(url)
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or (parsed.username or parsed.password or parsed.query or parsed.fragment)
        ):
            raise ValueError("Invalid source endpoint")
    for name in (
        "mapping_sha256",
        "policy_sha256",
        "collector_sha256",
        "source_fingerprint",
    ):
        if not registration.get(name):
            raise ValueError("Missing immutable source/code binding")
    proof = registration["source_proof"]
    if (
        set(proof)
        != {
            "namespace",
            "source_fingerprint",
            "ownership",
            "identity_metadata",
            "native_http_unsampled",
            "http_source",
            "pipeline_labels",
        }
        or proof["source_fingerprint"] != registration["source_fingerprint"]
    ):
        raise ValueError("Sanitized immutable source proof required")
    if not proof["pipeline_labels"]:
        raise ValueError("Native metrics pipeline label binding required")
    if registration["context"] != "fixture" and registration[
        "collector_sha256"
    ] != file_digest(__file__):
        raise ValueError("Registered collector code changed")
    return registration


def plan_requests(registration):
    """Preflight ALL implicit support before dispatching any request."""
    planned = []
    for q in registration["queries"]:
        left = registration["support_start"] + q["lookback_seconds"]
        end = registration["support_end"]
        if left >= end:
            raise ValueError("Window too short for query support")
        while left < end:
            right = min(left + 1800, end)
            last = right - 60
            if last < left:
                raise ValueError("Window too short for query support")
            earliest = left - q["lookback_seconds"]
            if earliest < registration["support_start"] or any(
                earliest < b and a <= last for a, b in PROTECTED
            ):
                raise ValueError("Query support overlaps protected/outside interval")
            planned.append(
                {
                    "role": q["role"],
                    "service": q["service"],
                    "query": q["query"],
                    "start": left,
                    "end": last,
                    "step": 60,
                    "support_start": earliest,
                    "allowed_labels": q["allowed_labels"],
                    "required_labels": registration["source_proof"]["pipeline_labels"]
                    if q["role"].startswith("pipeline_")
                    else {},
                }
            )
            left = right
    if len(planned) > 120:
        raise ValueError("Query attempt budget exceeded before dispatch")
    return planned


def validate_matrix(response, request):
    if (
        response.get("status") != "success"
        or response.get("warnings")
        or response.get("infos")
    ):
        raise ValueError("Failed/partial/warned aggregate response")
    data = response.get("data", {})
    if data.get("resultType") != "matrix":
        raise ValueError("Numeric matrix required; raw logs are prohibited")
    if len(canonical(response)) > 16 * 2**20:
        raise ValueError("Response byte budget exceeded")
    seen = {}
    for series in data["result"]:
        labels = series["metric"]
        if set(labels) - set(request["allowed_labels"]) or not all(
            isinstance(v, str) and len(v) <= 512 for v in labels.values()
        ):
            raise ValueError("Unapproved source labels")
        if any(labels.get(k) != v for k, v in request["required_labels"].items()):
            raise ValueError("Independent pipeline source label mismatch")
        identity = canonical(labels)
        for stamp, value in series["values"]:
            if (
                not math.isfinite(stamp)
                or not request["start"] <= stamp <= request["end"]
            ):
                raise ValueError("Sample outside registered query")
            if (
                abs(
                    (stamp - request["start"]) / 60
                    - round((stamp - request["start"]) / 60)
                )
                > 1e-6
            ):
                raise ValueError("Sample off registered cadence")
            float(value)  # NaN/Inf remain missing in the unchanged numerical adapter.
            key = (identity, stamp)
            if key in seen and seen[key] != str(value):
                raise ValueError("Conflicting duplicated chunk point")
            seen[key] = str(value)


class AggregateHTTPTransport:
    """GET numeric aggregates only; no SDK retry, redirects, raw log or auth discovery."""

    def __init__(self, registration, approval_hash):
        validate_registration(registration, approval_hash)
        if registration["context"] == "fixture":
            raise PermissionError("Fixture cannot open real HTTP transport")
        self.endpoints = registration["endpoints"]
        self.support_end = registration["support_end"]
        self.allowed_requests = {digest(r): r for r in plan_requests(registration)}
        self.session = requests.Session()
        self.session.trust_env = False

    def __call__(self, request):
        if (
            digest(request) not in self.allowed_requests
            or self.allowed_requests[digest(request)] != request
        ):
            raise PermissionError("Unregistered aggregate HTTP request")
        if time.time() < self.support_end:
            raise PermissionError("Batch window must finish before HTTP collection")
        deadline = time.monotonic() + 30
        service = request["service"]
        endpoint = (
            "/api/v1/query_range"
            if service == "prometheus"
            else "/loki/api/v1/query_range"
        )
        params = {k: request[k] for k in ("query", "start", "end", "step")}
        if service == "loki":
            params.update(
                start=str(round(params["start"] * 1e9)),
                end=str(round(params["end"] * 1e9)),
            )
        with self.session.get(
            self.endpoints[service].rstrip("/") + endpoint,
            params=params,
            timeout=(4, 25),
            allow_redirects=False,
            stream=True,
        ) as response:
            if response.status_code != 200:
                raise ValueError("Aggregate HTTP status blocked")
            chunks, size = [], 0
            for chunk in response.iter_content(65536):
                if time.monotonic() >= deadline:
                    raise TimeoutError("Aggregate request wall budget exceeded")
                size += len(chunk)
                if size > 16 * 2**20:
                    raise ValueError("Aggregate response too large")
                chunks.append(chunk)
            return json.loads(b"".join(chunks))


def write_new(path, payload):
    """Exclusive immutable write; an existing identical file is an idempotent retry."""
    import os

    if path.exists():
        if path.read_bytes() != payload:
            raise ValueError("Immutable artifact collision")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())


def mirrored_write(primary, backup, name, value):
    payload = canonical(value)
    for root in (primary, backup):
        write_new(root / name, payload)
    expected = hashlib.sha256(payload).hexdigest()
    if any(file_digest(root / name) != expected for root in (primary, backup)):
        raise ValueError("Backup hash mismatch")
    return {"name": name, "sha256": expected}


def collect_bundle(
    registration,
    approval_hash,
    transport,
    source_proof,
    primary,
    backup,
    *,
    clock=time.monotonic,
):
    """One finite pull; unknown identity/quality never becomes a CLEAN declaration.

    source_proof is an explicit approved non-secret metadata reader. Its proof must
    contain the exact registration source fingerprint and immutable ownership map.
    New-window numeric ownership and completeness are independently checked later.
    """
    validate_registration(registration, approval_hash)
    planned = plan_requests(registration)
    primary, backup = safe_folder(primary), safe_folder(backup)
    if (
        primary == backup
        or primary.is_relative_to(backup)
        or backup.is_relative_to(primary)
    ):
        raise ValueError("Distinct non-nested mirror roots required")
    if (
        registration["context"] != "fixture"
        and primary.drive.lower() == backup.drive.lower()
    ):
        raise ValueError("Live evidence requires different volumes")
    if registration["context"] == "fixture" and isinstance(
        transport, AggregateHTTPTransport
    ):
        raise PermissionError("Fixture transport boundary")
    started = clock()
    registration_ref = mirrored_write(
        primary, backup, "registration.json", registration
    )
    before = source_proof()
    if before != registration["source_proof"]:
        raise ValueError("Source/ownership before-proof mismatch")
    proof_ref = mirrored_write(primary, backup, "source-before.json", before)
    responses, total_bytes = [], 0
    for request in planned:
        if clock() - started >= 600:
            raise TimeoutError(
                "Collection deadline exhausted; partial bundle quarantined"
            )
        response = transport(dict(request))
        if clock() - started >= 600:
            raise TimeoutError("Collection deadline exceeded by request")
        validate_matrix(response, request)
        total_bytes += len(canonical(response))
        if total_bytes > 128 * 2**20:
            raise ValueError("Bundle byte budget exceeded")
        item = {
            "request": request,
            "response": response,
            "response_sha256": digest(response),
            "registration_sha256": approval_hash,
        }
        ref = mirrored_write(
            primary, backup, "responses/" + digest(request) + ".json", item
        )
        responses.append(ref)
    after = source_proof()
    if after != before or digest(registration) != approval_hash:
        raise ValueError("Source identity/ownership changed during pull")
    after_ref = mirrored_write(primary, backup, "source-after.json", after)
    manifest = {
        "schema": "lab-domain-new-window/1",
        "registration": registration_ref,
        "source_before": proof_ref,
        "source_after": after_ref,
        "responses": responses,
        "status": "captured_not_certified",
        "fit_certified": False,
        "attempts": len(planned),
        "scoring_permitted": False,
    }
    ref = mirrored_write(primary, backup, "manifest.json", manifest)
    return {**ref, "attempts": len(planned), "status": manifest["status"]}


def load_bundle(primary, backup, expected_manifest):
    """No glob, fallback, stale quality reuse, or arbitrary feature-file admission."""
    primary, backup = safe_folder(primary), safe_folder(backup)

    def read(ref):
        name = Path(ref["name"])
        if name.is_absolute() or ".." in name.parts:
            raise ValueError("Unsafe bundle reference")
        values = []
        for root in (primary, backup):
            path = (root / name).resolve()
            if not path.is_relative_to(root) or file_digest(path) != ref["sha256"]:
                raise ValueError("Bundle/mirror hash mismatch")
            values.append(json.loads(path.read_bytes()))
        if values[0] != values[1]:
            raise ValueError("Mirror divergence")
        return values[0]

    manifest = read({"name": "manifest.json", "sha256": expected_manifest})
    registration = read(manifest["registration"])
    validate_registration(registration, manifest["registration"]["sha256"])
    before, after = read(manifest["source_before"]), read(manifest["source_after"])
    if before != after or before != registration["source_proof"]:
        raise ValueError("Immutable source proof mismatch")
    expected = {digest(request): request for request in plan_requests(registration)}
    responses, found = [], set()
    for ref in manifest["responses"]:
        item = read(ref)
        key = digest(item["request"])
        if key not in expected or key in found or item["request"] != expected[key]:
            raise ValueError("Unregistered or duplicate bundle request")
        if item["registration_sha256"] != digest(registration) or item[
            "response_sha256"
        ] != digest(item["response"]):
            raise ValueError("Response source/hash binding mismatch")
        validate_matrix(item["response"], item["request"])
        found.add(key)
        responses.append(item)
    if found != set(expected):
        raise ValueError("Incomplete bundle query inventory")
    return registration, responses
