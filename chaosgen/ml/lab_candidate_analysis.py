"""Analyze integration for a numeric capture and the selected frozen candidate.

This path consumes saved aggregate responses, never historical feature/test
partitions. Transport authorization belongs to the capture producer. Strict
certification/fixture routes remain unchanged.
"""

import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from chaosgen.ingestion.lab_domain_bundle import validate_matrix, PROTECTED
from chaosgen.ingestion.lab_domain_source import validate_core
from chaosgen.ml.lab_domain_candidate import load_candidate, score_frame
from chaosgen.ml.lab_domain_window import build_features
from chaosgen.schemas.scenarios import AdvisorReport, AnomalyCluster, AnomalySeverity, AnomalySummary
from chaosgen.schemas.telemetry import TelemetryQualityEnvelope


def analyze_capture(request, *, progress_cb=None):
    """Run the real source-elapsed transform and inference, without refitting.

    Advisor remains a separate step so that model/data quality can be reviewed
    before any provider receives aggregates. Nothing is staged or executed.
    """
    from chaosgen.gui.analysis_pipeline import AnalysisResult

    if request.source != "export" or not request.export_path or not request.model_path:
        raise ValueError("Candidate requires explicit manifest and numeric capture export")
    if request.generate_scenarios:
        raise ValueError("Analyze candidate first with generate_scenarios=false; Advisor is separate")
    with Path(request.export_path).open("rb") as stream:
        payload = stream.read(128 * 2**20 + 1)
    if len(payload) > 128 * 2**20:
        raise ValueError("Candidate capture exceeds byte budget")
    capture = json.loads(payload)
    if capture["schema"] != "lab-candidate-numeric-capture/1":
        raise ValueError("Numeric candidate capture schema required")
    registration, items = capture["registration"], capture["items"]
    validate_core(registration["source_proof"])
    # Each matrix is numeric and bounded; strings/raw log streams are rejected.
    for item in items:
        validate_matrix(item["response"], item["request"])
    if progress_cb:
        progress_cb("Building source-elapsed candidate features…")
    frame, diagnostics = build_features(registration, items)
    start, end = capture["analysis_start"], capture["analysis_end"]
    if not registration["support_start"] <= start < end <= registration["support_end"]:
        raise ValueError("Analysis window outside captured support")
    frame = frame[(frame.timestamp >= start) & (frame.timestamp < end)].copy()
    if frame.empty:
        raise ValueError("No candidate evaluation rows")
    candidate = load_candidate(request.model_path, request.candidate_manifest_sha256)
    scores = score_frame(frame, candidate)
    clusters, summaries = [], []
    for entity, rows in scores[scores.status == "ANOMALOUS"].groupby("entity", sort=True):
        cluster_id = len(clusters)
        stamps = rows.timestamp.astype(float).tolist()
        clusters.append(AnomalyCluster(
            cluster_id=cluster_id, severity=AnomalySeverity.MEDIUM,
            affected_services=[entity], dominant_features=[], sample_count=len(rows),
            sample_timestamps=stamps))
        # Frozen scores are not z-scores, so never put them in top_features.
        # Supply measured score/count evidence explicitly, without a cause claim.
        summaries.append(AnomalySummary(
            service_name=entity, top_features=[], severity=0.5,
            time_window=f"{datetime.fromtimestamp(min(stamps), timezone.utc).isoformat()} / "
                        f"{datetime.fromtimestamp(max(stamps), timezone.utc).isoformat()}",
            source_cluster_id=cluster_id,
            error_pattern=f"Model indications at {len(rows)} sampled timestamps; "
                          f"score range {rows.score.min():.9g}..{rows.score.max():.9g}; "
                          f"frozen threshold {rows.threshold.iloc[0]:.9g}. "
                          "Severity is a display label, not calibrated incident impact. "
                          "Cause and continuous incident duration are not established."))
    counts = scores.groupby(["entity", "status"]).size()
    details = {"manifest_sha256": candidate["manifest_sha256"],
               "model_hashes": candidate["model_hashes"], "refit": False,
               "counts": [{"entity": entity, "status": status, "rows": int(n)}
                          for (entity, status), n in counts.items()],
               "unknown_entities": sorted(scores.loc[scores.status == "UNKNOWN", "entity"].unique().tolist()),
               "holdout_overlap": any(min(q["request"]["support_start"] for q in items) < b
                                      and a < end for a, b in PROTECTED),
               "source_binding_verified": False,
               "source_elapsed": True, "complete_http_slots": diagnostics["complete_http_slots"],
               "owner_gap_slots": diagnostics["owner_gap_slots"]}
    scoreable = int((scores.status != "UNKNOWN").sum())
    quality = TelemetryQualityEnvelope(
        passed=scoreable / len(scores) >= 0.8,
        reason="frozen candidate coverage >= 80%" if scoreable / len(scores) >= 0.8 else "insufficient scoreable rows",
        coverage_ratio=scoreable / len(scores), causal_passed=False,
        causal_reasons=["Aggregate capture does not independently authenticate source"])
    result = AnalysisResult(
        source_label=capture["source_label"], metric_series=sum(
            len(item["response"]["data"]["result"]) for item in items),
        total_samples=sum(len(series["values"]) for item in items
                          for series in item["response"]["data"]["result"]),
        log_streams=0, feature_rows=len(frame), lookback_hours=(end - start) / 3600,
        window_start=datetime.fromtimestamp(start, timezone.utc),
        window_end=datetime.fromtimestamp(end, timezone.utc), clusters=clusters,
        summaries=summaries, report=AdvisorReport(anomalies_found=len(clusters),
            clusters=clusters, summaries=summaries), telemetry_quality=quality,
        model_requested=request.model_path, model_effective=request.model_path,
        model_fallback_reason=None, candidate_details=details)
    return result
