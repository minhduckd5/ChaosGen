"""
ChaosGen Settings — user-provided hints for Hybrid Discovery.

Stored as ~/.config/chaosgen/settings.yaml (XDG) or %APPDATA%/chaosgen/settings.yaml.
Secret values (tokens, passwords) are NEVER stored here — only key *names*
referencing entries in .env (e.g. token_ref: "PROMETHEUS_TOKEN").
"""

from __future__ import annotations

import logging
import re
import uuid
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from chaosgen.config.paths import CONFIG_DIR, SETTINGS_FILE, ensure_config_dir
from chaosgen.schemas.discovery import ArchitectureType, EnvironmentType, ObservabilityTool

logger = logging.getLogger(__name__)

_SECRET_PATTERNS = re.compile(
    r"^(sk-|ghp_|gho_|xoxb-|xoxp-|Bearer\s|eyJ[A-Za-z0-9])",
    re.IGNORECASE,
)
_REF_FIELDS = {"token_ref", "password_ref"}
_INLINE_SECRET_LENGTH_THRESHOLD = 40


# ---------------------------------------------------------------------------
# Auth config
# ---------------------------------------------------------------------------


class AuthConfig(BaseModel):
    """
    Authentication configuration for an observability endpoint.

    token_ref / password_ref hold KEY NAMES in .env, not raw secret values.
    At probe time, the actual value is resolved via secrets.get_key().
    """

    auth_type: Literal["none", "bearer", "basic", "mtls"] = "none"
    token_ref: str | None = None
    username: str | None = None
    password_ref: str | None = None
    cert_path: str | None = None
    key_path: str | None = None
    ca_path: str | None = None


# ---------------------------------------------------------------------------
# Observability hint
# ---------------------------------------------------------------------------


class ObservabilityHint(BaseModel):
    tool: ObservabilityTool
    url: str
    auth: AuthConfig = Field(default_factory=AuthConfig)


# ---------------------------------------------------------------------------
# User hints
# ---------------------------------------------------------------------------


class UserHints(BaseModel):
    architecture: ArchitectureType | None = None
    environment: EnvironmentType | None = None
    observability: list[ObservabilityHint] = Field(default_factory=list)
    services: list[str] = Field(default_factory=list)
    skip_auto_detect: bool = False


# ---------------------------------------------------------------------------
# Gatekeeper settings (P1 — Gatekeeper Real Filter)
# ---------------------------------------------------------------------------


class GatekeeperSettings(BaseModel):
    """Thresholds and rules for the incident gatekeeper (`?? real ??`)."""

    frequency_low_threshold: float = 0.5   # events/hour
    frequency_high_threshold: float = 2.0
    severity_low_threshold: float = 0.4
    severity_high_threshold: float = 0.75
    min_cluster_samples: int = Field(default=3, ge=1)
    log_correlation_boost: bool = True
    strict_log_boost: bool = True
    severe_log_keywords: list[str] = Field(
        default_factory=lambda: ["error", "fatal", "critical"]
    )
    ignore_log_keywords: list[str] = Field(
        default_factory=lambda: ["warning", "warn", "deprecation", "info"]
    )
    # MODIFIED: promote service-specific HTTP/5xx error signals to REAL (Phase 2 RCA)
    service_error_boost: bool = True


# ---------------------------------------------------------------------------
# Telemetry settings (P7 — Telemetry Window & Auto-K Anomalies)
# ---------------------------------------------------------------------------


class TelemetrySourceBinding(BaseModel):
    # MODIFIED: Require a pinned ingress/config proof in addition to cluster identity.
    source_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    cluster_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    # MODIFIED: Historical bindings deserialize, but cannot verify without a boundary pin.
    boundary_fingerprint: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    exclusive: bool = False
    cluster_labels: list[str] = Field(default_factory=list)


class TelemetrySettings(BaseModel):
    """Defaults for telemetry window collection."""

    default_lookback_hours: int = 24
    step: str = "60s"
    quality_policy_id: str = "default-v1"
    min_coverage_ratio: float = Field(default=0.60, ge=0.0, le=1.0)
    max_failed_query_ratio: float = Field(default=0.40, ge=0.0, le=1.0)
    reject_truncated: bool = True
    # MODIFIED: Versioned operator policy; causal floors are validated at settings load.
    quality_runtime: Literal["kubernetes", "docker", "host"] = "kubernetes"
    quality_overrides: dict[str, Any] = Field(default_factory=dict)
    # MODIFIED: Binding is an explicit operator declaration, never auto-enrolled.
    source_bindings: dict[str, TelemetrySourceBinding] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_quality_policy(self):
        from chaosgen.telemetry.quality import resolve_quality_policy
        resolve_quality_policy(self.quality_runtime, self.quality_overrides)
        return self


# ---------------------------------------------------------------------------
# Anomaly settings (P7 — Telemetry Window & Auto-K Anomalies)
# ---------------------------------------------------------------------------


class AnomalySettings(BaseModel):
    """Clustering and outlier detection policy."""

    clustering_mode: Literal["auto", "fixed"] = "auto"
    n_clusters: int = Field(default=5, ge=1)
    min_clusters: int = Field(default=2, ge=1)
    max_clusters: int = Field(default=15, ge=1)
    contamination: float = Field(default=0.1, gt=0, lt=0.5)
    # MODIFIED: P0-A — optional default joblib for classify-only inference
    default_model_path: str | None = None

    @model_validator(mode="after")
    def validate_cluster_bounds(self) -> AnomalySettings:
        if self.max_clusters < self.min_clusters:
            raise ValueError(
                f"max_clusters ({self.max_clusters}) must be >= min_clusters ({self.min_clusters})"
            )
        return self


# ---------------------------------------------------------------------------
# Feature Tuning settings (P8 — Analysis & Ranking Tuning)
# ---------------------------------------------------------------------------


class FeatureSettings(BaseModel):
    """Parameters for rolling window aggregation and anomaly scaling."""

    model_config = {"populate_by_name": True}

    # MODIFIED: P8 — accept plan aliases window_size_seconds / step_seconds
    rolling_window_seconds: int = Field(
        default=300, ge=10, le=7200, alias="window_size_seconds"
    )
    resample_step_seconds: int = Field(
        default=60, ge=10, le=1800, alias="step_seconds"
    )
    zscore_threshold: float = Field(default=5.0, ge=0.5, le=10.0)
    # MODIFIED: entity-keyed long format — service identity in the row index, not
    # in column names, so the trained column set is window-independent.
    # "wide" is the legacy dynamic-column layout, kept only as a debug escape hatch.
    layout: Literal["entity_keyed", "wide"] = "entity_keyed"
    # MODIFIED: canonical v1 — signal-type pooling for stable train/detect schema
    canonical_enabled: bool = False
    canonical_rules_path: str | None = "examples/canonical_features.yaml"

    @model_validator(mode="after")
    def warn_step_vs_window(self) -> FeatureSettings:
        if self.resample_step_seconds > self.rolling_window_seconds:
            logger.warning(
                "features.resample_step_seconds (%d) > rolling_window_seconds (%d); "
                "feature matrix may be sparse",
                self.resample_step_seconds,
                self.rolling_window_seconds,
            )
        return self


# ---------------------------------------------------------------------------
# Ingest settings (P8)
# ---------------------------------------------------------------------------


class IngestSettings(BaseModel):
    """Prometheus/Loki query tuning beyond telemetry.step."""

    log_query: str = '{namespace=~".+"}'
    custom_promql: dict[str, str] = Field(default_factory=dict)
    # --- START MODIFICATION ---
    # Form-first telemetry packs (ADR: telemetry-packs-form-first)
    telemetry_profile: str = "boutique"
    extra_packs: list[str] = Field(default_factory=list)
    scope_namespace: str = "default"
    allow_legacy_golden: bool = True
    # --- END MODIFICATION ---

    @model_validator(mode="after")
    def validate_custom_promql(self) -> IngestSettings:
        for name, query in self.custom_promql.items():
            if not isinstance(name, str) or not name.strip():
                raise ValueError("ingest.custom_promql keys must be non-empty strings")
            if not isinstance(query, str) or not query.strip():
                raise ValueError(
                    f"ingest.custom_promql[{name!r}] must be a non-empty PromQL string"
                )
        return self

    @model_validator(mode="after")
    def validate_telemetry_packs(self) -> IngestSettings:
        # MODIFIED: reject unknown pack ids at settings load (deterministic packs only)
        from chaosgen.telemetry.pack_loader import list_available_packs

        available = set(list_available_packs())
        profile = (self.telemetry_profile or "").strip()
        if not profile:
            raise ValueError("ingest.telemetry_profile must be a non-empty pack id")
        unknown = [profile] if profile not in available else []
        for pack_id in self.extra_packs:
            pid = (pack_id or "").strip()
            if not pid:
                raise ValueError("ingest.extra_packs entries must be non-empty strings")
            if pid not in available:
                unknown.append(pid)
        if unknown:
            raise ValueError(
                f"Unknown telemetry pack(s) {unknown}; available: {sorted(available)}"
            )
        ns = (self.scope_namespace or "").strip()
        if not ns:
            raise ValueError("ingest.scope_namespace must be a non-empty string")
        self.telemetry_profile = profile
        self.scope_namespace = ns
        self.extra_packs = [(p or "").strip() for p in self.extra_packs]
        return self


# ---------------------------------------------------------------------------
# Advisor settings (P8)
# ---------------------------------------------------------------------------


class AdvisorSettings(BaseModel):
    """Scenario generation / describe sensitivity knobs."""

    confidence_threshold: float = Field(default=0.6, ge=0.0, le=1.0)
    lab_cpu_profile: Literal["lab-cpu-0.01core-30s/v1"] | None = None
    top_n_scenarios: int = Field(default=5, ge=1, le=50)
    describer_max_retries: int = Field(default=2, ge=0, le=10)
    # MODIFIED: demo narrative pin — prefer these service names when generating
    # AI experiments (e.g. checkoutservice for blast-radius claim). Empty = no pin.
    preferred_inject_targets: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Scenario Ranker Weights (P8 — Analysis & Ranking Tuning)
# ---------------------------------------------------------------------------


class RankingSettings(BaseModel):
    """Raw weight tuning for multi-criteria prioritization."""

    weight_confidence: float = Field(default=0.35, ge=0.0, le=10.0)
    weight_historical: float = Field(default=0.25, ge=0.0, le=10.0)
    weight_coverage: float = Field(default=0.20, ge=0.0, le=10.0)
    weight_safety: float = Field(default=0.20, ge=0.0, le=10.0)
    recency_days: int = Field(default=7, ge=1, le=90)

    @model_validator(mode="after")
    def validate_weight_sum(self) -> RankingSettings:
        total = (
            self.weight_confidence
            + self.weight_historical
            + self.weight_coverage
            + self.weight_safety
        )
        if total <= 0:
            raise ValueError("ranking weights must sum to a positive value")
        if abs(total - 1.0) > 0.01:
            # Auto-normalize in-place (Pydantic v2: return self only)
            logger.warning(
                "ranking weights sum to %.4f (expected ~1.0); normalizing", total
            )
            self.weight_confidence = self.weight_confidence / total
            self.weight_historical = self.weight_historical / total
            self.weight_coverage = self.weight_coverage / total
            self.weight_safety = self.weight_safety / total
        return self


# ---------------------------------------------------------------------------
# Safety bounds (P8 — Analysis & Ranking Tuning)
# ---------------------------------------------------------------------------


class SafetySettings(BaseModel):
    """Operator boundaries to prevent service-mesh disruption."""

    max_affected_nodes: int = Field(default=2, ge=1)
    max_affected_pods_percent: int = Field(default=20, ge=1, le=100)
    max_services_per_suite: int = Field(default=3, ge=1, le=20)
    blocked_namespaces: list[str] = Field(
        default_factory=lambda: ["kube-system", "monitoring"]
    )
    blocked_services: list[str] = Field(
        default_factory=lambda: ["database-master"]
    )
    # MODIFIED: a detected service name alone is insufficient evidence that its
    # workload is a safe experiment subject. For a named Connect profile, use
    # "infra_id|namespace/name"; unprofiled runtimes use "namespace/name".
    target_roles: dict[str, Literal["application", "experiment_subject", "traffic_source", "observability", "infrastructure"]] = Field(
        default_factory=dict
    )


class BatchSettings(BaseModel):
    """Limits the batch Check enforces. One step stays at most 120 s: the orchestrator waits no longer."""

    max_parallel_faults: int = Field(default=3, ge=1, le=20, description="Faults one stage may run at once")
    max_stages: int = Field(default=10, ge=1, le=50)
    max_batch_seconds: int = Field(default=900, ge=60, le=7200, description="Stages plus gaps")
    default_gap_seconds: int = Field(default=30, ge=0, le=300)
    max_memory_mib: int = Field(default=4096, ge=64, le=65536, description="Largest absolute memory stress")
    max_latency_ms: int = Field(default=5000, ge=1, le=60000, description="Largest added latency, jitter included")
    max_loss_percent: int = Field(default=50, ge=1, le=100, description="Largest packet loss")
    max_cpu_percent: int = Field(default=100, ge=1, le=100, description="Largest CPU stress, percent of one worker")


# ---------------------------------------------------------------------------
# Inject settings (real K8s chaos — kubeconfig / kubectl path)
# ---------------------------------------------------------------------------


_JUMP_HOST = re.compile(r"^(?:[A-Za-z0-9._-]{1,64}@)?[A-Za-z0-9.-]{1,253}(?::[0-9]{1,5})?$")


def _jump_hosts(value: list[str]) -> list[str]:
    """OpenSSH ProxyJump hops in order (e.g. a school gateway, then the cluster master)."""
    hops = [hop.strip() for hop in value if hop and hop.strip()]
    if len(hops) > 3 or any(not _JUMP_HOST.match(hop) for hop in hops):
        raise ValueError("Jump hosts are up to three user@host[:port] entries")
    return hops


class SshBastionSettings(BaseModel):
    """Optional OpenSSH local-forward when the API is not reachable directly."""

    enabled: bool = False
    jump_hosts: list[str] = Field(default_factory=list)

    @field_validator("jump_hosts")
    @classmethod
    def _hops(cls, value: list[str]) -> list[str]:
        return _jump_hosts(value)
    auto_on_api_fail: bool = True
    host: str | None = None
    user: str | None = None
    port: int = Field(default=22, ge=1, le=65535)
    identity_file: str | None = None
    remote_api_host: str = "127.0.0.1"
    remote_api_port: int = Field(default=6443, ge=1, le=65535)
    local_port: int = Field(default=0, ge=0, le=65535)
    skip_tls_verify: bool = False


class InjectSettings(BaseModel):
    """Remote Kubernetes inject via kubeconfig (Lens-parity API path)."""

    enabled: bool = False
    kubeconfig: str | None = None
    context: str | None = None
    default_namespace: str = "default"
    label_key: str = "app"
    dry_run: bool = False
    chaos_backend: Literal["chaosmesh", "delete_pod"] = "chaosmesh"
    # auto: official client first, kubectl subprocess fallback
    client: Literal["auto", "native", "kubectl"] = "auto"

    # --- START MODIFICATION ---
    @field_validator("label_key", mode="before")
    @classmethod
    def _normalize_label_key(cls, v: Any) -> str:
        """Heal GET→Save mask corruption (******); reject YAML-alias-breaking keys."""
        raw = "app" if v is None else str(v).strip() or "app"
        if set(raw) <= {"*"} or raw == "******":
            return "app"
        if "*" in raw or raw.startswith(("&", "!", "%", "@")):
            raise ValueError(
                f"inject.label_key {raw!r} is invalid for Kubernetes/YAML selectors; use e.g. 'app'"
            )
        return raw
    # --- END MODIFICATION ---

    # Primary experiment executor after CTK pivot
    executor: Literal["ctk", "kubectl"] = "ctk"
    kubectl_timeout_s: int = Field(default=30, ge=5, le=600)
    delete_force_on_timeout: bool = True
    prefer_self_expiring_chaos: bool = True
    managed_by_label: str = "chaosgen"
    ephemeral_label: str = "true"
    ssh_bastion: SshBastionSettings = Field(default_factory=SshBastionSettings)


# ---------------------------------------------------------------------------
# Connect settings (WS-1 stub — WS-2 wires GUI / validation)
# MS-D3a: named multi-instance profiles per driver (+ singleton mirror for runtime)
# ---------------------------------------------------------------------------

_PROFILE_NAME_RE = re.compile(r"^[\w .\-]{1,64}$", re.UNICODE)


class ProfileTelemetryEndpoints(BaseModel):
    """Each Connect profile names its own Prometheus / Loki instead of one global pair for every system."""

    prometheus_url: str | None = None
    loki_url: str | None = None
    # For an authenticated https Prometheus (e.g. a school observer gateway). The password is not stored here:
    # it goes to the secrets file through PUT /v1/telemetry/systems/{profile_id}/password.
    prometheus_username: str | None = None
    prometheus_ca_file: str | None = None
    prometheus_tls_server_name: str | None = None
    # The school gateway serves Loki with the same login and CA as Prometheus, under its own certificate name.
    loki_tls_server_name: str | None = None


def _new_profile_id() -> str:
    return uuid.uuid4().hex[:12]


def _validate_profile_name(name: str) -> str:
    trimmed = (name or "").strip()
    if not trimmed:
        raise ValueError("Connect profile name is required")
    if len(trimmed) > 64:
        raise ValueError("Connect profile name must be 1–64 characters")
    if not _PROFILE_NAME_RE.fullmatch(trimmed):
        raise ValueError(
            "Connect profile name may only contain letters, digits, space, '-', '_', '.'"
        )
    return trimmed


class DockerConnectSettings(BaseModel):
    host: str | None = None
    compose_file: str | None = None
    project_name: str | None = None


class BrokerConnectSettings(BaseModel):
    type: Literal["kafka", "redpanda", "rabbitmq", "nats"] | None = None
    bootstrap: str | None = None
    admin_api_url: str | None = None
    schema_registry_url: str | None = None
    auth_token_ref: str | None = None


class ToxiproxyConnectSettings(BaseModel):
    api_url: str | None = None


_K8S_NAME = re.compile(r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$")


class ProfileTunnelSettings(BaseModel):
    """On-demand SSH tunnel to the profile's in-cluster Prometheus (see modules/profile_tunnel.py).

    login_file is a path to a JSON file with jump_host and nodes; AIO reads it only to log in. It is not named
    *credential* on purpose: the settings API masks such keys, which would corrupt the path on save.
    """

    enabled: bool = False
    login_file: str | None = None
    node: str = "master"
    idle_minutes: int = Field(default=5, ge=1, le=60)
    observer_namespace: str = ""
    observer_service: str = "prometheus-query"
    observer_port: int = Field(default=443, ge=1, le=65535)
    # Forwarded to the Loki URL's port when the profile has one; empty turns the Loki forward off.
    loki_service: str = "loki-query"
    loki_port: int = Field(default=443, ge=1, le=65535)

    @field_validator("node")
    @classmethod
    def _node(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", value or ""):
            raise ValueError("Tunnel node is a plain name from the login file, e.g. master")
        return value

    @field_validator("observer_namespace", "observer_service", "loki_service")
    @classmethod
    def _k8s_name(cls, value: str) -> str:
        value = (value or "").strip()
        if value and not _K8S_NAME.fullmatch(value):
            raise ValueError("Observer namespace and service are Kubernetes names (lowercase, digits, '-')")
        return value


class MeshScopeSettings(BaseModel):
    """Where Prepare lets Chaos Mesh act on this profile's cluster. Empty = the chart defaults (whole cluster).

    namespaces: the controller handles chaos only in these (Chaos Mesh namespace filter; Prepare annotates them).
    daemon_nodes: chaos-daemon runs only on these nodes (hostname affinity).
    """

    namespaces: list[str] = Field(default_factory=list, max_length=16)
    daemon_nodes: list[str] = Field(default_factory=list, max_length=16)

    @field_validator("namespaces", "daemon_nodes", mode="before")
    @classmethod
    def _names(cls, value: Any) -> list[str]:
        items = value.split(",") if isinstance(value, str) else list(value or [])
        out: list[str] = []
        for item in items:
            name = str(item).strip()
            if not name:
                continue
            if not re.fullmatch(r"[a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?", name):
                raise ValueError(f"{name!r} is not a Kubernetes namespace or node name")
            if name not in out:
                out.append(name)
        return out


class KubernetesConnectSettings(BaseModel):
    kubeconfig: str | None = None
    context: str | None = None
    default_namespace: str = "default"
    ssh_bastion: SshBastionSettings = Field(default_factory=SshBastionSettings)


class KubernetesConnectProfile(KubernetesConnectSettings, ProfileTelemetryEndpoints):
    """MS-D3a named kubernetes instance (e.g. kube boutique / kube hotel)."""

    profile_id: str = Field(default_factory=_new_profile_id)
    name: str = "Default kubernetes"
    is_legacy_singleton: bool = False
    # MODIFIED: Lab Honesty S2 — architecture SOT on Connect profile
    architecture: ArchitectureType | None = None
    telemetry: HostTelemetrySettings = Field(default_factory=lambda: HostTelemetrySettings())
    tunnel: ProfileTunnelSettings = Field(default_factory=ProfileTunnelSettings)
    mesh: MeshScopeSettings = Field(default_factory=MeshScopeSettings)

    @model_validator(mode="after")
    def _name_ok(self) -> KubernetesConnectProfile:
        object.__setattr__(self, "name", _validate_profile_name(self.name))
        return self


class DockerConnectProfile(DockerConnectSettings, ProfileTelemetryEndpoints):
    profile_id: str = Field(default_factory=_new_profile_id)
    name: str = "Default docker"
    is_legacy_singleton: bool = False
    architecture: ArchitectureType | None = None

    @model_validator(mode="after")
    def _name_ok(self) -> DockerConnectProfile:
        object.__setattr__(self, "name", _validate_profile_name(self.name))
        return self


class BrokerConnectProfile(BrokerConnectSettings, ProfileTelemetryEndpoints):
    profile_id: str = Field(default_factory=_new_profile_id)
    name: str = "Default broker"
    is_legacy_singleton: bool = False
    architecture: ArchitectureType | None = None

    @model_validator(mode="after")
    def _name_ok(self) -> BrokerConnectProfile:
        object.__setattr__(self, "name", _validate_profile_name(self.name))
        return self


class ToxiproxyConnectProfile(ToxiproxyConnectSettings, ProfileTelemetryEndpoints):
    profile_id: str = Field(default_factory=_new_profile_id)
    name: str = "Default toxiproxy"
    is_legacy_singleton: bool = False
    architecture: ArchitectureType | None = None

    @model_validator(mode="after")
    def _name_ok(self) -> ToxiproxyConnectProfile:
        object.__setattr__(self, "name", _validate_profile_name(self.name))
        return self


# --- START MODIFICATION ---
# Lab Honesty S4: Target Host (bare_metal / cloud_vm) Connect profiles
class HostConnectSettings(BaseModel):
    hostname: str | None = None
    user: str | None = None
    port: int = 22
    key_path: str | None = None
    environment: Literal["bare_metal", "cloud_vm"] = "bare_metal"
    jump_hosts: list[str] = Field(default_factory=list)

    @field_validator("jump_hosts")
    @classmethod
    def _hops(cls, value: list[str]) -> list[str]:
        return _jump_hosts(value)


HostFault = Literal["cpu", "memory", "kill", "stop", "latency", "loss", "partition", "db_block", "db_pause", "db_stop",
                    "heap", "load", "load_ramp", "vm_stop"]


class HostTelemetryUnit(BaseModel):
    name: str = ""
    resources: Literal["node_exporter", "jvm_actuator", "container"] = "node_exporter"
    job: str = ""
    instance: str = ""
    namespace: str = ""  # Kubernetes profiles: the app's namespace label
    workload: str = ""   # container units: the Deployment or StatefulSet whose pods they read
    # Bare Metal fault target (docs/adr-bare-metal-fault-executor.md). A unit is protected, with no faults, until set.
    ssh_host: str = ""
    service: str = ""    # the systemd unit a fault targets, e.g. petclinic.service
    role: Literal["target", "protected"] = "protected"
    allowed_faults: list[HostFault] = Field(default_factory=list, max_length=10)


class HostTelemetryEntryPoint(BaseModel):
    name: str = ""
    # micrometer_http: the app's own Spring metrics. nginx_alloy: counters and a latency histogram that Alloy
    # derives from an nginx access log (Plan12 VM230); exclude_uri does not apply to it.
    kind: Literal["micrometer_http", "nginx_alloy"] = "micrometer_http"
    job: str = ""
    instance: str = ""
    namespace: str = ""
    exclude_uri: str = "/actuator.*"
    upstream: str = ""  # entry point this one forwards to, for network-path attribution


class HostTelemetryAccessLog(BaseModel):
    """A web server or gateway access log in Loki, read only as per-minute counts by HTTP status class."""

    name: str = ""
    namespace: str = ""   # Kubernetes: the app's namespace label
    container: str = ""   # Kubernetes: e.g. gateway
    host: str = ""        # native hosts: the host label
    service: str = ""     # native hosts: the service label
    status_field: str = "status"  # JSON field holding the HTTP status
    entry_point: str = ""  # metric entry point it fronts, for the cross-check


class HostLoadSettings(BaseModel):
    """Load faults (load, load_ramp): AIO itself sends GET requests to a unit's host through an SSH local forward to
    127.0.0.1:<remote_port> there. Fail-stop: the generator lives in the AIO process and ends at the planned time."""

    remote_port: int = Field(default=8080, ge=1, le=65535)
    paths: list[str] = Field(default_factory=lambda: ["/"], min_length=1, max_length=8)
    # Hard ceiling on the dose; raise it only after a step test showed the system holds the lower rate.
    max_rps: int = Field(default=5, ge=1, le=200)
    timeout_seconds: float = Field(default=5.0, gt=0, le=30)
    # Many-client surge: requests rotate over this many synthetic client ids, sent in client_header. The entry point
    # must key its per-client limits on that header (Plan12: nginx 127.0.0.1:8081), or every request is one client.
    clients: int = Field(default=1, ge=1, le=1000)
    client_header: str = Field(default="", pattern=r"^(X-[A-Za-z0-9-]{1,40})?$")

    @field_validator("paths")
    @classmethod
    def _paths(cls, value: list[str]) -> list[str]:
        for path in value:
            if not re.fullmatch(r"/[A-Za-z0-9._~!$&'()*+,;=:@%/?-]{0,200}", path):
                raise ValueError(f"load path {path!r} must start with / and hold only URL path characters")
        return value


class HostProxmoxSettings(BaseModel):
    """VM power faults (vm_stop): AIO calls the Proxmox API with a token that should hold only VM.PowerMgmt and
    VM.Audit on the target VMs. The token secret is saved write-only (PUT .../proxmox-token), never here."""

    api_url: str = ""          # e.g. https://pve.example:8006
    node: str = ""             # Proxmox node name
    token_id: str = ""         # user@realm!tokenname
    verify_tls: bool = True
    vmids: dict[str, int] = Field(default_factory=dict, max_length=16)  # unit ssh_host -> VM id

    @field_validator("vmids")
    @classmethod
    def _vmids(cls, value: dict[str, int]) -> dict[str, int]:
        for host, vmid in value.items():
            if not 100 <= vmid <= 999_999_999:
                raise ValueError(f"VM id {vmid} for {host} is outside Proxmox's range 100-999999999")
        if len(set(value.values())) != len(value):
            raise ValueError("two hosts map to the same VM id")
        return value


class HostTelemetrySettings(BaseModel):
    """Analysis setup of a Bare Metal or Kubernetes Connect profile (see system_profiles.from_connect_profile).

    Saved as typed; the full check runs when the profile is listed or analysed, so a half-filled form saves.
    """
    enabled: bool = False
    scrape_interval_seconds: int = 15
    rate_window: Literal["1m", "2m", "5m"] = "1m"
    retention_days: int = 7
    baseline_hours: int = 2
    error_floor_per_minute: float = 0.5
    # Fixed SLO limits on the entry points, applied whatever the baseline says: a system that is unstable all the
    # time has an unstable baseline too, so relative limits alone would call its normal state "no impact". None: off.
    slo_latency_p95_ms: float | None = Field(default=None, gt=0, le=60000)
    slo_errors_per_minute: float | None = Field(default=None, gt=0, le=6000)
    units: list[HostTelemetryUnit] = Field(default_factory=list, max_length=16)
    entry_points: list[HostTelemetryEntryPoint] = Field(default_factory=list, max_length=4)
    access_logs: list[HostTelemetryAccessLog] = Field(default_factory=list, max_length=4)
    blind_spots: list[str] = Field(default_factory=list, max_length=8)
    # Bare Metal faults: longest fault AIO may plan; the host wrapper's own allow list caps it again.
    max_fault_seconds: int = Field(default=120, ge=10, le=600)
    # The run reverts early when any entry point's server-error share stays above this for two minutes.
    abort_error_percent: float = Field(default=5.0, gt=0, le=100)
    load: HostLoadSettings = Field(default_factory=HostLoadSettings)
    proxmox: HostProxmoxSettings = Field(default_factory=HostProxmoxSettings)


class HostTunnelSettings(BaseModel):
    """On-demand OpenSSH tunnel from a Bare Metal profile to the Prometheus (and Loki) on its own host.

    Logs in with the profile's hostname, user, key path and jump hosts, and forwards the local port of the
    profile's Prometheus / Loki URL to 127.0.0.1:<port> as seen from that host.
    """

    enabled: bool = False
    idle_minutes: int = Field(default=5, ge=1, le=60)
    prometheus_port: int = Field(default=9090, ge=1, le=65535)
    # Loki's query port, not its push port: Plan12's VM232 serves queries on 127.0.0.1:3101 (3100 is push-only).
    loki_port: int = Field(default=3101, ge=1, le=65535)


class HostConnectProfile(HostConnectSettings, ProfileTelemetryEndpoints):
    profile_id: str = Field(default_factory=_new_profile_id)
    name: str = "Default host"
    is_legacy_singleton: bool = False
    architecture: ArchitectureType | None = None
    telemetry: HostTelemetrySettings = Field(default_factory=HostTelemetrySettings)
    tunnel: HostTunnelSettings = Field(default_factory=HostTunnelSettings)

    @model_validator(mode="before")
    @classmethod
    def _lift_telemetry_url(cls, data: Any) -> Any:
        # The analysis block briefly held its own Prometheus URL; it is now the profile's URL.
        if isinstance(data, dict) and isinstance(data.get("telemetry"), dict):
            legacy = data["telemetry"].get("prometheus_url")
            if legacy and not data.get("prometheus_url"):
                data = {**data, "prometheus_url": legacy}
        return data

    @model_validator(mode="after")
    def _name_ok(self) -> HostConnectProfile:
        object.__setattr__(self, "name", _validate_profile_name(self.name))
        return self
# --- END MODIFICATION ---


def _singleton_configured_k8s(k: KubernetesConnectSettings) -> bool:
    return bool((k.kubeconfig or "").strip() or (k.context or "").strip())


def _singleton_configured_docker(d: DockerConnectSettings) -> bool:
    return bool((d.host or "").strip() or (d.compose_file or "").strip())


def _singleton_configured_broker(b: BrokerConnectSettings) -> bool:
    return bool((b.bootstrap or "").strip() or (b.admin_api_url or "").strip())


def _singleton_configured_toxi(t: ToxiproxyConnectSettings) -> bool:
    return bool((t.api_url or "").strip())


def _singleton_configured_host(h: HostConnectSettings) -> bool:
    return bool((h.hostname or "").strip())


def _unique_names(profiles: list[Any], driver: str) -> None:
    seen: set[str] = set()
    for p in profiles:
        key = str(getattr(p, "name", "")).strip().casefold()
        if key in seen:
            raise ValueError(f"Duplicate connect profile name under {driver}: {p.name!r}")
        seen.add(key)


def _pick_active(profiles: list[Any], active_id: str | None) -> Any | None:
    if not profiles:
        return None
    if active_id:
        for p in profiles:
            if p.profile_id == active_id:
                return p
    for p in profiles:
        if getattr(p, "is_legacy_singleton", False):
            return p
    return profiles[0]


class ConnectSettings(BaseModel):
    """
    Runtime connect (form-first).

    MS-D3a: ``*_profiles`` are first-class named instances. Singleton fields
    (``kubernetes``, ``docker``, …) remain the **active runtime mirror** used by
    probes / inject / routing — kept in sync from the active profile.
    """

    kubernetes: KubernetesConnectSettings = Field(default_factory=KubernetesConnectSettings)
    docker: DockerConnectSettings = Field(default_factory=DockerConnectSettings)
    broker: BrokerConnectSettings = Field(default_factory=BrokerConnectSettings)
    toxiproxy: ToxiproxyConnectSettings = Field(default_factory=ToxiproxyConnectSettings)
    host: HostConnectSettings = Field(default_factory=HostConnectSettings)

    # MODIFIED: MS-D3a named multi-instance profiles
    kubernetes_profiles: list[KubernetesConnectProfile] = Field(default_factory=list)
    docker_profiles: list[DockerConnectProfile] = Field(default_factory=list)
    broker_profiles: list[BrokerConnectProfile] = Field(default_factory=list)
    toxiproxy_profiles: list[ToxiproxyConnectProfile] = Field(default_factory=list)
    host_profiles: list[HostConnectProfile] = Field(default_factory=list)
    active_kubernetes_profile_id: str | None = None
    active_docker_profile_id: str | None = None
    active_broker_profile_id: str | None = None
    active_toxiproxy_profile_id: str | None = None
    active_host_profile_id: str | None = None

    @model_validator(mode="after")
    def _migrate_and_sync_profiles(self) -> ConnectSettings:
        # --- kubernetes ---
        if not self.kubernetes_profiles and _singleton_configured_k8s(self.kubernetes):
            self.kubernetes_profiles = [
                KubernetesConnectProfile(
                    profile_id=_new_profile_id(),
                    name=(self.kubernetes.context or "Default kubernetes").strip()
                    or "Default kubernetes",
                    is_legacy_singleton=True,
                    kubeconfig=self.kubernetes.kubeconfig,
                    context=self.kubernetes.context,
                    default_namespace=self.kubernetes.default_namespace,
                    ssh_bastion=self.kubernetes.ssh_bastion,
                )
            ]
            self.active_kubernetes_profile_id = self.kubernetes_profiles[0].profile_id
        _unique_names(self.kubernetes_profiles, "kubernetes")
        if self.kubernetes_profiles and not any(
            p.is_legacy_singleton for p in self.kubernetes_profiles
        ):
            # First profile keeps bare-id alias ownership when upgrading N=1→N≥2
            # only if none flagged yet — prefer earliest by list order if sole pre-existed.
            if len(self.kubernetes_profiles) == 1:
                self.kubernetes_profiles[0].is_legacy_singleton = True
        active_k = _pick_active(self.kubernetes_profiles, self.active_kubernetes_profile_id)
        if active_k is not None:
            self.active_kubernetes_profile_id = active_k.profile_id
            self.kubernetes = KubernetesConnectSettings(
                kubeconfig=active_k.kubeconfig,
                context=active_k.context,
                default_namespace=active_k.default_namespace,
                ssh_bastion=active_k.ssh_bastion,
            )

        # --- docker ---
        if not self.docker_profiles and _singleton_configured_docker(self.docker):
            self.docker_profiles = [
                DockerConnectProfile(
                    profile_id=_new_profile_id(),
                    name="Default docker",
                    is_legacy_singleton=True,
                    host=self.docker.host,
                    compose_file=self.docker.compose_file,
                    project_name=self.docker.project_name,
                )
            ]
            self.active_docker_profile_id = self.docker_profiles[0].profile_id
        _unique_names(self.docker_profiles, "docker")
        if self.docker_profiles and not any(p.is_legacy_singleton for p in self.docker_profiles):
            if len(self.docker_profiles) == 1:
                self.docker_profiles[0].is_legacy_singleton = True
        active_d = _pick_active(self.docker_profiles, self.active_docker_profile_id)
        if active_d is not None:
            self.active_docker_profile_id = active_d.profile_id
            self.docker = DockerConnectSettings(
                host=active_d.host,
                compose_file=active_d.compose_file,
                project_name=active_d.project_name,
            )

        # --- broker ---
        if not self.broker_profiles and _singleton_configured_broker(self.broker):
            self.broker_profiles = [
                BrokerConnectProfile(
                    profile_id=_new_profile_id(),
                    name="Default broker",
                    is_legacy_singleton=True,
                    type=self.broker.type,
                    bootstrap=self.broker.bootstrap,
                    admin_api_url=self.broker.admin_api_url,
                    schema_registry_url=self.broker.schema_registry_url,
                    auth_token_ref=self.broker.auth_token_ref,
                )
            ]
            self.active_broker_profile_id = self.broker_profiles[0].profile_id
        _unique_names(self.broker_profiles, "broker")
        if self.broker_profiles and not any(p.is_legacy_singleton for p in self.broker_profiles):
            if len(self.broker_profiles) == 1:
                self.broker_profiles[0].is_legacy_singleton = True
        active_b = _pick_active(self.broker_profiles, self.active_broker_profile_id)
        if active_b is not None:
            self.active_broker_profile_id = active_b.profile_id
            self.broker = BrokerConnectSettings(
                type=active_b.type,
                bootstrap=active_b.bootstrap,
                admin_api_url=active_b.admin_api_url,
                schema_registry_url=active_b.schema_registry_url,
                auth_token_ref=active_b.auth_token_ref,
            )

        # --- toxiproxy ---
        if not self.toxiproxy_profiles and _singleton_configured_toxi(self.toxiproxy):
            self.toxiproxy_profiles = [
                ToxiproxyConnectProfile(
                    profile_id=_new_profile_id(),
                    name="Default toxiproxy",
                    is_legacy_singleton=True,
                    api_url=self.toxiproxy.api_url,
                )
            ]
            self.active_toxiproxy_profile_id = self.toxiproxy_profiles[0].profile_id
        _unique_names(self.toxiproxy_profiles, "toxiproxy")
        if self.toxiproxy_profiles and not any(
            p.is_legacy_singleton for p in self.toxiproxy_profiles
        ):
            if len(self.toxiproxy_profiles) == 1:
                self.toxiproxy_profiles[0].is_legacy_singleton = True
        active_t = _pick_active(self.toxiproxy_profiles, self.active_toxiproxy_profile_id)
        if active_t is not None:
            self.active_toxiproxy_profile_id = active_t.profile_id
            self.toxiproxy = ToxiproxyConnectSettings(api_url=active_t.api_url)

        # --- host (bare_metal / cloud_vm) ---
        if not self.host_profiles and _singleton_configured_host(self.host):
            self.host_profiles = [
                HostConnectProfile(
                    profile_id=_new_profile_id(),
                    name="Default host",
                    is_legacy_singleton=True,
                    hostname=self.host.hostname,
                    user=self.host.user,
                    port=self.host.port,
                    key_path=self.host.key_path,
                    environment=self.host.environment,
                )
            ]
            self.active_host_profile_id = self.host_profiles[0].profile_id
        _unique_names(self.host_profiles, "host")
        if self.host_profiles and not any(p.is_legacy_singleton for p in self.host_profiles):
            if len(self.host_profiles) == 1:
                self.host_profiles[0].is_legacy_singleton = True
        active_h = _pick_active(self.host_profiles, self.active_host_profile_id)
        if active_h is not None:
            self.active_host_profile_id = active_h.profile_id
            self.host = HostConnectSettings(
                hostname=active_h.hostname,
                user=active_h.user,
                port=active_h.port,
                key_path=active_h.key_path,
                environment=active_h.environment,
            )

        return self


# ---------------------------------------------------------------------------
# History settings (P5 — SQLite History Loop)
# ---------------------------------------------------------------------------


class HistorySettings(BaseModel):
    """SQLite analytics history (not runtime SOT — see P5 plan §0)."""

    enabled: bool = True
    db_path: str | None = None
    async_writes: bool = True


# ---------------------------------------------------------------------------
# Evaluation settings (CTK / expectation fallback)
# ---------------------------------------------------------------------------


class EvaluationSettings(BaseModel):
    """
    Operational verdict defaults for CTK runs without per-experiment criteria.

    fallback_criteria_path: explicit YAML/JSON (repo-relative or absolute).
    When unset, resolver picks lab-boutique vs production demo from Prom URL.
    """

    # --- START MODIFICATION ---
    # Explicit path preferred for demo honesty; None → auto (lab URL heuristic).
    fallback_criteria_path: str | None = None
    # Host/IP fragments that mark the thesis boutique lab (Prom/Loki hints).
    lab_url_markers: list[str] = Field(
        default_factory=lambda: ["10.50.1.220"]
    )
    # MODIFIED: explicit per-target SLO checks for AI and fallback scenarios.
    # Keys are namespace/name (preferred) or name when globally unique.
    target_criteria: dict[str, dict[str, Any]] = Field(default_factory=dict)

    @field_validator("target_criteria")
    @classmethod
    def _validate_target_criteria(cls, profiles: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        from chaosgen.advisor.catalog_promoter import validate_acceptance_criteria

        for target, criteria in profiles.items():
            if not target.strip() or not isinstance(criteria, dict):
                raise ValueError("evaluation.target_criteria requires named target mappings")
            errors = validate_acceptance_criteria(criteria)
            if errors:
                raise ValueError(f"evaluation.target_criteria[{target!r}]: {'; '.join(errors)}")
            if not (criteria.get("http_health") or criteria.get("expectations") or criteria.get("prometheus")):
                raise ValueError(f"evaluation.target_criteria[{target!r}] has no probe")
        return profiles

    def criteria_for(self, *, namespace: str, name: str) -> dict[str, Any] | None:
        # MODIFIED: prefer an exact namespace/name match; copy to keep scenarios independent.
        from copy import deepcopy

        criteria = self.target_criteria.get(f"{namespace}/{name}") or self.target_criteria.get(name)
        return deepcopy(criteria) if criteria else None
    # --- END MODIFICATION ---


# ---------------------------------------------------------------------------
# Top-level settings
# ---------------------------------------------------------------------------


class ChaosGenSettings(BaseModel):
    hints: UserHints = Field(default_factory=UserHints)
    # Audit actor identity (A8): prompted once, then persisted. Never defaulted
    # silently — an unattributable audit trail defeats the audit log.
    operator_name: str | None = None
    llm_provider: str = "ollama"
    llm_model: str | None = None
    developer_mode: bool = False
    telemetry: TelemetrySettings = Field(default_factory=TelemetrySettings)
    anomaly: AnomalySettings = Field(default_factory=AnomalySettings)
    features: FeatureSettings = Field(default_factory=FeatureSettings)
    ingest: IngestSettings = Field(default_factory=IngestSettings)
    advisor: AdvisorSettings = Field(default_factory=AdvisorSettings)
    ranking: RankingSettings = Field(default_factory=RankingSettings)
    safety: SafetySettings = Field(default_factory=SafetySettings)
    batch: BatchSettings = Field(default_factory=BatchSettings)
    inject: InjectSettings = Field(default_factory=InjectSettings)
    connect: ConnectSettings = Field(default_factory=ConnectSettings)
    gatekeeper: GatekeeperSettings = Field(default_factory=GatekeeperSettings)
    history: HistorySettings = Field(default_factory=HistorySettings)
    # MODIFIED: CTK Evaluation fallback criteria (lab vs production-scale)
    evaluation: EvaluationSettings = Field(default_factory=EvaluationSettings)

    @model_validator(mode="after")
    def _sync_arch_from_primary_connect(self) -> ChaosGenSettings:
        """Lab Honesty S2: stamp global hints.architecture onto profiles once; sync back from Primary."""
        arch = self.hints.architecture
        conn = self.connect
        buckets = (
            conn.kubernetes_profiles,
            conn.docker_profiles,
            conn.broker_profiles,
            conn.toxiproxy_profiles,
            conn.host_profiles,
        )
        if arch is not None:
            for profiles in buckets:
                for p in profiles:
                    if getattr(p, "architecture", None) is None:
                        object.__setattr__(p, "architecture", arch)

        # Prefer env-derived primary for hints sync
        from chaosgen.config.infra_id import resolve_infra_id_from_settings

        infra = resolve_infra_id_from_settings(self)
        if infra and infra.startswith("connect-") and ":" in infra:
            driver, pid = infra.split(":", 1)
            driver = driver.replace("connect-", "", 1)
            profiles = getattr(conn, f"{driver}_profiles", None) or []
            for p in profiles:
                if p.profile_id == pid and getattr(p, "architecture", None) is not None:
                    self.hints.architecture = p.architecture
                    break
        return self


# ---------------------------------------------------------------------------
# Secret-leak guard
# ---------------------------------------------------------------------------


class InlineSecretError(ValueError):
    """Raised when settings.yaml appears to contain an inline secret value."""


def _check_no_inline_secrets(raw: dict[str, Any]) -> None:
    """
    Scan raw YAML dict for values that look like pasted secrets.
    Raises InlineSecretError if suspicious content is found.
    """
    for hint in raw.get("hints", {}).get("observability", []):
        auth = hint.get("auth", {})
        for field in _REF_FIELDS:
            val = auth.get(field)
            if not val or not isinstance(val, str):
                continue
            if _SECRET_PATTERNS.match(val):
                raise InlineSecretError(
                    f"settings.yaml field 'auth.{field}' value starts with a known "
                    f"secret prefix. Store the secret in .env via "
                    f"`chaosgen config set-key <NAME> <VALUE>` and put only "
                    f"the key name (e.g. 'PROMETHEUS_TOKEN') in settings.yaml."
                )
            if len(val) > _INLINE_SECRET_LENGTH_THRESHOLD:
                raise InlineSecretError(
                    f"settings.yaml field 'auth.{field}' value is {len(val)} chars long, "
                    f"which looks like an inline secret. Store it in .env and reference "
                    f"the key name here instead."
                )


# ---------------------------------------------------------------------------
# I/O
# ---------------------------------------------------------------------------


def load_settings(path: str | None = None) -> ChaosGenSettings:
    """
    Load settings from YAML. Falls back to defaults if file doesn't exist or is invalid.
    Runs secret-leak guard before parsing into Pydantic models.
    """
    settings_path = SETTINGS_FILE if path is None else __import__("pathlib").Path(path)

    if not settings_path.exists():
        logger.debug("No settings file at %s — using defaults", settings_path)
        return ChaosGenSettings()

    try:
        raw = yaml.safe_load(settings_path.read_text(encoding="utf-8")) or {}
        _check_no_inline_secrets(raw)
        return ChaosGenSettings.model_validate(raw)
    except Exception as e:
        logger.warning(
            "Failed to load settings from %s due to: %s. Falling back to default settings.",
            settings_path,
            e,
        )
        return ChaosGenSettings()


def save_settings(settings: ChaosGenSettings, path: str | None = None) -> None:
    """Persist settings to YAML."""
    settings_path = SETTINGS_FILE if path is None else __import__("pathlib").Path(path)
    ensure_config_dir()
    data = settings.model_dump(mode="json", exclude_none=True)
    settings_path.write_text(
        yaml.dump(data, default_flow_style=False, sort_keys=False),
        encoding="utf-8",
    )
    logger.info("Settings saved to %s", settings_path)
