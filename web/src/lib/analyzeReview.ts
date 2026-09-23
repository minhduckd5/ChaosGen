/** Legacy Step 3 review payload from POST /v1/telemetry/analyze. */

export type TimelinePoint = {
  t: string;
  score: number;
  cluster: number;
  anomalous: boolean;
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

export type AnalyzeReview = {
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
  scenarios: ScenarioReviewRow[];
};

export const ANALYZE_REVIEW_KEY = ['analyze-telemetry-review'] as const;
