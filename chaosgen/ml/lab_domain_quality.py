"""Independent, preregistered NAR quality gate; no arithmetic or model changes."""

from __future__ import annotations

import math
from collections import defaultdict
from itertools import pairwise

from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ingestion import lab_domain_observer as o
from chaosgen.ingestion import lab_domain_source as s
from chaosgen.ml.lab_domain_window import points, build_features
from chaosgen.ml import lab_domain_transform as t

RESIDUAL_LIMITATION = (
    "Internally consistent co-loss/coalescing, post-ACK crash, between-observation "
    "drift and upstream/TSDB loss without independent ground truth may be undetectable."
)


def identity(labels):
    return tuple(sorted(labels.items()))


def validate_policy(registration):
    policy = registration["source_contract"]["quality_policy"]
    o.closed(policy, {
        "schema", "provenance", "inventory", "maximum_source_age_seconds",
        "minimum_source_gap_seconds", "maximum_source_gap_seconds",
        "maximum_rolling_support_seconds", "type_review_sha256",
    })
    if policy["schema"] != "lab-domain-quality-policy/1" or policy["provenance"] != "synthetic_fixture" or registration["context"] != "fixture":
        raise PermissionError("Only preregistered synthetic quality evidence implemented")
    s.sha256(policy["type_review_sha256"])
    for key in ("maximum_source_age_seconds", "minimum_source_gap_seconds", "maximum_source_gap_seconds", "maximum_rolling_support_seconds"):
        if s.timestamp(policy[key]) <= 0:
            raise ValueError("Explicit positive source/rolling bounds required")
    if policy["minimum_source_gap_seconds"] > policy["maximum_source_gap_seconds"] or policy["maximum_rolling_support_seconds"] < 360:
        raise ValueError("Inconsistent source support bounds")
    roles = {query["role"] for query in registration["queries"]}
    if not {"quality_clock", "quality_epoch"} <= roles:
        raise ValueError("Independent source clocks and epochs required")
    wanted = roles - {"quality_clock", "quality_epoch", "pipeline_drop"}
    inventory = policy["inventory"]
    if not isinstance(inventory, dict) or set(inventory) != wanted:
        raise ValueError("Complete independent expected inventory required")
    total = 0
    for role, descriptors in inventory.items():
        if not isinstance(descriptors, list) or not descriptors or len(descriptors) > 2048:
            raise ValueError("Bounded nonempty expected series required")
        seen = set()
        for descriptor in descriptors:
            o.closed(descriptor, {"labels", "type", "temporality", "clock_labels", "epoch_labels"})
            for field in ("labels", "clock_labels", "epoch_labels"):
                labels = descriptor[field]
                if not isinstance(labels, dict) or not labels or len(labels) > 64:
                    raise ValueError("Closed independent series labels required")
                for key, value in labels.items():
                    o.label_name(key)
                    o.text(value, 512)
            key = identity(descriptor["labels"])
            if key in seen:
                raise ValueError("Duplicate expected series identity")
            seen.add(key)
            kind = descriptor["type"]
            temporality = descriptor["temporality"]
            allowed = {"cumulative_counter": "cumulative", "histogram_bucket": "cumulative", "gauge": "instant", "delta_counter": "delta"}
            if kind not in allowed or allowed[kind] != temporality:
                raise ValueError("Unsupported source type/temporality")
            metric = descriptor["labels"].get("source_metric", "")
            expected = ("cumulative_counter" if role == "count" or (role == "resource_raw" and metric != "container_memory_working_set_bytes")
                        else "histogram_bucket" if role == "buckets"
                        else "delta_counter" if role in {"pipeline_refuse", "pipeline_export_failures"}
                        else "gauge")
            if kind != expected:
                raise ValueError("Reviewed source type does not match role semantics")
            total += 1
    if total > 4096:
        raise ValueError("Expected inventory byte/series budget")
    if len(b.canonical(policy)) > 2**20:
        raise ValueError("Quality policy byte budget")
    return policy


def evaluate(registration, items):
    """Classify quality before any score; never infer independent failure cause.

    Inventory and metadata types are independent preregistered fixture assertions.
    Live evidence is deliberately refused until a reviewed acquisition path exists.
    """
    policy = validate_policy(registration)
    inventory = policy["inventory"]
    data = {role: points(items, role) for role in inventory}
    clocks, epochs = points(items, "quality_clock"), points(items, "quality_epoch")
    starts = [item["request"]["start"] for item in items]
    if not starts:
        raise ValueError("No source data")
    planned = b.plan_requests(registration)
    lower = max(min(request["start"] for request in planned if request["role"] == role)
                for role in {request["role"] for request in planned})
    slots = list(range(round(lower * 1000), round(registration["support_end"] * 1000), 60000))
    reasons = defaultdict(set)
    expected_clocks, expected_epochs = set(), set()
    for role, descriptors in inventory.items():
        expected = {identity(x["labels"]) for x in descriptors}
        if set(data[role]) != expected:
            for slot in slots:
                reasons[slot].add("NAR-03:inventory:" + role)
        for descriptor in descriptors:
            key = identity(descriptor["labels"])
            clock_key, epoch_key = identity(descriptor["clock_labels"]), identity(descriptor["epoch_labels"])
            expected_clocks.add(clock_key)
            expected_epochs.add(epoch_key)
            values = data[role].get(key, {})
            source_times, source_epochs = clocks.get(clock_key, {}), epochs.get(epoch_key, {})
            for slot in slots:
                value, source, epoch = values.get(slot), source_times.get(slot), source_epochs.get(slot)
                if not all(x is not None and math.isfinite(x) for x in (value, source, epoch)):
                    reasons[slot].add("NAR-02:missing_nonfinite:" + role)
                    continue
                grid = slot / 1000
                if not 0 <= grid - source <= policy["maximum_source_age_seconds"] or source < registration["support_start"]:
                    reasons[slot].add("NAR-02:source_age:" + role)
                if epoch < 0 or epoch > source:
                    reasons[slot].add("NAR-07:invalid_epoch:" + role)
                if descriptor["type"] in {"cumulative_counter", "histogram_bucket", "delta_counter"} and value < 0:
                    reasons[slot].add("NAR-08a:negative_counter:" + role)
                if role == "pipeline_up" and value != 1 or role in {"pipeline_refuse", "pipeline_export_failures"} and value != 0:
                    reasons[slot].add("NAR-06:pipeline_unhealthy:" + role)
                if role.endswith("sample_timestamp") or role == "resource_clock":
                    if not 0 <= grid - value <= policy["maximum_source_age_seconds"] or value != source:
                        reasons[slot].add("NAR-02:original_clock_mismatch:" + role)
                previous = slot - 60000
                if previous not in slots:
                    if descriptor["type"] in {"cumulative_counter", "histogram_bucket"}:
                        reasons[slot].add("NAR-07:initial_counter_support:" + role)
                    continue
                old_value, old_source, old_epoch = values.get(previous), source_times.get(previous), source_epochs.get(previous)
                if not all(x is not None and math.isfinite(x) for x in (old_value, old_source, old_epoch)):
                    reasons[slot].add("NAR-07:missing_predecessor:" + role)
                    continue
                if not policy["minimum_source_gap_seconds"] <= source - old_source <= policy["maximum_source_gap_seconds"]:
                    reasons[slot].add("NAR-02:source_gap:" + role)
                if epoch != old_epoch:
                    reasons[slot].add("NAR-07:epoch_changed:" + role)
                if descriptor["type"] in {"cumulative_counter", "histogram_bucket"} and value < old_value:
                    reasons[slot].add("NAR-07:counter_reset:" + role)
    if set(clocks) != expected_clocks or set(epochs) != expected_epochs:
        for slot in slots:
            reasons[slot].add("NAR-06:clock_epoch_inventory")
    counts, buckets = data["count"], data["buckets"]
    grouped = defaultdict(dict)
    for labels, row in buckets.items():
        base = dict(labels)
        try:
            bound = float(base.pop("le"))
        except (KeyError, ValueError):
            for slot in slots:
                reasons[slot].add("NAR-04:invalid_bucket_bound")
            continue
        base.pop("__name__", None)
        if math.isnan(bound) or bound <= 0 or bound in grouped[identity(base)]:
            for slot in slots:
                reasons[slot].add("NAR-04:ambiguous_bucket_bound")
        grouped[identity(base)][bound] = (labels, row)
    descriptors = {role: {identity(x["labels"]): x for x in values} for role, values in inventory.items()}
    for labels, row in counts.items():
        base = dict(labels)
        base.pop("__name__", None)
        histogram = grouped.get(identity(base), {})
        for slot in slots:
            count = row.get(slot)
            ordered = [(bound, value.get(slot)) for bound, (_, value) in sorted(histogram.items())]
            if not ordered or not all(value is not None and math.isfinite(value) for _, value in ordered) or count is None or not math.isfinite(count):
                reasons[slot].add("NAR-04:missing_raw_histogram")
                continue
            if math.inf not in histogram or not math.isclose(histogram[math.inf][1][slot], count, rel_tol=1e-9, abs_tol=1e-7):
                reasons[slot].add("NAR-04:raw_inf_count_mismatch")
            if any(y < x for (_, x), (_, y) in pairwise(ordered)):
                reasons[slot].add("NAR-04:raw_bucket_nonmonotonic")
            counter_descriptor = descriptors["count"].get(labels)
            if counter_descriptor is None:
                continue
            counter_clock = clocks.get(identity(counter_descriptor["clock_labels"]), {}).get(slot)
            counter_epoch = epochs.get(identity(counter_descriptor["epoch_labels"]), {}).get(slot)
            for bucket_labels, _ in histogram.values():
                bucket_descriptor = descriptors["buckets"].get(bucket_labels)
                if bucket_descriptor is None:
                    continue
                if clocks.get(identity(bucket_descriptor["clock_labels"]), {}).get(slot) != counter_clock or epochs.get(identity(bucket_descriptor["epoch_labels"]), {}).get(slot) != counter_epoch:
                    reasons[slot].add("NAR-04:count_bucket_clock_epoch_mismatch")
    # Propagate the raw transform's diagnostics before rolling qualification.
    # Metadata invariants alone cannot detect a null quantile/zero-traffic bin
    # that min_periods would otherwise omit while retaining partial statistics.
    typed = {"mode": "configured_metric_filtering_absence",
             "profile_sha256": b.digest(registration["source_contract"]["pipeline_drop"])}
    try:
        _, transformed = build_features(registration, items, typed_evidence=typed)
        for _, row in transformed["raw"].iterrows():
            slot = round(row["timestamp"] * 1000)
            invalid = [signal for signal in t.required_signals(row["entity"]) if not math.isfinite(row[signal])]
            if invalid:
                warm = slot in slots[:2]
                reasons[slot].add("NAR-05:initial_raw_support" if warm else "NAR-05:raw_invalid:" + row["entity"])
    except (ValueError, TypeError, KeyError, OverflowError):
        for slot in slots:
            reasons[slot].add("NAR-08a:transform_unavailable")
    raw = {slot: sorted(reasons[slot]) for slot in slots}
    qualified, support_reasons = {}, {}
    for slot in slots:
        history = [x for x in slots if slot - 360000 <= x <= slot]
        # Six raw bins plus their earliest counter predecessor are required.
        inherited = sorted({reason for x in history for reason in raw[x]})
        if len(history) != 7:
            inherited.append("NAR-05:insufficient_raw_support")
        for clock_key in expected_clocks:
            values = clocks.get(clock_key, {})
            earliest = values.get(history[0])
            if earliest is None or not math.isfinite(earliest) or slot / 1000 - earliest > policy["maximum_rolling_support_seconds"]:
                inherited.append("NAR-05:rolling_source_support")
                break
        support_reasons[slot] = sorted(set(inherited))
        qualified[slot] = not support_reasons[slot]
    invalid_data = any(not reason.startswith("NAR-07:initial_counter_support:") and reason != "NAR-05:initial_raw_support"
                       for values in raw.values() for reason in values)
    return {"schema": "lab-domain-quality-verdict/1", "provenance": "synthetic_fixture",
            "registration_sha256": b.digest(registration), "policy_sha256": b.digest(policy),
            "raw_reasons": raw, "support_reasons": support_reasons, "qualified": qualified, "residual_limitation": RESIDUAL_LIMITATION,
            "independent_failure_cause": "not_established", "data_valid": not invalid_data, "fit_certified": False}


def qualify_features(frame, verdict):
    """Add eligibility without modifying pinned features, masks or thresholds."""
    result = frame.copy()
    result["data_quality_eligible"] = [bool(verdict["qualified"].get(round(stamp * 1000), False)) and bool(retained) for stamp, retained in zip(result["timestamp"], result["retained_features_qualified"])]
    result["data_quality_label"] = ["ELIGIBLE_DEMO_ONLY" if x else "UNKNOWN" for x in result["data_quality_eligible"]]
    result["data_quality_reasons"] = [verdict["support_reasons"].get(round(stamp * 1000), ["unregistered_slot"]) for stamp in result["timestamp"]]
    return result
