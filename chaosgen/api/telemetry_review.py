"""Serialize GUI AnalysisResult into a JSON-safe review payload for the web SPA."""

from __future__ import annotations

from typing import Any

import pandas as pd

from chaosgen.analysis.advisor_presenter import gatekeeper_rows, gatekeeper_summary
from chaosgen.analysis.pipeline import AnalysisResult
from chaosgen.schemas.scenarios import AdvisorReport


def _feature_pairs(pairs: list[Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in pairs or []:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            out.append({"name": str(item[0]), "z": float(item[1])})
        else:
            out.append({"name": str(item), "z": 0.0})
    return out


def _timeline_points(df: pd.DataFrame | None, *, max_points: int = 1500) -> list[dict[str, Any]]:
    if df is None or getattr(df, "empty", True):
        return []
    work = df
    if len(work) > max_points:
        step = max(1, len(work) // max_points)
        work = work.iloc[::step]
    points: list[dict[str, Any]] = []
    for ts, row in work.iterrows():
        try:
            t = pd.Timestamp(ts)
            if t.tzinfo is None:
                iso = t.isoformat() + "Z"
            else:
                iso = t.tz_convert("UTC").isoformat().replace("+00:00", "Z")
        except Exception:
            iso = str(ts)
        cluster = int(row.get("anomaly_cluster", -1))
        points.append(
            {
                "t": iso,
                "score": float(row.get("score", 0.0)),
                "cluster": cluster,
                "anomalous": cluster != -1,
            }
        )
    return points


def _summaries(report: AdvisorReport) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for s in report.summaries or []:
        rows.append(
            {
                "service_name": s.service_name,
                "severity": float(s.severity),
                "time_window": s.time_window,
                "source_cluster_id": int(s.source_cluster_id),
                "error_pattern": s.error_pattern,
                "evidence": s.evidence,
                "top_features": _feature_pairs(list(s.top_features or [])),
            }
        )
    return rows


def _clusters(report: AdvisorReport) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for c in report.clusters or []:
        rows.append(
            {
                "cluster_id": int(c.cluster_id),
                "severity": c.severity.value if hasattr(c.severity, "value") else str(c.severity),
                "affected_services": list(c.affected_services or []),
                "sample_count": int(c.sample_count),
                "dominant_features": _feature_pairs(list(c.dominant_features or [])),
            }
        )
    return rows


def _descriptions(report: AdvisorReport) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for d in report.descriptions or []:
        rows.append(
            {
                "title": d.title,
                "root_cause_hypothesis": d.root_cause_hypothesis,
                "repro_steps": list(d.repro_steps or []),
                "blast_radius_estimate": d.blast_radius_estimate,
                "suggested_fault_type": (
                    d.suggested_fault_type.value
                    if hasattr(d.suggested_fault_type, "value")
                    else str(d.suggested_fault_type)
                ),
                "confidence": float(d.confidence),
                "source_incident_id": int(d.source_incident_id),
                "knowledge_state": (
                    d.knowledge_state.value
                    if hasattr(d.knowledge_state, "value")
                    else str(d.knowledge_state)
                ),
                "fallback": bool((d.metadata or {}).get("describe_fallback")),
                "failure_reason": (d.metadata or {}).get("failure_reason"),
            }
        )
    return rows


def _scenarios(report: AdvisorReport) -> list[dict[str, Any]]:
    from chaosgen.schemas.faults import scenario_content_id
    rows: list[dict[str, Any]] = []
    exps = report.generated_experiments or []
    for i, exp in enumerate(exps):
        sci = report.sci_scores[i] if i < len(report.sci_scores or []) else None
        hyp = report.hypotheses[i] if i < len(report.hypotheses or []) else None
        target = getattr(exp, "target", None)
        target_name = None
        namespace = None
        if target is not None:
            target_name = getattr(target, "name", None)
            namespace = getattr(target, "namespace", None)
            if target_name is None:
                target_name = str(target)
        faults = getattr(exp, "faults", None) or []
        fault_types: list[str] = []
        for f in faults:
            ft = getattr(f, "fault_type", None) or getattr(f, "type", None)
            if ft is None:
                continue
            fault_types.append(ft.value if hasattr(ft, "value") else str(ft))
        rows.append(
            {
                "index": i,
                "scenario_id": scenario_content_id(exp),
                "name": exp.name,
                "target": target_name,
                "namespace": namespace,
                "fault_types": fault_types,
                "sci": float(sci.weighted_score) if sci is not None else None,
                "confidence": float(hyp.confidence) if hyp is not None else None,
                "hypothesis": getattr(hyp, "rationale", None) if hyp is not None else None,
                "cluster_id": getattr(hyp, "source_cluster_id", None) if hyp is not None else None,
            }
        )
    return rows


def _compile_results(report: AdvisorReport) -> list[dict[str, Any]]:
    return [result.model_dump(mode="json") for result in report.compile_results or []]


def build_review_payload(result: AnalysisResult) -> dict[str, Any]:
    """Legacy Step 3 review surface for the web Telemetry tab."""
    # MODIFIED: Keep the review adapter tolerant of older pipeline result
    # doubles and persisted reports while new provenance fields roll out.
    report = getattr(result, "report", None) or AdvisorReport(anomalies_found=0)
    window_start_value = getattr(result, "window_start", None)
    window_end_value = getattr(result, "window_end", None)
    window_start = window_start_value.isoformat() if window_start_value else None
    window_end = window_end_value.isoformat() if window_end_value else None
    quality = getattr(result, "telemetry_quality", None)
    quality_payload = quality.model_dump(mode="json") if quality is not None else {}
    metric_series = int(getattr(result, "metric_series", 0) or 0)
    feature_rows = int(getattr(result, "feature_rows", 0) or 0)
    total_samples = int(getattr(result, "total_samples", 0) or 0)
    log_streams = int(getattr(result, "log_streams", 0) or 0)
    clusters = getattr(result, "clusters", None)
    empty_help = None
    if metric_series == 0 or feature_rows == 0:
        empty_help = (
            "No metric features could be extracted from telemetry. "
            f"Collected: {metric_series} series, {total_samples} samples, "
            f"{log_streams} log streams. "
            "Common causes: PromQL/pack mismatch, auth on Prometheus, or empty scrape targets."
        )
    payload = {
        "summary": {
            "source_label": getattr(result, "source_label", "unknown"),
            "lookback_hours": float(getattr(result, "lookback_hours", 0.0) or 0.0),
            "window_start": window_start,
            "window_end": window_end,
            "metric_series": metric_series,
            "total_samples": total_samples,
            "log_streams": log_streams,
            "feature_rows": feature_rows,
            "clustering_label": getattr(result, "clustering_label", "") or "",
            "anomalies_found": int(len(clusters) if clusters else report.anomalies_found),
            "gatekeeper_line": gatekeeper_summary(report),
            "empty_help": empty_help,
            "telemetry_quality": quality_payload,
            # MODIFIED: export the model execution truth so a fallback cannot
            # be mistaken for scoring with the selected persisted model.
            "model_requested": getattr(result, "model_requested", None),
            "model_effective": getattr(result, "model_effective", None),
            "model_fallback_reason": getattr(result, "model_fallback_reason", None),
            "ingest_mode": getattr(result, "ingest_mode", None),
        },
        "anomalies": _summaries(report),
        "clusters": _clusters(report),
        "timeline": _timeline_points(getattr(result, "timeline_df", None)),
        "gatekeeper": gatekeeper_rows(report),
        "descriptions": _descriptions(report),
        "compile_results": _compile_results(report),
        "scenarios": _scenarios(report),
    }
    # MODIFIED: the same frozen decision, agreement and groups are rendered and exported.
    details = getattr(result, "candidate_details", {})
    if details.get("reference_reason") == "OWNER_PILOT_REFERENCE":
        payload["frozen_analysis"] = details
        payload["summary"]["anomalies_found"] = len(details["clustering"]["groups"])
        payload["summary"]["empty_help"] = None
    return payload
