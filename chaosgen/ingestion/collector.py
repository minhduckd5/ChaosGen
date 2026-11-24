import logging
import hashlib
import re
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional

from chaosgen.ingestion.prometheus_client import PrometheusClient
from chaosgen.ingestion.loki_client import LokiClient
from chaosgen.schemas.entities import identity_from_labels
from chaosgen.telemetry.quality import resolve_quality_policy, series_continuity, causal_quality
from chaosgen.schemas.telemetry import (
    LogStream,
    TelemetryDataset,
    TelemetryQualityEnvelope,
    TelemetryQueryProvenance,
    TelemetryQueryStatus,
    TelemetrySnapshot,
    TelemetrySource,
    TimeSeries,
)
from chaosgen.telemetry.pack_loader import (
    CANONICAL_SERVICE_KEY,
    PackQuery,
    ResolvedPackQueries,
    normalize_series_service_label,
)

logger = logging.getLogger(__name__)

DEFAULT_LOG_QUERY = '{namespace=~".+"}'


class TelemetryCollector:
    """
    Unified telemetry collector that aggregates metrics from Prometheus
    and logs from Loki into a single TelemetryDataset for ML consumption.
    """

    def __init__(
        self,
        prometheus: PrometheusClient,
        loki: Optional[LokiClient] = None,
        log_query: str = DEFAULT_LOG_QUERY,
    ):
        self.prometheus = prometheus
        self.loki = loki
        self.log_query = log_query
        # MODIFIED: P8 — optional custom PromQL map from settings.ingest
        self.default_custom_queries: Optional[Dict[str, str]] = None
        # --- START MODIFICATION ---
        # Form-first telemetry packs (PromQL + LogQL metrics); None = legacy golden path
        self.pack_queries: Optional[ResolvedPackQueries] = None
        self.allow_legacy_golden: bool = True
        self.include_raw_logs: bool = True
        self.quality_policy_id = "default-v1"
        self.min_coverage_ratio = 0.60
        self.max_failed_query_ratio = 0.40
        self.reject_truncated = True
        # MODIFIED: Causal quality uses a versioned policy independently of discovery.
        self.quality_policy = resolve_quality_policy("kubernetes")
        self.connect_profile_id: str | None = None
        self.source_fingerprint: str | None = None
        self.source_binding_verified = False
        self.boundary_proof: dict | None = None
        self.binding_probe = None
        self.allowed_cluster_labels = frozenset()
        self._provenance: List[TelemetryQueryProvenance] = []
        # --- END MODIFICATION ---

    def collect_baseline(
        self,
        duration_hours: int = 24,
        step: str = "60s",
        custom_queries: Optional[Dict[str, str]] = None,
    ) -> TelemetryDataset:
        """
        Collect a baseline telemetry dataset spanning *duration_hours*
        into the past from the current timestamp.
        """
        now = time.time()
        start = now - (duration_hours * 3600)

        logger.info(
            "Collecting baseline: %d hours (%s -> %s)",
            duration_hours,
            datetime.fromtimestamp(start, tz=timezone.utc).isoformat(),
            datetime.fromtimestamp(now, tz=timezone.utc).isoformat(),
        )

        self._provenance = []
        merged = self._merge_custom_queries(custom_queries)
        metrics = self._collect_metrics(start, now, step, merged)
        logs = self._collect_logs(start, now)

        dataset = TelemetryDataset(
            metrics=metrics,
            logs=logs,
            collection_start=datetime.fromtimestamp(start, tz=timezone.utc),
            collection_end=datetime.fromtimestamp(now, tz=timezone.utc),
            connect_profile_id=self.connect_profile_id,
            source_fingerprint=self.source_fingerprint,
            source_binding_verified=self.source_binding_verified,
            provenance=list(self._provenance),
        )
        dataset.quality = self._assess_quality(dataset)
        logger.info(
            "Baseline collected: %d series, %d total samples, %d log streams",
            len(dataset.metrics),
            dataset.total_samples,
            len(dataset.logs),
        )
        return dataset

    def collect_range(
        self,
        start: datetime,
        end: datetime,
        step: str = "60s",
        custom_queries: Optional[Dict[str, str]] = None,
    ) -> TelemetryDataset:
        """
        Collect a telemetry dataset spanning from absolute datetime *start* to *end* (UTC).
        """
        if end <= start:
            raise ValueError(f"Collection end time ({end}) must be strictly after start time ({start}).")

        # MODIFIED: Naive API timestamps have the same UTC semantics as stored bounds.
        start = start if start.tzinfo else start.replace(tzinfo=timezone.utc)
        end = end if end.tzinfo else end.replace(tzinfo=timezone.utc)
        start_ts = start.timestamp()
        end_ts = end.timestamp()

        logger.info(
            "Collecting range: %s -> %s (%.2f hours)",
            start.isoformat(),
            end.isoformat(),
            (end_ts - start_ts) / 3600.0,
        )

        self._provenance = []
        merged = self._merge_custom_queries(custom_queries)
        metrics = self._collect_metrics(start_ts, end_ts, step, merged)
        logs = self._collect_logs(start_ts, end_ts)

        start_utc = start if start.tzinfo else start.replace(tzinfo=timezone.utc)
        end_utc = end if end.tzinfo else end.replace(tzinfo=timezone.utc)

        dataset = TelemetryDataset(
            metrics=metrics,
            logs=logs,
            collection_start=start_utc,
            collection_end=end_utc,
            connect_profile_id=self.connect_profile_id,
            source_fingerprint=self.source_fingerprint,
            source_binding_verified=self.source_binding_verified,
            provenance=list(self._provenance),
        )
        dataset.quality = self._assess_quality(dataset)
        logger.info(
            "Range collected: %d series, %d total samples, %d log streams",
            len(dataset.metrics),
            dataset.total_samples,
            len(dataset.logs),
        )
        return dataset

    def _merge_custom_queries(
        self, custom_queries: Optional[Dict[str, str]]
    ) -> Optional[Dict[str, str]]:
        merged: Dict[str, str] = {}
        if self.default_custom_queries:
            merged.update(self.default_custom_queries)
        if custom_queries:
            merged.update(custom_queries)
        return merged or None

    def collect_current_snapshot(self) -> TelemetrySnapshot:
        """Lightweight point-in-time snapshot for live monitoring."""
        from chaosgen.ingestion.prometheus_client import GOLDEN_SIGNAL_QUERIES

        metric_values: Dict[str, float] = {}
        query_map = dict(GOLDEN_SIGNAL_QUERIES)
        if self.pack_queries:
            for q in self.pack_queries.prometheus:
                query_map[q.signal] = q.query

        for signal_name, promql in query_map.items():
            samples = self.prometheus.query(promql)
            for s in samples:
                labels = normalize_series_service_label(s.labels, "service")
                label_key = labels.get(CANONICAL_SERVICE_KEY) or "unknown"
                metric_values[f"{signal_name}__{label_key}"] = s.value

        return TelemetrySnapshot(
            collected_at=datetime.now(tz=timezone.utc),
            metrics=metric_values,
        )

    def _collect_metrics(
        self,
        start: float,
        end: float,
        step: str,
        custom_queries: Optional[Dict[str, str]],
    ) -> List[TimeSeries]:
        # --- START MODIFICATION ---
        # Packs first (same start/end/step for Prom + Loki), then custom overrides,
        # then optional legacy golden/infra fallback.
        all_series: List[TimeSeries] = []
        pack_had_series = False

        if self.pack_queries:
            pack_series = self._collect_pack_series(start, end, step, self.pack_queries)
            all_series.extend(pack_series)
            pack_had_series = bool(pack_series)
            logger.info(
                "Pack queries (%s): %d series",
                ",".join(self.pack_queries.pack_ids),
                len(pack_series),
            )

        use_legacy = self.allow_legacy_golden and (
            self.pack_queries is None or not pack_had_series
        )
        if use_legacy:
            # MODIFIED: Legacy queries also retain individual success/failure provenance.
            from chaosgen.ingestion.prometheus_client import GOLDEN_SIGNAL_QUERIES, FALLBACK_INFRA_QUERIES
            golden = self._collect_query_map(GOLDEN_SIGNAL_QUERIES, start, end, step)
            if not golden:
                logger.warning(
                    "Golden-signal PromQL returned 0 series (http_requests_total / container_* "
                    "may not exist on this Prometheus). Falling back to infra fallback metrics."
                )
                golden = self._collect_query_map(FALLBACK_INFRA_QUERIES, start, end, step, prefix="infra__")
            all_series.extend(golden)
        elif self.pack_queries is not None and not pack_had_series:
            logger.warning(
                "Telemetry packs returned 0 series and allow_legacy_golden=False; "
                "continuing with custom_promql only"
            )

        if custom_queries:
            for name, promql in custom_queries.items():
                try:
                    series = self.prometheus.query_range(promql, start, end, step)
                    self._record_metric_query(
                        TelemetrySource.PROMETHEUS,
                        f"custom:{name}",
                        promql,
                        series,
                        start,
                        end,
                        step,
                    )
                    for ts in series:
                        ts.metric_name = f"custom__{name}__{ts.metric_name}"
                    all_series.extend(series)
                except Exception as exc:
                    self._record_failure(TelemetrySource.PROMETHEUS, f"custom:{name}", promql, start, end, step, exc)
                    logger.warning(
                        "Custom PromQL %r failed (%s); skipping series", name, exc
                    )

        return all_series
        # --- END MODIFICATION ---

    def _collect_pack_series(
        self,
        start: float,
        end: float,
        step: str,
        packs: ResolvedPackQueries,
    ) -> List[TimeSeries]:
        """Execute pack PromQL + LogQL metric queries with identical time bounds."""
        collected: List[TimeSeries] = []
        for q in packs.prometheus:
            try:
                series = self.prometheus.query_range(q.query, start, end, step)
                self._record_metric_query(
                    TelemetrySource.PROMETHEUS,
                    q.signal,
                    q.query,
                    series,
                    start,
                    end,
                    step,
                    pack_id=q.pack_id,
                )
                collected.extend(self._annotate_pack_series(series, q))
            except Exception as exc:
                self._record_failure(TelemetrySource.PROMETHEUS, q.signal, q.query, start, end, step, exc, q.pack_id)
                logger.warning(
                    "Pack PromQL %s/%s failed (%s); skipping",
                    q.pack_id,
                    q.signal,
                    exc,
                )

        if packs.loki and not self.loki:
            for q in packs.loki:
                self._record_failure(TelemetrySource.LOKI, q.signal, q.query, start, end, step, RuntimeError("Loki client unavailable"), q.pack_id)
            logger.warning(
                "Pack includes Loki LogQL metrics but Loki client is not configured"
            )
        elif self.loki:
            for q in packs.loki:
                try:
                    # MODIFIED: identical start/end/step as Prometheus (Gemini pin)
                    series = self.loki.query_metric_range(q.query, start, end, step)
                    self._record_metric_query(
                        TelemetrySource.LOKI,
                        q.signal,
                        q.query,
                        series,
                        start,
                        end,
                        step,
                        pack_id=q.pack_id,
                    )
                    collected.extend(self._annotate_pack_series(series, q))
                except Exception as exc:
                    self._record_failure(TelemetrySource.LOKI, q.signal, q.query, start, end, step, exc, q.pack_id)
                    logger.warning(
                        "Pack LogQL %s/%s failed (%s); skipping",
                        q.pack_id,
                        q.signal,
                        exc,
                    )
        return collected

    @staticmethod
    def _annotate_pack_series(
        series: List[TimeSeries], query: PackQuery
    ) -> List[TimeSeries]:
        """Rename series to pack__{signal} and canonicalize service label."""
        annotated: List[TimeSeries] = []
        for ts in series:
            labels = normalize_series_service_label(ts.labels, query.service_label)
            identity = identity_from_labels(labels, source=query.source)
            # Keep only canonical service for FeatureEngineer column identity
            # MODIFIED: Namespace/cluster/owner labels must survive pack normalization.
            slim: Dict[str, str] = dict(labels)
            if CANONICAL_SERVICE_KEY in labels:
                slim[CANONICAL_SERVICE_KEY] = labels[CANONICAL_SERVICE_KEY]
            annotated.append(
                TimeSeries(
                    metric_name=query.metric_name,
                    labels=slim,
                    samples=ts.samples,
                    entity_kind=identity.kind.value,
                    entity_name=identity.name,
                    namespace=identity.namespace,
                    query_id=ts.query_id,
                )
            )
        return annotated

    # MODIFIED: All legacy queries go through the same auditable query boundary.
    def _collect_query_map(self, queries, start, end, step, prefix=""):
        collected = []
        for name, query in queries.items():
            try:
                series = self.prometheus.query_range(query, start, end, step)
                self._record_metric_query(TelemetrySource.PROMETHEUS, prefix + name, query,
                                          series, start, end, step)
                for item in series:
                    item.metric_name = f"{prefix}{name}__{item.metric_name}"
                collected.extend(series)
            except Exception as exc:
                self._record_failure(TelemetrySource.PROMETHEUS, prefix + name, query,
                                     start, end, step, exc)
        return collected

    def _collect_logs(self, start: float, end: float) -> List[LogStream]:
        if not self.include_raw_logs:
            return []
        if not self.loki:
            logger.debug("Loki client not configured; skipping log collection.")
            return []
        try:
            streams = self.loki.query_range(self.log_query, start, end)
        except Exception as exc:
            self._record_failure(TelemetrySource.LOKI, "raw_logs", self.log_query,
                                 start, end, "60s", exc)
            return []
        error = self._client_error(self.loki)
        count = sum(len(stream.entries) for stream in streams)
        truncated = count >= 5000
        status = (
            TelemetryQueryStatus.FAILED
            if error
            else TelemetryQueryStatus.PARTIAL
            if truncated
            else TelemetryQueryStatus.SUCCESS
            if streams
            else TelemetryQueryStatus.EMPTY
        )
        self._provenance.append(
            TelemetryQueryProvenance(
                source=TelemetrySource.LOKI,
                query_id="raw_logs",
                query_hash=self._query_hash(self.log_query),
                status=status,
                series_count=len(streams),
                sample_count=count,
                coverage_ratio=1.0 if streams and not truncated else 0.0,
                truncated=truncated,
                error=error,
                required=False,
                requested_start=start,
                requested_end=end,
            )
        )
        return streams

    @staticmethod
    def _query_hash(query: str) -> str:
        return hashlib.sha256(query.encode("utf-8")).hexdigest()[:16]

    @staticmethod
    def _client_error(client: object) -> str | None:
        value = getattr(client, "last_query_error", None)
        return value.strip() if isinstance(value, str) and value.strip() else None

    @staticmethod
    def _step_seconds(step: str) -> int:
        match = re.fullmatch(r"\s*(\d+)\s*([smh])\s*", step)
        if not match:
            return 60
        value = int(match.group(1))
        return value * {"s": 1, "m": 60, "h": 3600}[match.group(2)]

    # MODIFIED: Exceptions produce provenance, never disappear from quality denominators.
    def _record_failure(self, source, query_id, query, start, end, step, error, pack_id=None):
        self._provenance.append(TelemetryQueryProvenance(
            source=source, query_id=query_id, query_hash=self._query_hash(query),
            status=TelemetryQueryStatus.FAILED, pack_id=pack_id,
            error=type(error).__name__, requested_start=start, requested_end=end,
            cadence_seconds=self._step_seconds(step),
        ))

    def _record_metric_query(
        self,
        source: TelemetrySource,
        query_id: str,
        query: str,
        series: List[TimeSeries],
        start: float,
        end: float,
        step: str,
        *,
        pack_id: str | None = None,
    ) -> None:
        # MODIFIED: Measure continuity for every series, not only the densest member.
        continuity = series_continuity(series, start, end, self._step_seconds(step))
        coverage = continuity["coverage_ratio"]
        for item in series:
            item.query_id = query_id
        error = self._client_error(
            self.prometheus if source == TelemetrySource.PROMETHEUS else self.loki
        )
        # MODIFIED: Label evidence cannot contradict an exclusive source declaration.
        cluster_labels = {str(item.labels[key]) for item in series
                          for key in ("cluster", "cluster_id", "cluster_name") if item.labels.get(key)}
        if self.source_binding_verified and not cluster_labels.issubset(self.allowed_cluster_labels):
            error = "telemetry cluster label conflicts with source binding"
        if error:
            status = TelemetryQueryStatus.FAILED
        elif not series:
            status = TelemetryQueryStatus.EMPTY
        elif coverage < self.min_coverage_ratio:
            status = TelemetryQueryStatus.PARTIAL
        else:
            status = TelemetryQueryStatus.SUCCESS
        self._provenance.append(
            TelemetryQueryProvenance(
                source=source,
                query_id=query_id,
                query_hash=self._query_hash(query),
                status=status,
                series_count=len(series),
                sample_count=sum(len(item.samples) for item in series),
                **continuity,
                error=error,
                pack_id=pack_id,
            )
        )

    def _assess_quality(self, dataset: TelemetryDataset) -> TelemetryQualityEnvelope:
        # MODIFIED: Revalidate source binding after the collection window finishes.
        if self.binding_probe is not None:
            try:
                dataset.source_binding_verified = bool(self.binding_probe()) and self.source_binding_verified
            except Exception:
                dataset.source_binding_verified = False
        records = dataset.provenance
        count = len(records)
        failed = sum(r.status == TelemetryQueryStatus.FAILED for r in records)
        empty = sum(r.status == TelemetryQueryStatus.EMPTY for r in records)
        partial = sum(r.status == TelemetryQueryStatus.PARTIAL for r in records)
        success = sum(r.status == TelemetryQueryStatus.SUCCESS for r in records)
        truncated = sum(r.truncated for r in records)
        # MODIFIED: bounded raw logs are diagnostic samples. Their truncation
        # blocks causal use of that raw sample, but must not discard otherwise
        # complete Prometheus/LogQL evidence from the entire analysis window.
        raw_log_truncated = any(
            r.truncated and r.query_id == "raw_logs" for r in records
        )
        blocking_truncated = sum(
            r.truncated and r.query_id != "raw_logs" for r in records
        )
        analysis_records = [r for r in records if r.query_id != "raw_logs"]
        populated = [
            r.coverage_ratio for r in analysis_records if r.sample_count > 0
        ]
        coverage = sum(populated) / len(populated) if populated else 0.0
        blocking_failed = sum(
            r.status == TelemetryQueryStatus.FAILED for r in analysis_records
        )
        failed_ratio = (
            blocking_failed / len(analysis_records) if analysis_records else 1.0
        )
        reasons: list[str] = []
        if not populated:
            reasons.append("no telemetry samples")
        if coverage < self.min_coverage_ratio:
            reasons.append(
                f"coverage {coverage:.2f} below {self.min_coverage_ratio:.2f}"
            )
        if failed_ratio > self.max_failed_query_ratio:
            reasons.append(
                f"failed query ratio {failed_ratio:.2f} above {self.max_failed_query_ratio:.2f}"
            )
        if self.reject_truncated and blocking_truncated:
            reasons.append(f"{blocking_truncated} required query result(s) truncated")
        passed = not reasons
        if passed and raw_log_truncated:
            reason = (
                "quality policy passed for analysis; raw log sample truncated "
                "and excluded from causal evidence"
            )
        else:
            reason = "quality policy passed" if passed else "; ".join(reasons)
        return TelemetryQualityEnvelope(
            **causal_quality(dataset, self.quality_policy),
            passed=passed,
            reason=reason,
            coverage_ratio=coverage,
            query_count=count,
            successful_queries=success,
            empty_queries=empty,
            failed_queries=failed,
            partial_queries=partial,
            truncated_queries=truncated,
            raw_log_sample_truncated=raw_log_truncated,
            policy_id=self.quality_policy.policy_id,
        )
