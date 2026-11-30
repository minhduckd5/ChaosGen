import type { HostFault } from '../components/HostTelemetryForm';

export interface HostFaultRequest { unit: string; fault: HostFault; dose: number; seconds: number }
export interface HostFaultCheck { check: string; status: 'pass' | 'fail'; detail: string }
export interface HostFaultPlan {
  run_id: string; unit: string; fault: HostFault; dose: number; seconds: number; dose_unit: string | null; expiry: string;
  ssh: { host: string; user: string; port: number; jump_hosts: string[] };
  wrapper_argv: string[]; revert_argv: string[]; executes: boolean;
}
export interface HostFaultPlanResult { valid: boolean; checks: HostFaultCheck[]; plan: HostFaultPlan | null }
export interface HostFaultRow {
  plan: HostFaultPlan; profile_id: string; request: HostFaultRequest; approved_hash: string;
  queued_by: string; queued_at: number; state: 'queued' | 'running' | 'done'; trusted: boolean;
  armed_by?: string; outcome?: string; abort_reason?: string | null; error?: string; receipt?: string; finished_at?: number;
}
/** Faults that take a dose, and its unit and limits (mirrors DOSES in chaosgen/evaluation/host_fault_plan.py). */
export const DOSE: Partial<Record<HostFault, { unit: string; low: number; high: number; start: number }>> = {
  cpu: { unit: '% of one core', low: 1, high: 100, start: 10 },
  memory: { unit: 'MiB', low: 16, high: 4096, start: 64 },
  latency: { unit: 'ms', low: 1, high: 5000, start: 100 },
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
