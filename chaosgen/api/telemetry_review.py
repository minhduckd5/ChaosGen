"""Serialize GUI AnalysisResult into a JSON-safe review payload for the web SPA."""

from __future__ import annotations

from typing import Any

import pandas as pd

from chaosgen.gui.advisor_presenter import gatekeeper_rows, gatekeeper_summary
from chaosgen.gui.analysis_pipeline import AnalysisResult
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


def build_review_payload(result: AnalysisResult) -> dict[str, Any]:
    """Legacy Step 3 review surface for the web Telemetry tab."""
    report = result.report or AdvisorReport(anomalies_found=0)
    window_start = result.window_start.isoformat() if result.window_start else None
    window_end = result.window_end.isoformat() if result.window_end else None
    empty_help = None
    if result.metric_series == 0 or result.feature_rows == 0:
        empty_help = (
            "No metric features could be extracted from telemetry. "
            f"Collected: {result.metric_series} series, {result.total_samples} samples, "
            f"{result.log_streams} log streams. "
            "Common causes: PromQL/pack mismatch, auth on Prometheus, or empty scrape targets."
        )
    return {
        "summary": {
            "source_label": result.source_label,
            "lookback_hours": float(result.lookback_hours),
            "window_start": window_start,
            "window_end": window_end,
            "metric_series": int(result.metric_series),
            "total_samples": int(result.total_samples),
            "log_streams": int(result.log_streams),
            "feature_rows": int(result.feature_rows),
            "clustering_label": result.clustering_label or "",
            "anomalies_found": int(len(result.clusters) if result.clusters else report.anomalies_found),
            "gatekeeper_line": gatekeeper_summary(report),
            "empty_help": empty_help,
        },
        "anomalies": _summaries(report),
        "clusters": _clusters(report),
        "timeline": _timeline_points(result.timeline_df),
        "gatekeeper": gatekeeper_rows(report),
        "descriptions": _descriptions(report),
        "scenarios": _scenarios(report),
    }
