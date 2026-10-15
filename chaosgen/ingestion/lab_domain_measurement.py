"""Offline D1/D2 preparation and sanitized clock review; no transport or admission.

Witness hashes bind assertions, not source truth. A structurally valid review
never produces accepted bounds, CLEAN, source authentication or A1 authority.
"""
from __future__ import annotations

import hashlib
import base64
import json
import math
import re
from decimal import Decimal, InvalidOperation, localcontext

SECOND = 1_000_000
STEP = 60 * SECOND
MAX_BYTES = 16 * 2**20
POST_HOLDOUT_US = 1791781200 * SECOND
ENDPOINT = "http://10.50.1.220:9090"
ROLES = frozenset({
    "resource_raw", "resource_clock", "capacity_raw", "baseline_workload_ready",
    "pod_identity", "pod_owner", "replicaset_owner", "desired_replicas",
    "count", "count_sample_timestamp", "buckets", "bucket_sample_timestamp",
    "pipeline_up", "pipeline_refuse", "pipeline_export_failures",
})
LABELS = frozenset({
    "__name__", "job", "instance", "service_name", "service_namespace", "service",
    "namespace", "cluster", "container", "pod", "http_status",
    "http_response_status_code", "status_code", "span_kind", "le", "source_metric",
    "source_role", "source_key", "uid", "node", "resource", "unit",
})
KINDS = {"cumulative_counter": "cumulative", "histogram_bucket": "cumulative",
         "gauge": "instant", "delta_counter": "delta"}
SHA = re.compile(r"[0-9a-f]{64}\Z")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
METRIC = re.compile(r"[a-zA-Z_:][a-zA-Z0-9_:]*\Z")
NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?\Z")


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False).encode("ascii")


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def closed(value, fields):
    if not isinstance(value, dict) or set(value) != set(fields):
        raise ValueError("Closed measurement schema required")


def integer(value, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError("Bounded integer required")
    return value


def sha(value):
    if not isinstance(value, str) or not SHA.fullmatch(value):
        raise ValueError("Pinned SHA256 witness required")


def name(value):
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise ValueError("Bounded measurement identity required")


def selector(labels):
    if not isinstance(labels, dict) or not {"__name__", "job", "instance"} <= set(labels) or set(labels) - LABELS:
        raise ValueError("Named metric and exact job/instance labels required")
    for key, value in labels.items():
        if not isinstance(value, str) or not 0 < len(value) <= 256 or any(ord(c) < 32 for c in value):
            raise ValueError("Bounded projected labels required")
    if not METRIC.fullmatch(labels["__name__"]):
        raise ValueError("Exact source metric name required")
    return labels["__name__"] + "{" + ",".join(
        key + "=" + json.dumps(value, ensure_ascii=True)
        for key, value in sorted(labels.items()) if key != "__name__"
    ) + "}"


def expected_kind(role, labels):
    if role == "count" or role == "resource_raw" and labels.get("source_metric") != "container_memory_working_set_bytes":
        return "cumulative_counter"
    if role == "buckets":
        return "histogram_bucket"
    if role in {"pipeline_refuse", "pipeline_export_failures"}:
        return "delta_counter"
    return "gauge"


def prepare(manifest):
    """Validate independent inventory assertions and calculate bounded GETs.

    No requests are sent. The caller must independently review instrumented
    types, original clocks, UID ownership and effective loaded configuration.
    """
    closed(manifest, {"schema", "provenance", "run_id", "source_fingerprint",
                      "window_start_us", "window_end_us", "source_support_start_us", "step_us", "witness",
                      "inventory", "budgets"})
    if manifest["schema"] != "lab-domain-measurement-manifest/1" or manifest["provenance"] not in {"generated_synthetic_only", "operator_supplied_sanitized"}:
        raise ValueError("Explicit synthetic or sanitized provenance required")
    for key in ("run_id", "source_fingerprint"):
        name(manifest[key])
    start = integer(manifest["window_start_us"], POST_HOLDOUT_US, 2**53)
    support = integer(manifest["source_support_start_us"], POST_HOLDOUT_US, start)
    if start - support > 660 * SECOND:
        raise ValueError("Measurement source lookback exceeds pinned 660-second support")
    end = integer(manifest["window_end_us"], start + STEP, start + 3600 * SECOND)
    if start % SECOND or manifest["step_us"] != STEP or type(manifest["step_us"]) is not int or (end - start) % STEP:
        raise ValueError("Aligned 60-second measurement grid required")
    witness = manifest["witness"]
    closed(witness, {"inventory_basis", "inventory_sha256", "ownership_sha256",
                     "instrumentation_sha256", "clock_review_sha256", "pipeline_filter_sha256",
                     "observed_at_us", "status_absence", "status_completeness_sha256"})
    if witness["inventory_basis"] != "independent_instrumentation_and_named_objects":
        raise ValueError("Surviving responses cannot define expected inventory")
    for key in ("inventory_sha256", "ownership_sha256", "instrumentation_sha256",
                "clock_review_sha256", "pipeline_filter_sha256"):
        sha(witness[key])
    integer(witness["observed_at_us"], POST_HOLDOUT_US, start)
    if witness["status_absence"] == "zero_with_completeness":
        sha(witness["status_completeness_sha256"])
    elif witness["status_absence"] != "unknown" or witness["status_completeness_sha256"] is not None:
        raise ValueError("Absence requires an independent completeness witness")
    budgets = manifest["budgets"]
    closed(budgets, {"max_requests", "max_rows", "max_bytes_per_response", "max_total_bytes", "timeout_ms"})
    for key, upper in (("max_requests", 128), ("max_rows", 100_000),
                       ("max_bytes_per_response", 2**20), ("max_total_bytes", 128 * 2**20),
                       ("timeout_ms", 10_000)):
        integer(budgets[key], 1, upper)
    inventory = manifest["inventory"]
    if not isinstance(inventory, list) or not 1 <= len(inventory) <= 1024:
        raise ValueError("Bounded independent inventory required")
    names, identities, roles, queries = set(), set(), set(), set()
    counts, buckets = set(), {}
    for item in inventory:
        closed(item, {"id", "role", "labels", "type", "temporality", "clock_labels",
                      "epoch_labels", "clock_origin", "epoch_origin", "source_ref_sha256"})
        name(item["id"])
        sha(item["source_ref_sha256"])
        role = item["role"]
        if role not in ROLES or item["id"] in names:
            raise ValueError("Unique inventory ID and reviewed role required")
        roles.add(role)
        names.add(item["id"])
        for key in ("labels", "clock_labels", "epoch_labels"):
            queries.add(selector(item[key]))
        if len({selector(item[key]) for key in ("labels", "clock_labels", "epoch_labels")}) != 3:
            raise ValueError("Distinct value, original clock and epoch selectors required")
        identity = (role, canonical(item["labels"]))
        if identity in identities:
            raise ValueError("Duplicate expected series identity")
        identities.add(identity)
        if item["type"] != expected_kind(role, item["labels"]) or KINDS.get(item["type"]) != item["temporality"]:
            raise ValueError("Reviewed source type/temporality mismatch")
        if item["clock_origin"] != "original_source_timestamp" or item["epoch_origin"] != "original_source_epoch":
            raise ValueError("Evaluation timestamps cannot replace original source clocks")
        if role in {"count", "buckets"}:
            base = {key: value for key, value in item["labels"].items() if key not in {"__name__", "le"}}
            group = canonical(base)
            if role == "count":
                counts.add(group)
            else:
                try:
                    bound = float(item["labels"]["le"])
                except (KeyError, ValueError):
                    raise ValueError("Explicit positive bucket boundary required") from None
                if math.isnan(bound) or bound <= 0 or bound in buckets.setdefault(group, set()):
                    raise ValueError("Unique positive bucket boundaries required")
                buckets[group].add(bound)
    if roles != ROLES:
        raise ValueError("Complete reviewed per-role inventory required")
    if counts != set(buckets) or any(math.inf not in values or not any(math.isfinite(v) for v in values) for values in buckets.values()):
        raise ValueError("Each count needs an independent finite and +Inf bucket inventory")
    if len(canonical(manifest)) > 2**20:
        raise ValueError("Manifest byte budget exceeded")
    samples = (end - start) // STEP + 1
    rows = len(queries) * samples
    maximum_bytes = len(queries) * budgets["max_bytes_per_response"]
    if len(queries) > budgets["max_requests"] or rows > budgets["max_rows"] or maximum_bytes > budgets["max_total_bytes"]:
        raise ValueError("Calculated request/row/byte budgets exceed the reviewed caps")
    return {"schema": "lab-domain-measurement-request-plan/1", "manifest_sha256": digest(manifest),
            "samples_per_selector": samples, "planned_rows": rows,
            "maximum_response_bytes": maximum_bytes, "requests": [
                {"id": digest(query), "method": "GET", "endpoint": ENDPOINT,
                 "path": "/api/v1/query_range", "params": {"query": query,
                     "start": start // SECOND, "end": end // SECOND, "step": 60},
                 "timeout_ms": budgets["timeout_ms"], "max_response_bytes": budgets["max_bytes_per_response"],
                 "retries": 0, "redirects": False}
                for query in sorted(queries)],
            "dispatch_implemented": False, "source_authenticated": False,
            "accepted_d1": False, "accepted_d2": False, "execution_authorized": False}


def distribution(values):
    ordered = sorted(values)
    return {"count": len(ordered), "min": ordered[0] if ordered else None,
            "p95": ordered[math.ceil(0.95 * len(ordered)) - 1] if ordered else None,
            "max": ordered[-1] if ordered else None}


def review(manifest, projection):
    """Review caller-supplied sanitized scalar samples, without choosing bounds."""
    plan = prepare(manifest)
    closed(projection, {"schema", "provenance", "manifest_sha256", "source_fingerprint",
                        "request_receipts", "series"})
    if projection["schema"] != "lab-domain-measurement-projection/1" or projection["provenance"] != manifest["provenance"] or projection["manifest_sha256"] != plan["manifest_sha256"] or projection["source_fingerprint"] != manifest["source_fingerprint"]:
        raise ValueError("Measurement projection identity/pin/provenance mismatch")
    if len(canonical(projection)) > MAX_BYTES:
        raise ValueError("Sanitized projection byte budget exceeded")
    receipts = projection["request_receipts"]
    if not isinstance(receipts, list) or len(receipts) != len(plan["requests"]):
        raise ValueError("One receipt per planned request required")
    reasons, seen, byte_count, row_count = set(), set(), 0, 0
    requests = {item["id"]: item for item in plan["requests"]}
    for receipt in receipts:
        closed(receipt, {"request_id", "rows", "bytes", "complete", "source_fingerprint"})
        key = receipt["request_id"]
        if key not in requests or key in seen:
            raise ValueError("Unexpected or repeated request receipt")
        seen.add(key)
        integer(receipt["rows"], 0, manifest["budgets"]["max_rows"])
        integer(receipt["bytes"], 0, requests[key]["max_response_bytes"])
        if type(receipt["complete"]) is not bool:
            raise ValueError("Explicit completion state required")
        byte_count += receipt["bytes"]
        row_count += receipt["rows"]
        if receipt["complete"] is not True or receipt["rows"] != plan["samples_per_selector"]:
            reasons.add("partial_response")
        if receipt["source_fingerprint"] != manifest["source_fingerprint"]:
            reasons.add("source_drift")
    if byte_count > manifest["budgets"]["max_total_bytes"] or row_count > manifest["budgets"]["max_rows"]:
        raise ValueError("Total response byte/row cap exceeded")
    series = projection["series"]
    if not isinstance(series, list) or len(series) > len(manifest["inventory"]):
        raise ValueError("Bounded projected series required")
    expected = {item["id"]: item for item in manifest["inventory"]}
    supplied = {}
    for item in series:
        closed(item, {"id", "samples"})
        if item["id"] not in expected or item["id"] in supplied:
            raise ValueError("Unknown or duplicated series ID")
        supplied[item["id"]] = item["samples"]
    start, end = manifest["window_start_us"], manifest["window_end_us"]
    grid = set(range(start, end + 1, STEP))
    reports = {}
    for key, descriptor in expected.items():
        samples = supplied.get(key, [])
        if not isinstance(samples, list) or len(samples) > len(grid):
            raise ValueError("Bounded projected samples required")
        slots, ages, gaps, faults, previous = set(), [], [], set(), None
        for sample in samples:
            closed(sample, {"observed_at_us", "source_at_us", "epoch_us", "value"})
            stamp = integer(sample["observed_at_us"], start, end)
            if stamp not in grid or stamp in slots or slots and stamp <= max(slots):
                raise ValueError("Unique ascending measurement grid required")
            slots.add(stamp)
            source, epoch, value = (sample[field] for field in ("source_at_us", "epoch_us", "value"))
            if source is None or epoch is None or value is None:
                faults.add("missing_value_clock_epoch")
                previous = None
                continue
            if type(source) is not int or type(epoch) is not int or type(value) not in {int, float} or not math.isfinite(value) or not 0 <= epoch <= source <= 2**53:
                faults.add("invalid_value_clock_epoch")
                previous = None
                continue
            ages.append(stamp - source)
            if source > stamp:
                faults.add("future_clock")
            if source < manifest["source_support_start_us"]:
                faults.add("source_before_support")
            if descriptor["type"] != "gauge" and value < 0:
                faults.add("negative_counter")
            role = descriptor["role"]
            if role == "pipeline_up" and value != 1 or role in {"pipeline_refuse", "pipeline_export_failures"} and value != 0:
                faults.add("pipeline_unhealthy")
            if role in {"resource_clock", "count_sample_timestamp", "bucket_sample_timestamp"} and value != source / SECOND:
                faults.add("original_clock_mismatch")
            if previous is not None:
                old_stamp, old_source, old_epoch, old_value = previous
                if stamp - old_stamp != STEP:
                    faults.add("missing_predecessor")
                gaps.append(source - old_source)
                if source <= old_source:
                    faults.add("nonincreasing_source_clock")
                if epoch != old_epoch:
                    faults.add("epoch_changed")
                if descriptor["type"] in {"cumulative_counter", "histogram_bucket"} and value < old_value:
                    faults.add("counter_reset")
            previous = stamp, source, epoch, value
        if slots != grid:
            faults.add("missing_slots")
        reasons.update(faults)
        reports[key] = {"role": descriptor["role"], "expected_samples": len(grid),
                        "supplied_samples": len(slots), "age_us": distribution(ages),
                        "gap_us": distribution(gaps), "reasons": sorted(faults)}
    return {"schema": "lab-domain-measurement-review/1", "provenance": manifest["provenance"],
            "manifest_sha256": plan["manifest_sha256"], "projection_sha256": digest(projection),
            "status": "BLOCKED" if reasons else "REVIEW_REQUIRED", "reasons": sorted(reasons),
            "series": reports, "reported_response_bytes": byte_count,
            "source_authenticated": False, "accepted_d1": False, "accepted_d2": False,
            "bounds_selected": False, "clean": False, "execution_authorized": False}


def seconds_us(value):
    """Exact decimal seconds to integer microseconds; no timestamp rounding."""
    if isinstance(value, bool) or not isinstance(value, (int, Decimal, str)):
        raise ValueError("Exact scalar timestamp required")
    if len(str(value)) > 64 or isinstance(value, str) and not NUMBER.fullmatch(value):
        raise ValueError("Timestamp text budget exceeded")
    try:
        seconds = Decimal(value)
        if not seconds.is_finite() or not 0 <= seconds <= Decimal("9007199254.740992"):
            raise ValueError("Finite bounded source timestamp required")
        if seconds == 0:
            return 0
        if seconds.adjusted() < -6:
            raise ValueError("Sub-microsecond timestamp not admitted")
        with localcontext() as context:
            context.prec = 80
            scaled = seconds * SECOND
        if scaled != scaled.to_integral_value():
            raise ValueError("Sub-microsecond timestamp not admitted")
        return int(scaled)
    except InvalidOperation as exc:
        raise ValueError("Invalid decimal timestamp") from exc


def project(manifest, capture):
    """Derive projection/accounting from pinned saved aggregate response bytes.

    No transport or source authentication. Source ownership and the truth of
    acquisition context remain independent evidence, even when parsing passes.
    """
    plan = prepare(manifest)
    closed(capture, {"schema", "provenance", "manifest_sha256", "request_plan_sha256",
                     "source_fingerprint", "responses"})
    if capture["schema"] != "lab-domain-measurement-capture/1" or capture["provenance"] != manifest["provenance"] or capture["manifest_sha256"] != plan["manifest_sha256"] or capture["request_plan_sha256"] != digest(plan) or capture["source_fingerprint"] != manifest["source_fingerprint"]:
        raise ValueError("Capture identity/manifest/request-plan pin mismatch")
    if len(canonical(capture)) > MAX_BYTES or not isinstance(capture["responses"], list) or len(capture["responses"]) > len(plan["requests"]):
        raise ValueError("Bounded saved response inventory required")
    labels_by_query = {}
    for item in manifest["inventory"]:
        for field in ("labels", "clock_labels", "epoch_labels"):
            labels_by_query[selector(item[field])] = item[field]
    requests = {item["id"]: item for item in plan["requests"]}
    saved, completions, response_receipts = {}, {}, []
    start, end = manifest["window_start_us"], manifest["window_end_us"]
    grid = set(range(start, end + 1, STEP))
    for response in capture["responses"]:
        closed(response, {"request_id", "status_code", "body_base64", "source_fingerprint"})
        key = response["request_id"]
        if key not in requests or key in saved:
            raise ValueError("Unexpected/duplicate saved request")
        integer(response["status_code"], 100, 599)
        name(response["source_fingerprint"])
        text = response["body_base64"]
        cap = requests[key]["max_response_bytes"]
        if not isinstance(text, str) or len(text) > 4 * ((cap + 2) // 3):
            raise ValueError("Saved response byte cap exceeded")
        try:
            payload = base64.b64decode(text, validate=True)
        except (ValueError, UnicodeError) as exc:
            raise ValueError("Strict saved response base64 required") from exc
        if len(payload) > cap:
            raise ValueError("Saved response byte cap exceeded")
        body_pin = hashlib.sha256(payload).hexdigest()
        values, complete = {}, False
        if response["status_code"] == 200:
            body = pinned_json(payload, body_pin, decimal_numbers=True)
            if not isinstance(body, dict) or set(body) - {"status", "data", "warnings", "infos", "error", "errorType"}:
                raise ValueError("Closed Prometheus aggregate envelope required")
            if body.get("status") == "success":
                if set(body) - {"status", "data", "warnings", "infos"}:
                    raise ValueError("Ambiguous success/error envelope")
                for field in ("warnings", "infos"):
                    if field in body and (not isinstance(body[field], list) or any(not isinstance(x, str) for x in body[field])):
                        raise ValueError("Bounded response warning inventory required")
                data = body.get("data")
                closed(data, {"resultType", "result"})
                if data["resultType"] != "matrix" or not isinstance(data["result"], list) or len(data["result"]) > 1:
                    raise ValueError("One exact aggregate matrix series per selector required")
                if data["result"]:
                    series = data["result"][0]
                    closed(series, {"metric", "values"})
                    if series["metric"] != labels_by_query[requests[key]["params"]["query"]]:
                        raise ValueError("Saved series labels differ from independent inventory")
                    if not isinstance(series["values"], list) or len(series["values"]) > len(grid):
                        raise ValueError("Saved matrix row cap exceeded")
                    previous = None
                    for row in series["values"]:
                        if not isinstance(row, list) or len(row) != 2:
                            raise ValueError("Exact timestamp/value sample pairs required")
                        if type(row[0]) not in {int, Decimal}:
                            raise ValueError("Numeric evaluation timestamp required")
                        stamp = seconds_us(row[0])
                        if stamp not in grid or previous is not None and stamp <= previous:
                            raise ValueError("Saved rows must follow the exact unique ascending grid")
                        value = row[1]
                        if not isinstance(value, str) or not 0 < len(value) <= 64 or not NUMBER.fullmatch(value):
                            raise ValueError("Bounded numeric sample strings required")
                        try:
                            number = Decimal(value)
                        except InvalidOperation as exc:
                            raise ValueError("Numeric aggregate sample required") from exc
                        if not number.is_finite() or not math.isfinite(float(number)) or Decimal(str(float(number))) != number:
                            raise ValueError("Nonfinite aggregate sample denied")
                        values[stamp] = value
                        previous = stamp
                complete = set(values) == grid and not body.get("warnings") and not body.get("infos")
            elif body.get("status") != "error":
                raise ValueError("Explicit saved success/error status required")
        saved[key] = values
        completions[key] = complete
        response_receipts.append({"request_id": key, "body_sha256": body_pin,
                                  "derived_bytes": len(payload), "derived_rows": len(values),
                                  "status_code": response["status_code"]})
    supplied = {item["request_id"]: item for item in capture["responses"]}
    receipts = []
    for key, request in requests.items():
        response = supplied.get(key)
        body_receipt = next((item for item in response_receipts if item["request_id"] == key), None)
        values = saved.get(key, {})
        receipts.append({"request_id": key, "rows": len(values),
                         "bytes": body_receipt["derived_bytes"] if body_receipt else 0,
                         "complete": bool(completions.get(key, False)),
                         "source_fingerprint": response["source_fingerprint"] if response else manifest["source_fingerprint"]})
    projected = []
    for descriptor in manifest["inventory"]:
        columns = [saved.get(digest(selector(descriptor[field])), {})
                   for field in ("labels", "clock_labels", "epoch_labels")]
        samples = []
        for stamp in sorted(grid):
            value, clock, epoch = [column.get(stamp) for column in columns]
            samples.append({"observed_at_us": stamp,
                            "source_at_us": seconds_us(clock) if clock is not None else None,
                            "epoch_us": seconds_us(epoch) if epoch is not None else None,
                            "value": float(value) if value is not None else None})
        projected.append({"id": descriptor["id"], "samples": samples})
    projection = {"schema": "lab-domain-measurement-projection/1",
                  "provenance": manifest["provenance"], "manifest_sha256": plan["manifest_sha256"],
                  "source_fingerprint": manifest["source_fingerprint"],
                  "request_receipts": receipts, "series": projected}
    report = review(manifest, projection)
    return {"schema": "lab-domain-measurement-projector-result/1", "status": report["status"],
            "capture_sha256": digest(capture), "request_plan_sha256": digest(plan),
            "body_receipts": sorted(response_receipts, key=lambda item: item["request_id"]),
            "projection": projection, "review": report,
            "source_authenticated": False, "accepted_d1": False, "accepted_d2": False,
            "execution_authorized": False}


def pinned_json(payload, expected_sha256, *, decimal_numbers=False):
    """Parse the same bounded, pinned bytes; reject duplicate/nonfinite JSON."""
    sha(expected_sha256)
    if type(payload) is not bytes or len(payload) > MAX_BYTES or hashlib.sha256(payload).hexdigest() != expected_sha256:
        raise ValueError("Pinned measurement bytes mismatch or exceed budget")

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate measurement JSON key")
            result[key] = value
        return result

    def nonfinite(value):
        raise ValueError("Nonfinite measurement JSON")

    try:
        return json.loads(payload, object_pairs_hook=unique, parse_constant=nonfinite,
                          parse_float=Decimal if decimal_numbers else float)
    except (UnicodeError, RecursionError, InvalidOperation) as exc:
        raise ValueError("Invalid bounded measurement JSON") from exc
