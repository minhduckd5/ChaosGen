"""Bounded RCAEval metric/log parsing for Entity v2 corpus certification."""

from __future__ import annotations

import bisect
import csv
import hashlib
import json
import math
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from chaosgen.evaluation.corpus_contract import (
    SourceCertificationPolicy,
    Window,
    assess_log_metric_alignment,
)
from chaosgen.schemas.telemetry import MetricSample, TelemetryDataset, TimeSeries
from chaosgen.telemetry.log_signal_contract import (
    LOG_ERROR_REGEX,
    LOG_RATE_WINDOW_SECONDS,
    log_signal_contract,
)


# --- START MODIFICATION ---
# Parse only the pinned RCAEval schema; raw messages never enter model features.
_MAX_METRIC_BYTES = 32 * 1024 * 1024
_MAX_LOG_BYTES = 32 * 1024 * 1024
_MAX_LOG_ROWS = 250_000
_METRIC_SUFFIXES = frozenset({
    "cpu", "mem", "socket", "workload", "latency-50", "latency-90", "diskio", "error",
})
_ERROR_PATTERN = re.compile(LOG_ERROR_REGEX)


def _bounded_sha256(path: Path, *, maximum_bytes: int) -> str:
    if not path.is_file() or path.stat().st_size > maximum_bytes:
        raise ValueError(f"RCAEval input missing or exceeds byte budget: {path.name}")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_rcaeval_entity_dataset(metric_path: Path, log_path: Path) -> tuple[TelemetryDataset, dict]:
    """Return labeled numeric series plus a fail-closed log alignment report."""
    metric_sha = _bounded_sha256(metric_path, maximum_bytes=_MAX_METRIC_BYTES)
    log_sha = _bounded_sha256(log_path, maximum_bytes=_MAX_LOG_BYTES)
    metric_payload = json.loads(metric_path.read_text(encoding="utf-8"))
    if not isinstance(metric_payload, dict):
        raise ValueError("RCAEval metrics must be a series-name mapping")

    metric_series: list[TimeSeries] = []
    metric_timestamps: dict[str, set[float]] = defaultdict(set)
    skipped_metrics: list[str] = []
    for name, raw_points in sorted(metric_payload.items()):
        if not isinstance(name, str) or "_" not in name or not isinstance(raw_points, list):
            skipped_metrics.append(str(name))
            continue
        entity, suffix = name.rsplit("_", 1)
        if not entity or suffix not in _METRIC_SUFFIXES:
            skipped_metrics.append(name)
            continue
        samples = []
        for point in raw_points:
            if not isinstance(point, list) or len(point) != 2:
                continue
            try:
                timestamp, value = float(point[0]), float(point[1])
            except (TypeError, ValueError):
                continue
            if math.isfinite(timestamp) and math.isfinite(value):
                samples.append(MetricSample(timestamp=timestamp, value=value))
                metric_timestamps[entity].add(timestamp)
        if samples:
            metric_series.append(TimeSeries(
                metric_name=f"rcaeval__{suffix}",
                labels={"service": entity, "namespace": "public"},
                samples=sorted(samples, key=lambda sample: sample.timestamp),
            ))
    if not metric_series:
        raise ValueError("RCAEval input has no supported numeric metric series")

    log_events: dict[str, list[tuple[float, bool]]] = defaultdict(list)
    alignment_events: list[tuple[str, float]] = []
    with log_path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not {"timestamp", "container_name", "message"}.issubset(reader.fieldnames or []):
            raise ValueError("RCAEval logs lack timestamp/container_name/message columns")
        for row_number, row in enumerate(reader, start=1):
            if row_number > _MAX_LOG_ROWS:
                raise ValueError("RCAEval logs exceed row budget")
            try:
                timestamp = float(row["timestamp"])
            except (TypeError, ValueError):
                continue
            if not math.isfinite(timestamp):
                continue
            entity = str(row["container_name"] or "").strip()
            message = str(row["message"] or "")
            alignment_events.append((entity, timestamp))
            log_events[entity].append((timestamp, bool(_ERROR_PATTERN.search(message))))

    windows = {
        entity: [Window(min(timestamps), max(timestamps) + 1)]
        for entity, timestamps in metric_timestamps.items() if timestamps
    }
    policy = SourceCertificationPolicy()
    alignment = assess_log_metric_alignment(
        alignment_events, windows, minimum_match_ratio=policy.minimum_log_metric_match_ratio,
    )
    log_series: list[TimeSeries] = []
    aligned_events = sorted(log_events.items()) if alignment["status"] == "accepted" else []
    for entity, events in aligned_events:
        times = sorted(metric_timestamps.get(entity, ()))
        if not times:
            continue
        ordered = sorted((timestamp, is_error) for timestamp, is_error in events
                         if windows[entity][0].start <= timestamp < windows[entity][0].end)
        event_times = [timestamp for timestamp, _ in ordered]
        error_prefix = [0]
        for _, is_error in ordered:
            error_prefix.append(error_prefix[-1] + int(is_error))
        volume_samples: list[MetricSample] = []
        error_samples: list[MetricSample] = []
        for timestamp in times:
            left = bisect.bisect_right(event_times, timestamp - LOG_RATE_WINDOW_SECONDS)
            right = bisect.bisect_right(event_times, timestamp)
            if right == left:
                continue  # No observed log support: missing, never healthy zero.
            volume_samples.append(MetricSample(
                timestamp=timestamp, value=(right - left) / LOG_RATE_WINDOW_SECONDS,
            ))
            error_samples.append(MetricSample(
                timestamp=timestamp,
                value=(error_prefix[right] - error_prefix[left]) / LOG_RATE_WINDOW_SECONDS,
            ))
        labels = {"service": entity, "namespace": "public"}
        if volume_samples:
            log_series.append(TimeSeries(
                metric_name="rcaeval__log_volume", labels=labels, samples=volume_samples,
            ))
            log_series.append(TimeSeries(
                metric_name="rcaeval__log_error_rate", labels=labels, samples=error_samples,
            ))

    first = min(series.samples[0].timestamp for series in metric_series)
    last = max(series.samples[-1].timestamp for series in metric_series)
    dataset = TelemetryDataset(
        metrics=metric_series + log_series,
        collection_start=datetime.fromtimestamp(first, timezone.utc),
        collection_end=datetime.fromtimestamp(last, timezone.utc),
        source_cluster="public:rcaeval",
    )
    report = {
        "schema": "rcaeval-entity-adapter/1",
        "metric_sha256": metric_sha,
        "log_sha256": log_sha,
        "metric_series": len(metric_series),
        "log_signal_series": len(log_series),
        "log_signal_status": (
            "provisional_alignment_passed" if alignment["status"] == "accepted"
            else "blocked_alignment"
        ),
        "certification_status": "pending_manual_review",
        "skipped_metric_names": skipped_metrics,
        "alignment": alignment,
        "log_signal_contract": log_signal_contract(),
        "metric_unit_status": "unverified",
        "fault_label_status": "unverified",
        "training_started": False,
    }
    return dataset, report
# --- END MODIFICATION ---
