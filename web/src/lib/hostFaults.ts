import UI from '../generated/ui-constants.json';
import type { BatchBody } from './runDraft';
import type { HostFault } from '../components/ProfileTelemetryForm';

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
  queued_by: string; queued_at: number;
  /** a generated proposal it was approved from; absent when it came from the Run builder */
  origin?: { kind: 'proposal'; proposal_id: string; trigger?: 'auto' | 'manual' | string; source?: string; model?: string | null };
  state: 'queued' | 'running' | 'done'; trusted: boolean;
  armed_by?: string; armed_at?: number; outcome?: string; abort_reason?: string | null; error?: string; receipt?: string; finished_at?: number;
}
/** The builder's first value for a new step's dose; the units and limits come from the server. */
const START: Partial<Record<HostFault, number>> = { cpu: 10, memory: 64, latency: 100, loss: 5, partition: 1, heap: 256 };

/** Faults that take a dose, with its unit and limits from DOSES in chaosgen/evaluation/host_fault_plan.py. */
export const DOSE: Partial<Record<HostFault, { unit: string; low: number; high: number; start: number }>> =
  Object.fromEntries(Object.entries(UI.host_doses).map(([fault, dose]) =>
    [fault, { ...dose, start: START[fault as HostFault] ?? dose.low }]));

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

/** One anomaly the generator found; id formats are impact:svc:signal:epoch, deviation:unit:signal, path:caller:callee:epoch. */
export interface GeneratedAnomaly { id: string; kind: string; service?: string; unit?: string; signal?: string;
  caller?: string; callee?: string; start?: number; end?: number }

const SIGNAL_NAMES: Record<string, string> = { latency_p95: 'p95 latency', error_rate: '5xx errors',
  client_error_rate: '4xx errors', request_rate: 'request rate' };
const minute = (epoch: number) => new Date(epoch * 1000).toISOString().slice(11, 16);

/** A reader's name for an anomaly id ("backend-api p95 latency, 06:53–06:55 UTC"); the raw id stays in tooltips and JSON. */
export function anomalyLabel(id: string, anomalies: GeneratedAnomaly[] = []): string {
  const found = anomalies.find(a => a.id === id);
  const [kind, a, b, at] = id.split(':');
  const signal = (name?: string) => name ? SIGNAL_NAMES[name] ?? name.replace(/_/g, ' ') : '';
  const start = found?.start ?? (at ? Number(at) : undefined);
  const span = start && Number.isFinite(start)
    ? `, ${minute(start)}${found?.end && found.end !== start ? `–${minute(found.end)}` : ''} UTC` : '';
  if (kind === 'impact') return `${a} ${signal(b)}${span}`;
  if (kind === 'deviation') return `${a} ${signal(b)}`;
  if (kind === 'path') return `path ${a} → ${b}${span}`;
  return id;
}

/** One Catalog entry the lookup found (chaosgen/evaluation/catalog_lookup.py); the result is of the run that made it KNOWN. */
export interface CatalogRef {
  name: string; kind: 'template' | 'batch'; finished_at?: string | null; profile?: string | null;
  expectation_verdict?: string | null; resilience?: string | null; source_template?: string | null;
  relation?: 'covers_part' | 'has_extra_faults' | 'shares_signals' | 'other_environment' | 'targets_on_another_profile';
}
/** Known (a judged experiment exists for exactly these signals) or new; rebuilt on every read, never stored. */
export interface CatalogLookup {
  state: 'known' | 'new'; signals: string[]; match: CatalogRef | null; others: CatalogRef[];
  related: CatalogRef[]; described: CatalogRef[];
}

/** A generated scenario waiting in Pending approvals (chaosgen/storage/host_proposals.py). */
export interface HostProposal {
  id: string; profile_id: string; kind?: 'host' | 'kubernetes'; state: 'proposed'; created_at: number; created_by: string; trigger: 'auto' | 'manual';
  source?: 'model' | 'fallback'; model?: string | null;
  window: { observation_start?: number; observation_end?: number; baseline_start?: number; baseline_end?: number };
  scenario: GeneratedScenario; anomalies: GeneratedAnomaly[];
  catalog?: CatalogLookup;
  hints?: GenerationHints | null;   // what the model was given; null for a rule draft
}
/** Catalog entries (at most 5, closest first) and recent rejections (at most 5) the model was given as hints. */
export interface GenerationHints { entries: string[]; rejections: number; rejection_ids?: string[]
}
/** Scenarios generated from one Analyze window (chaosgen/evaluation/host_scenario_generator.py). */
export interface GeneratedScenario {
  name: string; mode: 'per_anomaly' | 'combined'; group_id: string | null; explains: string[]; why: string;
  request: HostScenarioRequest; content_id: string; estimated_seconds: number; adjustments?: string[];
  batch?: BatchBody;   // Kubernetes: the Chaos Mesh batch that was checked; Approve queues exactly this
}
export interface GenerateResult {
  status: 'generated' | 'none_valid' | 'no_anomalies' | 'known'; catalog?: CatalogLookup; source?: 'model' | 'fallback'; note?: string | null; model?: string; mode: string;
  retried?: boolean;
  anomalies: GeneratedAnomaly[]; groups: { id: string; anomalies: string[]; evidence: string[] }[];
  kind?: 'host' | 'kubernetes';
  scenarios: GeneratedScenario[]; rejected: { scenario: { name: string }; reason: string; round?: number }[];
  filed?: string[];   // proposal ids filed in Pending approvals by this generation
}
export interface GenerateRequest {
  observation_start: number; observation_minutes: number; baseline_end: number; baseline_hours: number;
  mode: 'mix' | 'per_anomaly'; use_model: boolean; generate_anyway?: boolean;
}

/** The latest automatic generation for one system, kept in API memory. */
export type AutoGeneration = {
  status: 'none' | 'running' | 'generated' | 'none_valid' | 'no_anomalies' | 'failed' | 'known'; catalog?: CatalogLookup;
  started_at?: number; finished_at?: number; source?: 'model' | 'fallback'; note?: string | null;
  filed?: number; rejected?: string[];
};

/** Where a proposal would run: its Kubernetes batch pin, or its Bare Metal profile. */
export const proposalInfraId = (p: HostProposal) => p.kind === 'kubernetes'
  ? (p.scenario.batch?.stages[0]?.steps[0] as { pinned_infra_id?: string } | undefined)?.pinned_infra_id ?? `connect-kubernetes:${p.profile_id}`
  : `connect-host:${p.profile_id}`;

