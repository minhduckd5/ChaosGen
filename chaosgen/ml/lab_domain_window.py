"""New-window raw adapter, reusing v2 arithmetic without historical I/O or fitting."""

import math
from collections import defaultdict
from bisect import bisect_left, bisect_right

import numpy as np
import pandas as pd

from chaosgen.ml import lab_domain_transform as t


def points(items, role):
    """Combine chunks while preserving label identity and rejecting conflicts."""
    rows = defaultdict(dict)
    for item in items:
        if item["request"]["role"] != role:
            continue
        for series in item["response"]["data"]["result"]:
            labels = tuple(sorted(series["metric"].items()))
            for stamp, value in series["values"]:
                key, number = round(stamp * 1000), float(value)
                if key in rows[labels] and rows[labels][key] != number:
                    raise ValueError("Conflicting source chunk")
                rows[labels][key] = number
    return rows


def quality_evidence(registration, items, slots, *, typed_evidence=None):
    """Window-specific pipeline and pod->RS->Deployment evidence, never old flags."""
    proof = registration["source_proof"]
    owners = proof["ownership"]
    complete, valid_owners, desired, ready = {}, {}, {}, {}
    pipeline = {
        role: points(items, role)
        for role in (
            "pipeline_up",
            "pipeline_drop",
            "pipeline_refuse",
            "pipeline_export_failures",
        )
    }
    # MODIFIED: a validated v2 configuration absence role is a typed condition;
    # no numeric zero is synthesized for the omitted query.
    typed = registration.get("source_contract") is not None
    if typed:
        from chaosgen.ingestion.lab_domain_contract import validate_profile
        from chaosgen.ingestion.lab_domain_bundle import digest

        profile = validate_profile(registration)
        if not isinstance(typed_evidence, dict) or typed_evidence.get("profile_sha256") != digest(profile) or typed_evidence.get("mode") != "configured_metric_filtering_absence":
            raise ValueError("Validated typed pipeline evidence required for features")
        pipeline.pop("pipeline_drop")
    pod_ids, pod_owners, rs_owners = (
        points(items, "pod_identity"),
        points(items, "pod_owner"),
        points(items, "replicaset_owner"),
    )
    replicas, readiness = (
        points(items, "desired_replicas"),
        points(items, "baseline_workload_ready"),
    )
    for slot in slots:
        values = {
            role: [row.get(slot) for row in data.values()]
            for role, data in pipeline.items()
        }
        complete[slot] = proof["native_http_unsampled"] is True and all(
            seq
            and all(
                v is not None
                and math.isfinite(v)
                and v == (1 if role == "pipeline_up" else 0)
                for v in seq
            )
            for role, seq in values.items()
        )
        valid_owners[slot] = {}
        for pod, owner in owners.items():
            binding = owner["binding"]
            uid, rs, entity = (
                binding["pod_uid"],
                binding["replicaset"],
                owner["deployment"],
            )

            def matching(data, slot=slot, **wanted):
                return [
                    v[slot]
                    for labels, v in data.items()
                    if slot in v
                    and all(dict(labels).get(k) == x for k, x in wanted.items())
                ]

            checks = (
                matching(pod_ids, namespace=proof["namespace"], pod=pod, uid=uid),
                matching(
                    pod_owners,
                    namespace=proof["namespace"],
                    pod=pod,
                    uid=uid,
                    owner_name=rs,
                    owner_kind="ReplicaSet",
                ),
                matching(
                    rs_owners,
                    namespace=proof["namespace"],
                    replicaset=rs,
                    owner_name=entity,
                    owner_kind="Deployment",
                ),
            )
            # Unknown/extra pod UID or competing owner at this slot invalidates the join.
            all_ids = matching(pod_ids, namespace=proof["namespace"], pod=pod)
            all_owners = matching(
                pod_owners, namespace=proof["namespace"], pod=pod, uid=uid
            )
            all_rs = matching(rs_owners, namespace=proof["namespace"], replicaset=rs)
            if not all(seq == [1.0] for seq in (*checks, all_ids, all_owners, all_rs)):
                continue
            valid_owners[slot][pod] = owner
            r = matching(readiness, namespace=proof["namespace"], pod=pod, uid=uid)
            if len(r) == 1 and r[0] in (0, 1):
                ready.setdefault((slot, entity), {})[pod] = r[0]
            d = matching(replicas, namespace=proof["namespace"], deployment=entity)
            if len(d) == 1 and math.isfinite(d[0]) and d[0] > 0 and d[0].is_integer():
                desired[slot, entity] = d[0]
    return complete, valid_owners, desired, ready


def build_features(registration, items, *, typed_evidence=None, demo_http_consistency=False):
    """Return features plus diagnostic masks; healthy/fault labels are never inferred."""
    proof = registration["source_proof"]
    ownership = proof["ownership"]
    meta = proof["identity_metadata"]
    entities = sorted(meta)
    if "loadgenerator" in entities:
        raise ValueError("Loadgenerator cannot be a scored entity")
    for entity in entities:
        members = [o for o in ownership.values() if o["deployment"] == entity]
        if not members or any(
            o["binding"]["deployment_uid"] != meta[entity]["entity_uid"]
            for o in members
        ):
            raise ValueError("Deployment UID proof mismatch")
        if meta[entity]["source_fingerprint"] != registration["source_fingerprint"]:
            raise ValueError("Feature source binding mismatch")
    starts = defaultdict(list)
    for item in items:
        starts[item["request"]["role"]].append(item["request"]["start"])
    lower = max(min(values) for values in starts.values())
    upper = registration["support_end"]
    if lower >= upper:
        raise ValueError("No common registered observation grid")
    segment = {
        "id": registration["window_id"],
        "start": lower,
        "end": upper,
        "duration_seconds": upper - lower,
    }
    sid = segment["id"]
    slots = {round((lower + i * 60) * 1000) for i in range(round((upper - lower) / 60))}
    ordered_slots = sorted(slots)

    def history_between(start, end):
        return ordered_slots[bisect_left(ordered_slots, start):bisect_right(ordered_slots, end)]
    complete, owner_slots, desired, ready = quality_evidence(registration, items, slots, typed_evidence=typed_evidence)
    numeric, clocks, http_refs = [], [], []
    for item in items:
        role = item["request"]["role"]
        ref = {"request": {"query_id": role, "segment_id": sid}}
        if role in ("capacity_raw", "log_volume", "log_error_rate"):
            numeric.append((ref, item))
        if role in ("resource_raw", "resource_clock"):
            clocks.append(
                (
                    {
                        "segment": sid,
                        "kind": "raw" if role == "resource_raw" else "clock",
                    },
                    item,
                )
            )
        if role in (
            "count",
            "count_sample_timestamp",
            "buckets",
            "bucket_sample_timestamp",
        ):
            http_refs.append(({"segment_id": sid, "query_id": role}, item))
    # Supply empty segments when no logs exist; no artificial log zero is created.
    normalized = t.normalize_responses(numeric, ownership)
    log_frame = normalized.get(
        sid,
        pd.DataFrame(
            columns=["entity", "metric", "timestamp", "runtime_identity", "value"]
        ),
    )
    capacities = t.capacities(numeric, ownership)
    independent_complete = complete.copy()
    if demo_http_consistency:
        # Demo-only eligibility: use the existing counter/clock/bucket arithmetic.
        # This detects gaps/mismatches, but cannot detect loss shared by all counters.
        provisional = t.http_observations(
            http_refs, [segment], proof["http_source"], dict.fromkeys(slots, True))
        identities = {role: {t.identity(dict(labels)) for labels in points(items, role)} for role in (
            "count", "count_sample_timestamp", "buckets", "bucket_sample_timestamp")}
        without_bound = {tuple((k, v) for k, v in labels if k != "le")
                         for labels in identities["buckets"]}
        matched = (identities["count"] == identities["count_sample_timestamp"] == without_bound
                   and identities["buckets"] == identities["bucket_sample_timestamp"])
        complete = {slot: matched and not provisional.get((sid, slot), {}).get(
            "missing_reasons", ["missing_slot"]) for slot in slots}
    http = t.http_observations(http_refs, [segment], proof["http_source"], complete)
    resource, expected = t.resource_observations(clocks, {sid: segment}, ownership)
    pooled = t.pooled_segment(
        log_frame, segment, entities, capacities, ready, ownership, http
    )
    frames, raw_frames = [], []
    for entity in entities:
        base = pooled[entity].assign(
            timestamp=pooled[entity].index,
            entity=entity,
            segment_id=sid,
            split="evaluation",
            candidate=True,
            **meta[entity],
        )
        base, support = t.correct_resource_frame(
            base, sid, entity, resource, expected, capacities
        )
        for stamp in base.index:
            slot = round(stamp * 1000)
            members = {p for p, o in ownership.items() if o["deployment"] == entity}
            owned = members.issubset(owner_slots.get(slot, {}))
            if not owned:
                base.loc[stamp, list(t.SIGNALS)] = np.nan
                support.loc[stamp] = np.nan
                continue
            denominator = desired.get((slot, entity))
            r = ready.get((slot, entity), {})
            base.loc[stamp, "availability"] = (
                sum(r.values()) / denominator
                if denominator and set(r) == members and len(members) == denominator
                else np.nan
            )
            # Do not let a rolling window reuse resource predecessors through an ownership gap.
            for signal in support:
                earliest = support.loc[stamp, signal]
                relevant = history_between(earliest * 1000, slot) if math.isfinite(earliest) else []
                if relevant and not all(
                    members.issubset(owner_slots.get(s, {})) for s in relevant
                ):
                    base.loc[stamp, signal] = np.nan
                    support.loc[stamp, signal] = np.nan
            if entity == "frontend" and complete.get(slot) is not True:
                base.loc[stamp, ["latency", "errors", "request_rate"]] = np.nan
        raw_frames.append(base.reset_index(drop=True))
        feature = t.segment_features(
            base, support, lower, evaluation_context=registration["context"]
        )
        # An unknown ownership interval cannot become a rolling healthy history.
        for index, row in feature.iterrows():
            slot = round(row.timestamp * 1000)
            history = history_between(slot - 360000, slot)
            members = {p for p, o in ownership.items() if o["deployment"] == entity}
            if not all(members.issubset(owner_slots.get(s, {})) for s in history):
                feature.loc[index, t.VALUE_COLUMNS] = np.nan
                feature.loc[index, [c + "__missing" for c in t.VALUE_COLUMNS]] = 1.0
                feature.loc[index, "retained_features_qualified"] = False
            if entity == "frontend" and not all(
                complete.get(s) is True for s in history
            ):
                for signal in ("latency", "errors", "request_rate"):
                    for stat in ("mean", "std", "roc", "p95"):
                        column = signal + "__" + stat
                        feature.loc[index, column] = np.nan
                        feature.loc[index, column + "__missing"] = 1.0
                feature.loc[index, "retained_features_qualified"] = False
        frames.append(feature)
    frame = pd.concat(frames, ignore_index=True)
    return frame, {
        "context": registration["context"],
        "fit_certified": False,
        "complete_http_slots": sum(independent_complete.values()),
        "http_eligible_slots": sum(complete.values()),
        "http_eligibility_policy": "demo_counter_bucket_consistency" if demo_http_consistency else "independent_pipeline_evidence",
        "http_coloss_excluded": False,
        "slots": len(slots),
        "owner_gap_slots": sum(len(o) != len(ownership) for o in owner_slots.values()),
        "raw": pd.concat(raw_frames, ignore_index=True),
    }
