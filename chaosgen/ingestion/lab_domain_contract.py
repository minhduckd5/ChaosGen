"""Shared typed pipeline-drop contract; fixture implementation, no live proof."""

from __future__ import annotations

import re

from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ingestion import lab_domain_observer as o
from chaosgen.ingestion import lab_domain_source as s

DEFINITION = "e5d148837e053fc6e7d5b938093d48fe79d476f8cfdab76c87ef253fc6266752"
ACCEPTANCE = "db201c4b99361c92a4bf6b5f474c9f5fa295ea176adde9be75d93c9d14be249c"
SOURCE_REVIEW = "ffaf4dc3b2d092ef94aa513bd29ea657a221ba73b309d36d7f9506fcc600f448"
FIELDS = {
    "schema", "mode", "status", "provenance", "definition_sha256",
    "owner_acceptance_sha256", "source_review_sha256", "official_revisions",
    "collector_version", "collector_image_digest", "effective_config_sha256",
    "pipeline_identity", "processors", "resolution_coverage", "approval",
    "temporal_scope",
}


def validate_profile(registration, *, now=None):
    contract = registration.get("source_contract")
    o.closed(contract, {"schema", "pipeline_drop", "quality_policy"})
    if contract["schema"] != "lab-domain-source-contract/2":
        raise ValueError("Explicit typed source contract version required")
    profile = o.closed(contract["pipeline_drop"], FIELDS)
    # A fixture assertion cannot authenticate a real signature/configuration.
    # There is deliberately no live admission escape in this offline revision.
    if registration["context"] != "fixture" or profile["provenance"] != "synthetic_fixture":
        raise PermissionError("Typed live source proof adapter is not implemented")
    if (profile["schema"] != "lab-domain-pipeline-drop/2"
            or profile["mode"] != "configured_metric_filtering_absence"
            or profile["status"] != "verified"
            or profile["definition_sha256"] != DEFINITION
            or profile["owner_acceptance_sha256"] != ACCEPTANCE
            or profile["source_review_sha256"] != SOURCE_REVIEW
            or profile["official_revisions"] != {"contrib": "v0.111.0", "core": "v0.111.0"}
            or profile["collector_version"] != "0.111.0"
            or profile["temporal_scope"] != "before_after_only"):
        raise ValueError("Reviewed narrow pipeline contract binding required")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", profile["collector_image_digest"]):
        raise ValueError("Exact collector image digest required")
    s.sha256(profile["effective_config_sha256"])
    expected = {
        "signal": "metrics", "receiver": "otlp",
        "source_fingerprint": registration["source_fingerprint"],
        "labels": registration["source_proof"]["pipeline_labels"],
    }
    if profile["pipeline_identity"] != expected:
        raise ValueError("Metric pipeline identity mismatch")
    processors = profile["processors"]
    if not isinstance(processors, list) or len(processors) != 3:
        raise ValueError("Exact ordered processor inventory required")
    for processor, kind in zip(processors, ("memory_limiter", "resource", "batch")):
        o.closed(processor, {"id", "type", "version"})
        s.bounded_name(processor["id"])
        if processor["type"] != kind or processor["version"] != "0.111.0" or processor["id"] != kind:
            raise ValueError("Processor ordering/type/version drift")
    if profile["resolution_coverage"] != {"effective_configuration": True, "includes": True, "environment_resolution": True}:
        raise ValueError("Effective configuration resolution is unproven")
    approval = o.closed(profile["approval"], {"provenance", "owner_confirmed", "reference_sha256", "approved_at", "expires_at"})
    s.sha256(approval["reference_sha256"])
    approved, expiry = s.timestamp(approval["approved_at"]), s.timestamp(approval["expires_at"])
    if (approval["provenance"] != "synthetic_fixture" or approval["owner_confirmed"] is not True
            or approved >= registration["support_start"] or expiry < registration["support_end"]
            or expiry <= approved or (now is not None and not approved <= s.timestamp(now) <= expiry)):
        raise PermissionError("Missing, expired or backdated typed fixture approval")
    return profile


def validate_observer(registration, observation, result, *, phase, now):
    profile = validate_profile(registration, now=now)
    o.verify_result(result)
    s.validate_observation(
        observation, registration, phase=phase, run_id=observation["run_id"],
        challenge=observation["challenge"], earliest=registration["approved_at"], latest=now,
    )
    if result["observation"] != observation or result["bindings"]["registration"] != b.digest(registration):
        raise ValueError("Typed evidence observer/envelope binding mismatch")
    if observation["phase"] != phase:
        raise ValueError("Typed evidence phase mismatch")
    vm = [receipt["projection"] for receipt in result["receipts"] if receipt["request"].get("reader") == "named-container-metadata/1"]
    if not vm or any(value["image_digest"] != profile["collector_image_digest"] or value["configuration_sha256"] != profile["effective_config_sha256"] for value in vm):
        raise ValueError("Observed collector image/effective configuration drift")
    if profile["effective_config_sha256"] not in {x["sha256"] for x in observation["configuration_evidence"]}:
        raise ValueError("Effective configuration review reference missing")
    return profile


def validate_pair(registration, before, after, before_result, after_result, *, now):
    validate_observer(registration, before, before_result, phase="before", now=now)
    profile = validate_observer(registration, after, after_result, phase="after", now=now)
    if after_result["previous_result_sha256"] != b.digest(before_result):
        raise ValueError("Independent typed before/after ancestry required")
    if (after["captured_at"] <= before["captured_at"]
            or after["run_id"] != before["run_id"] or after["challenge"] != before["challenge"]
            or before["configuration_evidence"] != after["configuration_evidence"]
            or {x["sha256"] for x in before["observations"]} & {x["sha256"] for x in after["observations"]}):
        raise ValueError("Copied or drifting typed observation")
    return {"mode": profile["mode"], "profile_sha256": b.digest(profile),
            "before_sha256": b.digest(before_result), "after_sha256": b.digest(after_result),
            "temporal_scope": profile["temporal_scope"], "end_to_end_loss_free": False}
