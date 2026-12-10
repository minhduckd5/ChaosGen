"""
Incident Gatekeeper (P1 — `?? real ??`).

Implements the advisor's gatekeeping block: classify each anomaly cluster via a
frequency x severity matrix, with a strict log-correlation boost, so only REAL /
CHRONIC incidents proceed downstream. NOISE is dropped (audited); TRANSIENT is
monitor-only.

Design notes:
- `LookbackStateStore` is an abstraction with an in-memory default. Frequency can
  be accumulated across scrape batches without committing to infrastructure. P5
  swaps the adapter for SQLite without rewriting matrix logic.
- The strict log boost requires BOTH a metric-side error signal (an `error_rate`/
  `error_count` feature dominating the cluster) AND a severe log signal
  (`error/fatal/critical`). Warning/deprecation/info-only logs never boost.
"""

from __future__ import annotations

import logging
import re
from statistics import median
from typing import Dict, List, Optional, Protocol, Tuple

from chaosgen.config.settings import GatekeeperSettings
from chaosgen.ml.canonical_features import extract_service_from_column, is_concrete_service
from chaosgen.schemas.incidents import IncidentCandidate, IncidentVerdict
from chaosgen.schemas.scenarios import AnomalyCluster, AnomalySeverity, AnomalySummary

logger = logging.getLogger(__name__)

_SEVERITY_NUMERIC: Dict[AnomalySeverity, float] = {
    AnomalySeverity.LOW: 0.25,
    AnomalySeverity.MEDIUM: 0.50,
    AnomalySeverity.HIGH: 0.75,
    AnomalySeverity.CRITICAL: 1.0,
}

_METRIC_ERROR_TOKENS = (
    "error_rate",
    "error_count",
    "error_ratio",
    "http_error",
    "http_errors",
    "5xx",
    "custom__error",
    "canonical__errors",
    # MODIFIED: entity-keyed signal stems (service lives in the row index)
    "span_error",
)


class LookbackState(Dict):
    """Lightweight cumulative state: {'samples': float, 'window_hours': float}."""


class LookbackStateStore(Protocol):
    """Abstraction for cross-batch frequency accumulation (P1 minimal, P5 SQLite)."""

    def get(self, key: str) -> Optional[Dict[str, float]]: ...

    def put(self, key: str, state: Dict[str, float]) -> None: ...


class InMemoryLookbackStateStore:
    """Default in-memory implementation. No external infrastructure (P1 scope)."""

    def __init__(self) -> None:
        self._data: Dict[str, Dict[str, float]] = {}

    def get(self, key: str) -> Optional[Dict[str, float]]:
        return self._data.get(key)

    def put(self, key: str, state: Dict[str, float]) -> None:
        self._data[key] = state

    def reset(self) -> None:
        self._data.clear()


class IncidentGatekeeper:
    """Routes anomaly clusters into NOISE / TRANSIENT / REAL / CHRONIC; REAL and CHRONIC may generate chaos."""

    def __init__(self, settings: Optional[GatekeeperSettings] = None):
        self.settings = settings or GatekeeperSettings()

    # -- public API ---------------------------------------------------------

    def filter(
        self,
        clusters: List[AnomalyCluster],
        window_hours: float,
        summaries: Optional[List[AnomalySummary]] = None,
        state_store: Optional[LookbackStateStore] = None,
    ) -> Tuple[List[IncidentCandidate], int]:
        """
        Evaluate clusters and return (candidates, dropped_noise_count).

        NOISE clusters are excluded from the returned candidates but counted in
        the dropped total (with an audit log entry).
        """
        if window_hours <= 0:
            raise ValueError("window_hours must be > 0")

        summary_by_cluster = {s.source_cluster_id: s for s in (summaries or [])}

        candidates: List[IncidentCandidate] = []
        dropped = 0

        for cluster in clusters:
            summary = summary_by_cluster.get(cluster.cluster_id)
            service_target = self._resolve_service_target(cluster, summary)
            frequency = self._compute_frequency(
                cluster, window_hours, service_target, state_store
            )
            severity = _SEVERITY_NUMERIC.get(cluster.severity, 0.5)

            metric_error = self._has_metric_error_signal(cluster)
            severe_log = self._has_severe_log_signal(summary)
            log_correlated = metric_error and severe_log
            log_derived = self._has_log_derived_signal(cluster)

            verdict, rationale = self._evaluate_verdict(
                frequency,
                severity,
                log_correlated,
                cluster=cluster,
                summary=summary,
            )

            if verdict == IncidentVerdict.NOISE:
                dropped += 1
                logger.info(
                    "Gatekeeper drop NOISE cluster=%s service=%s freq=%.2f sev=%.2f: %s",
                    cluster.cluster_id, service_target, frequency, severity, rationale,
                )
                continue

            candidates.append(IncidentCandidate(
                cluster_id=cluster.cluster_id,
                frequency=round(frequency, 4),
                severity=severity,
                log_correlated=log_correlated,
                service_target=service_target,
                metadata={
                    "metric_error_signal": metric_error,
                    "severe_log_signal": severe_log,
                    "log_derived_signal": log_derived,
                    "sample_count": cluster.sample_count,
                    "window_hours": window_hours,
                    "error_pattern": summary.error_pattern if summary else None,
                },
                verdict=verdict,
                rationale=rationale,
            ))

        return candidates, dropped

    # -- decision matrix ----------------------------------------------------

    def _evaluate_verdict(
        self,
        freq: float,
        sev: float,
        log_correlated: bool,
        cluster: Optional[AnomalyCluster] = None,
        summary: Optional[AnomalySummary] = None,
    ) -> Tuple[IncidentVerdict, str]:
        s = self.settings
        freq_low = freq <= s.frequency_low_threshold
        freq_high = freq >= s.frequency_high_threshold
        sev_low = sev <= s.severity_low_threshold
        sev_high = sev >= s.severity_high_threshold

        if (
            s.service_error_boost
            and cluster is not None
            and self._has_metric_error_signal(cluster)
            and self._has_service_attribution(cluster, summary)
        ):
            service = self._resolve_service_target(cluster, summary) or "unknown"
            return self._real(freq, sev), (
                f"Service-specific error signal on {service} "
                f"(freq={freq:.2f}/h, sev={sev:.2f}) -> {self._real(freq, sev).value}."
            )

        if freq_low and sev_low:
            return IncidentVerdict.NOISE, (
                f"Low frequency ({freq:.2f}/h) and low severity ({sev:.2f}) -> noise."
            )

        if cluster is not None and cluster.sample_count < s.min_cluster_samples:
            return IncidentVerdict.TRANSIENT, (
                f"Insufficient cluster support ({cluster.sample_count} samples; "
                f"minimum={s.min_cluster_samples}) -> transient pending more evidence."
            )

        if freq_high and sev_high:
            if self._is_chronic(freq, sev):
                return IncidentVerdict.CHRONIC, (
                    f"High frequency ({freq:.2f}/h) and high severity ({sev:.2f}); "
                    f"recurring at over twice the high-frequency threshold -> chronic."
                )
            return IncidentVerdict.REAL, (
                f"High frequency ({freq:.2f}/h) and high severity ({sev:.2f}) -> real."
            )

        # Gray / partial-high zone defaults to TRANSIENT.
        boost_enabled = s.log_correlation_boost and s.strict_log_boost
        if freq_high and log_correlated and boost_enabled:
            return self._real(freq, sev), (
                f"Transient (freq={freq:.2f}/h, sev={sev:.2f}) raised to {self._real(freq, sev).name}: "
                f"metric error signal + severe log correlation."
            )

        return IncidentVerdict.TRANSIENT, (
            f"Transient behavior (freq={freq:.2f}/h, sev={sev:.2f}); monitor only."
        )

    def _real(self, freq: float, severity: float) -> IncidentVerdict:
        return IncidentVerdict.CHRONIC if self._is_chronic(freq, severity) else IncidentVerdict.REAL

    def _is_chronic(self, freq: float, severity: float) -> bool:
        return (
            freq > self.settings.frequency_high_threshold * 2
            and severity >= self.settings.severity_high_threshold
        )

    # -- signal helpers -----------------------------------------------------

    def _compute_frequency(
        self,
        cluster: AnomalyCluster,
        window_hours: float,
        service_target: Optional[str],
        state_store: Optional[LookbackStateStore],
    ) -> float:
        """Distinct anomaly episodes per hour with overlap-safe lookback accumulation."""
        timestamps = sorted(float(ts) for ts in (cluster.sample_timestamps or []))
        current_events = self._episode_count(timestamps) if timestamps else cluster.sample_count
        if state_store is None or cluster.sample_count < self.settings.min_cluster_samples:
            return current_events / window_hours

        key = self._lookback_key(cluster, service_target)
        prev = state_store.get(key) or {"samples": 0.0, "window_hours": 0.0}
        previous_latest = float(prev.get("latest_timestamp", 0.0) or 0.0)
        if timestamps and previous_latest:
            unseen = [ts for ts in timestamps if ts > previous_latest]
            new_events = self._episode_count(unseen, previous_timestamp=previous_latest)
            start = max(timestamps[0], previous_latest)
            new_window = max(0.0, timestamps[-1] - start) / 3600.0
        else:
            new_events = current_events
            new_window = window_hours
        total_samples = prev.get("samples", 0.0) + new_events
        total_window = prev.get("window_hours", 0.0) + new_window
        latest = max(timestamps[-1] if timestamps else 0.0, previous_latest)
        state_store.put(
            key,
            {
                "samples": total_samples,
                "window_hours": total_window,
                "latest_timestamp": latest,
            },
        )
        return total_samples / total_window if total_window > 0 else 0.0

    @staticmethod
    def _episode_count(
        timestamps: List[float], *, previous_timestamp: float | None = None
    ) -> int:
        if not timestamps:
            return 0
        deltas = [b - a for a, b in zip(timestamps, timestamps[1:]) if b > a]
        cadence = median(deltas) if deltas else 60.0
        gap = max(300.0, cadence * 3.0)
        episodes = 1
        if previous_timestamp and timestamps[0] - previous_timestamp <= gap:
            episodes = 0
        episodes += sum(1 for a, b in zip(timestamps, timestamps[1:]) if b - a > gap)
        return episodes

    @staticmethod
    def _lookback_key(cluster: AnomalyCluster, service_target: Optional[str]) -> str:
        stems = []
        for name, _ in cluster.dominant_features[:3]:
            stem = re.sub(r"__(mean|p95|std|roc)$", "", name.lower())
            if stem not in stems:
                stems.append(stem)
        signature = ",".join(sorted(stems)) or f"cluster:{cluster.cluster_id}"
        return f"{service_target or 'unknown'}|{signature}"

    @staticmethod
    def _has_metric_error_signal(cluster: AnomalyCluster) -> bool:
        """True when an error_rate/error_count feature dominates the cluster."""
        for feat_name, _ in cluster.dominant_features:
            lowered = feat_name.lower()
            if lowered.startswith("logline_") or lowered.startswith("pack__log_"):
                continue
            if any(token in lowered for token in _METRIC_ERROR_TOKENS):
                return True
        return False

    @staticmethod
    def _has_log_derived_signal(cluster: AnomalyCluster) -> bool:
        return any(
            name.lower().startswith("logline_")
            or name.lower().startswith("pack__log_")
            for name, _ in cluster.dominant_features
        )

    @staticmethod
    def _has_service_attribution(
        cluster: AnomalyCluster,
        summary: Optional[AnomalySummary],
    ) -> bool:
        """True when attribution resolves to a concrete microservice (not a signal bucket)."""
        if summary and is_concrete_service(summary.service_name):
            return True
        for name in cluster.affected_services or []:
            if is_concrete_service(name):
                return True
        for feat_name, _ in cluster.dominant_features:
            if extract_service_from_column(feat_name):
                return True
        return False

    def _has_severe_log_signal(self, summary: Optional[AnomalySummary]) -> bool:
        """True when the summary's error pattern contains a severe keyword."""
        if summary is None or not summary.error_pattern:
            return False
        pattern = summary.error_pattern.lower()
        return any(kw.lower() in pattern for kw in self.settings.severe_log_keywords)

    @staticmethod
    def _resolve_service_target(
        cluster: AnomalyCluster, summary: Optional[AnomalySummary]
    ) -> Optional[str]:
        if summary and summary.service_name and summary.service_name != "unknown":
            return summary.service_name
        if cluster.affected_services:
            first = cluster.affected_services[0]
            return first if first != "unknown" else None
        return None
