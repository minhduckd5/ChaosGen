/** Legacy Step 3 review payload from POST /v1/telemetry/analyze. */

export type FrozenAnalysis = {
  stage: string;
  bundle: string;
  primary_detector: string;
  reference_reason: string;
  approval_sha256: string;
  manifest_sha256: string;
  switching_status: string;
  coverage_ratio: number;
  scoreable_rows: number;
  unknown_rows: number;
  flagged_row_definition: string;
  limits: string;
  selection_status: string;
  scores?: Array<{
    service: string;
    bin_start: number;
    detectors: Record<string, { score: number | null; flagged: boolean | null }>;
    cluster_id: number | null;
  }>;
  agreement: Array<{ detector: string; flagged: number; overlap: Record<string, number> }>;
  clustering: { label?: string; status: string; reason: string; flagged_rows: number;
    groups: Array<{ cluster_id: number; rows: number; services: string[] }> };
};

export type TimelinePoint = {
  t: string;
  score: number;
  cluster: number;
  anomalous: boolean;
  breakBefore?: boolean;
};

export type AnomalyRow = {
  service_name: string;
  severity: number;
  time_window: string;
  source_cluster_id: number;
  error_pattern?: string | null;
  top_features: Array<{ name: string; z: number }>;
};

export type GatekeeperRow = {
  cluster: string;
  verdict: string;
  frequency: string;
  severity: string;
  log: string;
  service: string;
  describe: string;
  downstream: string;
  rationale: string;
  actionability_reason?: string;
};

export type DescriptionRow = {
  title: string;
  root_cause_hypothesis: string;
  repro_steps: string[];
  blast_radius_estimate: string;
  suggested_fault_type: string;
  confidence: number;
  source_incident_id: number;
  knowledge_state: string;
  fallback: boolean;
  failure_reason?: string | null;
};

export type ScenarioReviewRow = {
  scenario_id?: string;
  index: number;
  name: string;
  target?: string | null;
  namespace?: string | null;
  fault_types: string[];
  sci: number | null;
  confidence: number | null;
  hypothesis?: string | null;
  cluster_id?: number | null;
};

export type CompileResultRow = {
  candidate_id: number;
  status: string;
  reason: string;
  scenario_name?: string | null;
  target_name?: string | null;
  target_namespace?: string | null;
  fault_type?: string | null;
  source_fingerprint?: string | null;
  setup_requirement_id?: string | null;
};

export type AnalyzeReview = {
  review_id?: string;
  synthetic_demo?: boolean;
  analysis_mode?: 'adaptive' | 'selected' | 'frozen';
  frozen_analysis?: FrozenAnalysis;
  source_capture?: { filename: string; analyzed_at: string };
  live_model_decision?: { mode: string; model: string | null; reason: string; catalog: string };
  model_decision?: {
    bundle_id: string;
    reason: string;
    profile: string;
    coverage_ratio: number | null;
    unknown_entities: string[];
  };
  summary: {
    source_label: string;
    lookback_hours: number;
    window_start: string | null;
    window_end: string | null;
    metric_series: number;
    total_samples: number;
    log_streams: number;
    feature_rows: number;
    clustering_label: string;
    anomalies_found: number;
    gatekeeper_line: string;
    empty_help: string | null;
    model_requested?: string | null;
    model_effective?: string;
    model_fallback_reason?: string | null;
    ingest_mode?: string;
    // MODIFIED: G1 exposes the collection quality decision used to allow/block analysis.
    telemetry_quality?: {
      passed: boolean;
      reason: string;
      coverage_ratio: number;
      query_count: number;
      successful_queries: number;
      empty_queries: number;
      failed_queries: number;
      partial_queries: number;
      truncated_queries: number;
      raw_log_sample_truncated?: boolean;
      policy_id: string;
      // MODIFIED: Discovery quality does not certify causal evidence.
      causal_passed?: boolean;
      causal_reasons?: string[];
      policy_version?: string;
      policy_hash?: string | null;
      data_quality_confidence?: number;
    };
  };
  anomalies: AnomalyRow[];
  clusters: Array<{
    cluster_id: number;
    severity: string;
    affected_services: string[];
    sample_count: number;
    dominant_features: Array<{ name: string; z: number }>;
  }>;
  timeline: TimelinePoint[];
  gatekeeper: GatekeeperRow[];
  descriptions: DescriptionRow[];
  compile_results?: CompileResultRow[];
  scenarios: ScenarioReviewRow[];
};

export const ANALYZE_REVIEW_KEY = ['analyze-telemetry-review'] as const;
