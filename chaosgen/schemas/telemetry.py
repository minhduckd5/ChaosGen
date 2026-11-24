from datetime import datetime
from enum import Enum
from typing import Dict, List, Optional

from pydantic import BaseModel, Field, ConfigDict


class TelemetrySource(str, Enum):
    PROMETHEUS = "prometheus"
    LOKI = "loki"
    EXPORT = "export"


class TelemetryQueryStatus(str, Enum):
    SUCCESS = "success"
    EMPTY = "empty"
    FAILED = "failed"
    PARTIAL = "partial"


class TelemetryQueryProvenance(BaseModel):
    """Auditable outcome for one telemetry query without persisting query secrets."""
    model_config = ConfigDict(frozen=True)

    source: TelemetrySource
    query_id: str
    query_hash: str
    status: TelemetryQueryStatus
    series_count: int = Field(default=0, ge=0)
    sample_count: int = Field(default=0, ge=0)
    expected_samples: int = Field(default=0, ge=0)
    coverage_ratio: float = Field(default=0.0, ge=0.0, le=1.0)
    truncated: bool = False
    error: Optional[str] = None
    pack_id: Optional[str] = None
    # MODIFIED: Query-local continuity and scope survive aggregation.
    requested_start: Optional[float] = None
    requested_end: Optional[float] = None
    observed_start: Optional[float] = None
    observed_end: Optional[float] = None
    cadence_seconds: Optional[float] = Field(default=None, gt=0)
    max_gap_seconds: Optional[float] = Field(default=None, ge=0)
    freshness_seconds: Optional[float] = Field(default=None, ge=0)
    invalid_samples: int = Field(default=0, ge=0)
    clock_skew_seconds: float = Field(default=0, ge=0)
    required: bool = True


class TelemetryQualityEnvelope(BaseModel):
    """Quality decision carried with the exact collection window it describes."""
    model_config = ConfigDict(frozen=True)

    passed: bool = False
    reason: str = "not assessed"
    coverage_ratio: float = Field(default=0.0, ge=0.0, le=1.0)
    query_count: int = Field(default=0, ge=0)
    successful_queries: int = Field(default=0, ge=0)
    empty_queries: int = Field(default=0, ge=0)
    failed_queries: int = Field(default=0, ge=0)
    partial_queries: int = Field(default=0, ge=0)
    truncated_queries: int = Field(default=0, ge=0)
    raw_log_sample_truncated: bool = False
    policy_id: str = "unassessed"
    # MODIFIED: Analysis eligibility is distinct from causal evidence eligibility.
    policy_version: str = "1"
    policy_hash: Optional[str] = None
    envelope_id: Optional[str] = None
    window_kind: str = "analysis"
    window_start: Optional[datetime] = None
    window_end: Optional[datetime] = None
    causal_passed: bool = False
    causal_reasons: List[str] = Field(default_factory=list)
    data_quality_confidence: float = Field(default=0, ge=0, le=1)
    resolved_thresholds: Dict[str, float] = Field(default_factory=dict)
    expected_samples: int = Field(default=0, ge=0)
    observed_samples: int = Field(default=0, ge=0)
    max_gap_seconds: Optional[float] = None
    freshness_seconds: Optional[float] = None


class MetricSample(BaseModel):
    """Single metric data point from Prometheus."""
    timestamp: float
    value: float
    labels: Dict[str, str] = Field(default_factory=dict)


class TimeSeries(BaseModel):
    """Named time-series with ordered samples."""
    metric_name: str
    labels: Dict[str, str] = Field(default_factory=dict)
    samples: List[MetricSample] = Field(default_factory=list)
    entity_kind: str = "unknown"
    entity_name: Optional[str] = None
    namespace: Optional[str] = None
    # MODIFIED: Keep query provenance attached to individual entity series.
    query_id: Optional[str] = None

    @property
    def values(self) -> List[float]:
        return [s.value for s in self.samples]

    @property
    def timestamps(self) -> List[float]:
        return [s.timestamp for s in self.samples]


class LogEntry(BaseModel):
    """Single log line from Loki."""
    timestamp: float
    message: str
    labels: Dict[str, str] = Field(default_factory=dict)
    level: Optional[str] = None


class LogStream(BaseModel):
    """Named log stream with ordered entries."""
    stream_labels: Dict[str, str] = Field(default_factory=dict)
    entries: List[LogEntry] = Field(default_factory=list)


class TelemetrySnapshot(BaseModel):
    """Lightweight point-in-time telemetry state."""
    collected_at: datetime = Field(default_factory=datetime.utcnow)
    metrics: Dict[str, float] = Field(
        default_factory=dict,
        description="Metric name -> current value"
    )
    active_alerts: List[str] = Field(default_factory=list)
    error_count: int = 0


class TelemetryDataset(BaseModel):
    """Full telemetry dataset for ML training / analysis."""
    metrics: List[TimeSeries] = Field(default_factory=list)
    logs: List[LogStream] = Field(default_factory=list)
    collection_start: datetime
    collection_end: datetime
    source_cluster: str = "default"
    connect_profile_id: Optional[str] = None
    source_fingerprint: Optional[str] = None
    # MODIFIED: A locally computed endpoint hash alone does not prove cluster binding.
    source_binding_verified: bool = False
    provenance: List[TelemetryQueryProvenance] = Field(default_factory=list)
    quality: TelemetryQualityEnvelope = Field(default_factory=TelemetryQualityEnvelope)

    @property
    def duration_seconds(self) -> float:
        return (self.collection_end - self.collection_start).total_seconds()

    @property
    def metric_names(self) -> List[str]:
        return list({ts.metric_name for ts in self.metrics})

    @property
    def total_samples(self) -> int:
        return sum(len(ts.samples) for ts in self.metrics)
