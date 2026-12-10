type Sample = { value: number; minute_end: number };
export type CitedMeasurement = Sample & { signal: string; unit: string; evidence_id: string;
  historical_position: 'above' | 'below' | 'inside' | 'unavailable' };

// At most 240 [minute_end, value] buckets; each holds the bucket's highest sample, null for no usable minute.
export type SignalSeries = { bucket_minutes: number; aggregation: 'max'; points: [number, number | null][] };

type SignalSummary = {
  unit: string;
  usable_minutes: number;
  expected_minutes: number;
  median: number | null;
  minimum: Sample | null;
  peak: Sample | null;
  baseline_comparison: { status: string; p05?: number; p95?: number; reference_high?: number | null; outside_minutes?: number };
  series?: SignalSeries;   // absent in results saved before the chart existed
};

type Service = { namespace: string; service: string };
type ImpactWindow = { service: string; signal: string; first_minute_end: number; last_minute_end: number;
  minutes: number; peak: number; baseline_p95: number | null; material_limit: number; limit_source?: 'baseline' | 'slo' };
export type UserImpact = {
  status: 'evaluated' | 'no_baseline' | 'no_observations';
  evaluated_signals: string[];
  unobserved_signals: string[];
  windows: ImpactWindow[];
  workload: { status: 'comparable' | 'different' | 'unknown' };
  baseline_screen?: { rule: string; error_floor: number; excluded_minutes: number; experiment_minutes?: number };
  // Baseline minutes that already broke the profile's fixed SLO: the "normal" was itself failing.
  baseline_over_slo?: { service: string; signal: string; minutes: number; of: number; slo: number }[];
};
export type BaselineExperiments = { minutes: number; runs: { run_id: string; start: number; end: number; closed: boolean }[] };
export type PodEvent = { kind: 'restart' | 'replacement'; minute_end: number; pod: string; count?: number };
type PodLifecycle = { status: 'evaluated' | 'not_collected'; pods_seen?: number; events?: PodEvent[];
  event_count?: number; baseline_event_count?: number };
// Frequency (UTC days, then merged impact incidents) before severity (impact peak/limit, restarts, resource peak/limit).
export type EvidenceStrength = { days: number; incidents: number; impact_overshoot: number; lifecycle_events: number;
  resource_overshoot: number | null };
type EvidenceTriage = {
  // The gatekeeper: real and chronic may lead to an experiment. 'eligible' is how results saved before 2026-12-10 say real.
  verdict: 'noise' | 'transient' | 'real' | 'chronic' | 'eligible' | 'unknown';
  reason: 'comparable_samples_within_range' | 'deviation_needs_corroboration' | 'incomplete_comparison'
    | 'deviation_with_user_impact' | 'deviation_with_recurring_user_impact' | 'deviation_without_user_impact' | 'isolated_excursions_only';
  baseline_pod_binding: 'same_pod' | 'different_or_unverified';
  workload_match: 'unverified' | 'comparable' | 'different' | 'unknown';
  impact: 'unknown' | 'observed' | 'none_observed';
  experiment_eligible: boolean;
  attribution?: 'temporal_overlap_only' | 'not_established';
  corroborating_impact?: ImpactWindow[];
  deviations: { signal: string; outside_minutes: number; episodes: number; longest_episode_minutes: number;
    below_p05_by: number; above_p95_by: number; unit: string }[];
  common_cause_suspected?: boolean;
  evidence_strength?: EvidenceStrength;   // real and chronic rows only; absent in results saved before ranking
  isolated_excursions?: { signal: string; outside_minutes: number; longest_episode_minutes: number; unit: string }[];
};
type Assessment = 'expected' | 'unusual' | 'insufficient_evidence';
type InspectionService = Service & {
  status: string;
  reason?: string;
  assessment?: Assessment;
  evidence?: CitedMeasurement[];
  baseline_deviations: CitedMeasurement[];
  rejected_assessment?: { assessment: Assessment; reason: string; evidence: CitedMeasurement[] };
};

// Gateway access log (Loki counts) against the metric entry point it fronts, over the observation window.
export type LogCrossCheck = {
  access_log: string;
  entry_point: string | null;
  status: 'agree' | 'disagree' | 'metrics_missing' | 'logs_missing' | 'not_paired';
  log_requests_per_second: number | null;
  metric_requests_per_second: number | null;
  error_rate_minutes_only_in_logs: number | null;
  client_error_rate_minutes_only_in_logs: number | null;
};

// A proxy entry point's latency impact window against the upstream it forwards to (http_evidence.network_paths).
export type NetworkPathFinding = {
  caller: string;
  callee: string;
  status: 'path_suspected' | 'unit_candidate' | 'callee_slow' | 'callee_unknown' | 'proxy_internal';
  first_minute_end: number;
  last_minute_end: number;
  caller_peak: number;
  callee_peak: number | null;
  caller_upstream_peak?: number | null;   // the caller's own upstream time (nginx), when it reports one
  units: string[];
};

export type EvidenceResult = {
  analysis_mode: 'evidence';
  report: {
    observation_start: number;
    observation_end: number;
    resource_scope?: string;   // 'pod' (Kubernetes) or 'host' (bare-metal units)
    baseline_capture_sha256: string[];
    baseline_experiments?: BaselineExperiments;
    unavailable_inputs: string[];
    log_cross_check?: LogCrossCheck[];
    network_paths?: NetworkPathFinding[];
    user_impact?: UserImpact | null;
    correlated_deviations?: Record<string, { services: string[]; of: number }>;
    eligible_ranking?: (Service & EvidenceStrength & { rank: number; common_cause_suspected: boolean })[];
    services: (Service & { signals: Record<string, SignalSummary>; triage?: EvidenceTriage; kubernetes_namespace?: string;
      pod_lifecycle?: PodLifecycle })[];
  };
  // host systems: whether a real anomaly started automatic scenario generation (proposals go to Pending approvals)
  auto_generate?: { status: 'started' | 'skipped' | 'not_available' | 'off' | 'known'; reason?: string; anomalies?: number; started_at?: number;
    catalog?: import('./hostFaults').CatalogLookup };
  inspection_status: 'not_requested' | 'unconfigured' | 'unavailable' | 'complete' | 'partial' | 'no_services';
  inspection: { services: InspectionService[]; usage: { requests: number; reserved_tokens: number } } | null;
};

export type LiveWindow = {
  observation_start: number;
  observation_end: number;
  baseline_start: number;
  baseline_end: number;
  source: string;
  mode: string;
  window_kind?: 'lookback' | 'specific';
  baseline_kind?: 'lookback' | 'fixed';
};
