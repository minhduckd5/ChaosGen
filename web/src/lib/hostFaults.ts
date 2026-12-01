import type { HostFault } from '../components/HostTelemetryForm';

export interface HostFaultRequest { unit: string; fault: HostFault; dose: number; seconds: number }
export interface HostFaultCheck { check: string; status: 'pass' | 'fail'; detail: string }
export interface HostFaultPlan {
  run_id: string; unit: string; fault: HostFault; dose: number; seconds: number; dose_unit: string | null; expiry: string;
  ssh: { host: string; user: string; port: number; jump_hosts: string[] };
  wrapper_argv: string[]; revert_argv: string[]; executes: boolean;
}
export interface HostFaultPlanResult { valid: boolean; checks: HostFaultCheck[]; plan: HostFaultPlan | null }
/** A multi-step Bare Metal scenario: stages run one after another, the faults inside a stage together. */
export interface HostScenarioRequest { name: string; gap_seconds: number; stages: { steps: HostFaultRequest[] }[] }
export interface HostScenarioPlan { run_id: string; name: string; gap_seconds: number; stages: { steps: HostFaultPlan[] }[] }
export interface HostScenarioCheckItem { where: string; check: string; status: 'pass' | 'fail'; detail: string }
export interface HostScenarioCheck {
  valid: boolean; checks: HostScenarioCheckItem[]; plan: HostScenarioPlan | null; estimated_seconds: number | null;
  content_id: string | null;
}
export interface HostScenarioStep {
  run_id: string; stage: number; unit: string; fault: string; outcome: string; abort_reason?: string | null; error?: string;
}
export interface HostFaultRow {
  kind?: 'scenario';
  plan: HostFaultPlan & Partial<Pick<HostScenarioPlan, 'name' | 'gap_seconds' | 'stages'>>;
  profile_id: string; request: HostFaultRequest | HostScenarioRequest; approved_hash: string; steps?: HostScenarioStep[];
  queued_by: string; queued_at: number; state: 'queued' | 'running' | 'done'; trusted: boolean;
  armed_by?: string; outcome?: string; abort_reason?: string | null; error?: string; receipt?: string; finished_at?: number;
}
/** Faults that take a dose, and its unit and limits (mirrors DOSES in chaosgen/evaluation/host_fault_plan.py). */
export const DOSE: Partial<Record<HostFault, { unit: string; low: number; high: number; start: number }>> = {
  cpu: { unit: '% of one core', low: 1, high: 100, start: 10 },
  memory: { unit: 'MiB', low: 16, high: 4096, start: 64 },
  latency: { unit: 'ms', low: 1, high: 5000, start: 100 },
  loss: { unit: '% of packets', low: 1, high: 100, start: 5 },
  partition: { unit: 'direction', low: 1, high: 2, start: 1 },
};

/** A fault drafted from Analyze evidence, waiting for the Run tab's Bare Metal panel. Never checked or queued by itself. */
export interface HostFaultDraft { profile_id: string; request: HostFaultRequest; reason: string }
const DRAFT_KEY = 'chaosgen.host-fault-draft';

export function saveHostDraft(draft: HostFaultDraft): void {
  try { sessionStorage.setItem(DRAFT_KEY, JSON.stringify(draft)); } catch { /* the panel still works without it */ }
}

export function peekHostDraft(): HostFaultDraft | null {
  try {
    const value = JSON.parse(sessionStorage.getItem(DRAFT_KEY) ?? 'null');
    return value && typeof value.profile_id === 'string' && value.request ? value : null;
  } catch { return null; }
}

export function clearHostDraft(): void {
  try { sessionStorage.removeItem(DRAFT_KEY); } catch { /* nothing to clear */ }
}

/** Scenarios generated from one Analyze window (chaosgen/evaluation/host_scenario_generator.py). */
export interface GeneratedScenario {
  name: string; mode: 'per_anomaly' | 'combined'; group_id: string | null; explains: string[]; why: string;
  request: HostScenarioRequest; content_id: string; estimated_seconds: number; adjustments?: string[];
}
export interface GenerateResult {
  status: 'generated' | 'none_valid' | 'no_anomalies'; source?: 'model' | 'fallback'; note?: string | null; model?: string; mode: string;
  retried?: boolean;
  anomalies: { id: string; kind: string }[]; groups: { id: string; anomalies: string[]; evidence: string[] }[];
  scenarios: GeneratedScenario[]; rejected: { scenario: { name: string }; reason: string; round?: number }[];
}
export interface GenerateRequest {
  observation_start: number; observation_minutes: number; baseline_end: number; baseline_hours: number;
  mode: 'mix' | 'per_anomaly'; use_model: boolean;
}
