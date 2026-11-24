"""Adapt server-owned frozen scores to the Advisor without live discovery."""
from datetime import datetime, timezone

from chaosgen.advisor.pipeline import run_advisor_pipeline
from chaosgen.config.llm_resolve import resolve_llm_model, resolve_llm_provider
from chaosgen.config.settings import load_settings
from chaosgen.schemas.faults import TargetSpec, TargetType
from chaosgen.schemas.scenarios import AnomalyCluster, AnomalySeverity, AnomalySummary


class FrozenReviewRefusal(ValueError):
    pass


def generate_review_drafts(result):
    primary = "pooled_median_iqr"
    inputs = result.frozen_advisor_evidence
    if not inputs:
        raise FrozenReviewRefusal("This Review has no scored primary flags for scenario generation.")

    settings = load_settings().model_copy(deep=True)
    provider, _ = resolve_llm_provider(None, settings=settings)
    settings.llm_model = resolve_llm_model(None, settings=settings)
    settings.llm_provider = provider
    # Draft generation must not change the Advisor's incident history.
    settings.history.enabled = False
    clusters, summaries, targets = [], [], {}
    for cluster_id, (service, evidence) in enumerate(sorted(inputs.items())):
        namespace = evidence["namespace"]
        if namespace != settings.inject.default_namespace or namespace in settings.safety.blocked_namespaces:
            raise FrozenReviewRefusal("The frozen evidence namespace is outside the Advisor target scope.")
        flagged = [row for row in result.candidate_details["scores"]
                   if row["service"] == service and row["status"] == "SCOREABLE"
                   and row["detectors"][primary]["flagged"] is True]
        stamps = sorted(row["bin_start"] for row in flagged)
        values = [row["detectors"][primary]["score"] for row in flagged]
        threshold = evidence["threshold"]
        if not stamps or threshold <= 0:
            raise FrozenReviewRefusal("This Review lacks usable primary detector evidence.")

        # Score-to-threshold ratio is a routing proxy, not calibrated service impact.
        ratio = max(values) / threshold
        band, severity = (
            (AnomalySeverity.HIGH, 0.75) if ratio >= 2 else
            (AnomalySeverity.MEDIUM, 0.5) if ratio >= 1.5 else (AnomalySeverity.LOW, 0.25)
        )
        clusters.append(AnomalyCluster(
            cluster_id=cluster_id, severity=band, affected_services=[service],
            dominant_features=[], sample_count=len(stamps), sample_timestamps=stamps,
        ))
        start, end = (datetime.fromtimestamp(t, timezone.utc).isoformat() for t in (stamps[0], stamps[-1]))
        summaries.append(AnomalySummary(
            service_name=service, top_features=[], severity=severity,
            time_window=f"{start} to {end} (first and last flagged minutes)",
            source_cluster_id=cluster_id,
            evidence={"model": {
                "detector": primary, "raw_flagged_rows": len(stamps), "score_min": min(values),
                "score_max": max(values), "threshold": threshold, "cause_established": False,
                "continuous_incident_duration_established": False,
                "severity_basis": "peak score-to-threshold ratio; no impact calibration",
            }, **evidence["peak_features"]},
        ))
        targets[service] = TargetSpec(type=TargetType.SERVICE, name=service, namespace=namespace)

    return run_advisor_pipeline(
        clusters, summaries, settings=settings, lookback_hours=result.lookback_hours,
        skip_gatekeeper=False, generate_chaos=True, write_manifests=False,
        # Grounded proposals carry confidence 0.5. They can only become blocked drafts here.
        confidence_threshold=min(settings.advisor.confidence_threshold, 0.5),
        available_targets=targets, review_drafts=True,
    )
