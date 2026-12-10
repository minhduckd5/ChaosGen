export type FsmState =
  | 'idle'
  | 'pending_approval'
  | 'steady_state_check'
  | 'injecting'
  | 'verifying'
  | 'rollback'
  | 'unknown';

export type Outcome = 'PASS' | 'FAIL' | 'PARTIAL' | 'NO_TARGET' | 'INCONCLUSIVE';

export type QueueStage = 'approval' | 'queued';

export interface PendingExperiment {
  queue?: QueueStage;
  scenario_id?: string;
  index?: number;
  name: string;
  target: string;
  namespace?: string;
  fault_types: string[];
  fault_details?: string[];
  automatic_abort?: boolean;
  origin: 'ai_advisor' | 'catalog';
  confidence?: number | null;
  hypothesis?: string | null;
  sci_score?: number | null;
  consumed: boolean;
  // MODIFIED: MS-D2 — display filter tag (G2=A unchanged)
  infra_id?: string | null;
  // Lab Mesh PR2
  readiness_state?: string | null;
  readiness_reasons?: string[];
  arm_allowed?: boolean;
  batch?: { name: string; content_id: string; queue_id?: string; stage: number; step: number; mode: 'chain' | 'parallel'; steps_total: number; stages_total?: number; gap_seconds?: number } | null;
}

export interface PendingResponse {
  state: FsmState;
  count: number;
  pending: PendingExperiment[];
  // MODIFIED: MS-Q1 — Settings Active inject infra_id (mismatch vs per-item pin)
  active_infra_id?: string | null;
}

export interface TargetInventory {
  profile: string;
  default_namespace: string;
  scope: 'cluster' | 'namespace';
  namespaces: Record<string, { name: string; role: string | null; blocked: boolean; has_check: boolean; has_abort: boolean; containers?: string[] }[]>;
}

export interface ExperimentRun {
  run_id: string;
  name: string;
  actor: string;
  path_used: string;
  started_at: string;
  finished_at?: string | null;
  outcome?: Outcome | string | null;
  status: 'RUNNING' | 'COMPLETED' | 'HALTED' | string;
  duration_seconds?: number | null;
  notes?: string | null;
  // MODIFIED: MS-D2 — display filter tag (G2=A unchanged)
  infra_id?: string | null;
  halted?: boolean;
  /** What users felt, from cached run-window evidence only; absent when the run has no verdict to rate. */
  resilience?: { class: string; reason?: string | null } | null;
}

export interface AuditEvent {
  event_id: string;
  schema_version: number;
  timestamp: string;
  actor: string;
  event_type: string;
  path_used: string;
  run_id?: string | null;
  experiment_name?: string | null;
  outcome?: string | null;
  notes?: string | null;
  blast_radius_ref?: {
    max_affected_nodes?: number;
    blocked_namespaces?: string[];
    blocked_services?: string[];
    validation_ok?: boolean;
  } | null;
  criteria_ref?: {
    kind?: string;
    path_or_id?: string;
    summary?: string;
  } | null;
  target_cluster_context?: {
    cluster_type?: string;
    node_count?: number;
    namespace?: string;
  } | null;
}

export interface AuditSummary {
  all: number;
  total: number;
  pass: number;
  fail: number;
  partial: number;
  no_target: number;
  inconclusive: number;
  success: number;
  failure: number;
  aborted: number;
  blocked: number;
}

export interface TelemetryCheckResponse {
  prometheus: {
    url?: string;
    connected: boolean;
    message: string;
  };
  loki: {
    url?: string;
    connected: boolean;
    message: string;
  };
}

export interface ActiveRunInfo {
  run_id?: string | null;
  name?: string | null;
  target?: string | null;
  namespace?: string | null;
  fault_types?: string[];
  elapsed_seconds?: number | null;
  // MODIFIED: MS-D2 — display filter tag (G2=A unchanged)
  infra_id?: string | null;
}

export interface StatusResponse {
  state: FsmState;
  active_experiment?: string | null;
  current_phase?: string | null;
  pending_count?: number;
  run_in_progress?: boolean;
  /** queue_id of the batch copy being run; its later stages wait in the queue */
  running_batch?: string | null;
  active_run?: ActiveRunInfo | null;
  modules?: Record<string, unknown>;
}

export interface BatchCheckItem {
  where: string;
  check: string;
  status: 'pass' | 'fail' | 'warn';
  detail: string;
}

export interface BatchPlanStep {
  name: string;
  target: string;
  fault?: string;
  kind?: string | null;
  params?: Record<string, unknown>;
  duration_seconds?: number | null;
  /** how a kill behaves over its window: once at the start, or N kills */
  kill_plan?: string | null;
}

export interface BatchCheckReport {
  valid: boolean;
  content_id: string | null;
  checks: BatchCheckItem[];
  plan: { stage: number; mode: 'chain' | 'parallel'; starts_at_seconds: number; steps: BatchPlanStep[] }[];
  estimated_seconds: number | null;
}

export interface BatchArmResult {
  ran: boolean;
  outcome: string | null;
  reason?: string;
  batch?: string;
  stages?: { stage: number; step: number; name: string; run_id: string | null; outcome: string; reason?: string | null;
    effect?: string | null; recovery?: string | null; cleanup?: string | null }[];
  stopped?: string | null;
  not_run?: string[];
  verdict?: BatchVerdict;
}

export interface BatchVerdictStep {
  step: number; name: string; target: string; run_id: string | null; outcome: string;
  effect?: string | null; recovery?: string | null; cleanup?: string | null; reason?: string | null;
}

/** One verdict for a whole batch, saved by the server: per stage, per service and overall. */
export interface BatchVerdict {
  batch: string;
  content_id: string;
  outcome: string;
  headline: string;
  stopped: string | null;
  stages: { stage: number; mode: 'chain' | 'parallel'; outcome: string; steps: BatchVerdictStep[] }[];
  services: { target: string; outcome: string; results: { stage: number; name: string; outcome: string }[] }[];
  finished_at?: string;
  armed_by?: string | null;
  /** which send of the batch this run was; absent on verdicts saved before runs were kept one per send */
  queue_id?: string | null;
  infra_id?: string | null;
  /** the Catalog entry the Run builder was filled from */
  source_template?: string | null;
  save_error?: string;
  /** Survive / recover / collapse from the steps' recovery and Analyze over the batch window (batch_verdict.resilience). */
  resilience?: { class: 'resilient' | 'recovered' | 'collapsed' | 'untested' | 'not_judged'; reason: string;
                 effect?: { status: string; detail?: string } | null };
}

/** What makes a Catalog entry KNOWN: an answered run the operator confirmed (chaosgen/evaluation/catalog_knowledge.py). */
export interface CatalogKnowledge {
  state: 'KNOWN';
  signature: { environment: string; architecture: string; signals: string[]; anomaly_ids: string[]; units: string[]; recorded: boolean };
  run_result: { run_id: string; content_id?: string | null; environment: string; profile: string | null; finished_at: string | null;
    expectation_verdict: string; resilience: string | null; resilience_reason: string | null; residual_risk: string | null };
  origin: { kind: 'model' | 'rules' | 'operator'; model?: string | null; approved_by: string | null; added_by: string;
    source_template: string | null; proposal_id: string | null;
    source_incident: { profile_id: string; window: Record<string, unknown> } | null };
}

/** One run filled from a Catalog entry, rebuilt from its verdict on read. Listed, never scored. */
export interface CatalogRun {
  run_id: string; environment: 'kubernetes' | 'host'; profile: string | null; finished_at: string | null;
  outcome: string; answered: boolean; resilience: string; resilience_reason: string | null;
  link: { kind: 'batch'; queue_id: string } | { kind: 'host'; run_id: string };
}

/** A Kubernetes batch saved to the Catalog (chaosgen/storage/batch_templates.py). */
export interface BatchTemplate {
  environment?: 'kubernetes';
  name: string;
  description?: string | null;
  saved_by: string;
  saved_at: string;
  checked_content_id: string;
  architecture?: string;
  tags?: string[];
  hypothesis?: string | null;
  /** the template the batch was filled from; marking a run of the batch KNOWN marks it too */
  source_template?: string | null;
  knowledge?: CatalogKnowledge;
  batch: { name: string; description?: string | null; gap_seconds?: number;
    stages: { steps: { name: string; target: { name: string; namespace?: string | null }; faults: Record<string, unknown>[] }[] }[] };
}

/** A Bare Metal batch in the same store: units, faults, doses and seconds, checked on source_profile. */
export interface HostBatch {
  environment: 'host';
  name: string; description?: string | null; saved_by: string; saved_at: string; checked_content_id: string;
  architecture?: string; tags?: string[]; hypothesis?: string | null; source_profile?: string | null;
  source_template?: string | null; knowledge?: CatalogKnowledge;
  batch: import('./lib/hostFaults').HostScenarioRequest & { description?: string | null };
}

/** One template step: a slot instead of a target, with Kubernetes fault specs or one Bare Metal fault. */
export interface TemplateStep {
  slot: string;
  faults?: Record<string, unknown>[];
  fault?: import('./components/ProfileTelemetryForm').HostFault; dose?: number; seconds?: number;
}

/** A Catalog template (chaosgen/storage/fault_templates.py): the whole fault configuration, no targets. */
export interface CatalogTemplate {
  name: string; description?: string | null; hypothesis?: string | null; architecture: string; tags: string[];
  /** known: added from a finished run; saved: filed before a run (KNOWN once a run is confirmed, see knowledge) */
  source: 'builtin' | 'known' | 'saved' | 'promoted'; environment: 'kubernetes' | 'host'; unavailable_reason?: string | null;
  gap_seconds: number; stages: { steps: TemplateStep[] }[]; saved_by?: string | null; saved_at?: string | null;
  knowledge?: CatalogKnowledge;
}

/** Every saved batch in the Catalog, whichever environment it runs on. */
export type CatalogBatch = BatchTemplate | HostBatch;

export interface ToolsDetect {
  profile: string | null;
  reachable: boolean;
  error: string | null;
  chaos_mesh: { installed: boolean; controller_healthy: boolean | null; faults: string[];
    kinds: { kind: string; crd: string; faults: string[]; also: string }[] } | null;
  litmus: { installed: boolean; crds: string[] } | null;
  modules: { name: string; actions: string[]; status: Record<string, unknown> }[];
}
