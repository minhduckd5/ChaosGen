import UI from '../generated/ui-constants.json';

/** The Run builder's draft, kept for this browser tab so the Catalog can add to it. */

export type Fault = 'process_kill' | 'pod_failure' | 'network_latency' | 'packet_loss' | 'packet_corrupt'
  | 'packet_duplicate' | 'bandwidth_limit' | 'network_partition' | 'container_kill' | 'resource_exhaustion' | 'memory_stress';
export const FAULTS: [Fault, string][] = [['process_kill', 'Pod kill'], ['pod_failure', 'Pod failure'],
  ['container_kill', 'Container kill'], ['network_partition', 'Network partition'],
  ['network_latency', 'Network latency'], ['packet_loss', 'Packet loss'], ['packet_corrupt', 'Packet corrupt'],
  ['packet_duplicate', 'Packet duplicate'], ['bandwidth_limit', 'Bandwidth limit'],
  ['resource_exhaustion', 'CPU stress'], ['memory_stress', 'Memory stress']];
export const isBuilderFault = (value: string): value is Fault => FAULTS.some(([fault]) => fault === value);
/** The server fault type: memory stress is a resource fault with an absolute size. */
export const serverFault = (fault: Fault): string => (fault === 'memory_stress' ? 'resource_exhaustion' : fault);

export interface Step {
  id: number; target: string; namespace: string; fault: Fault; duration: string;
  latency: string; jitter: string; loss: string; cpu: string;
  corrupt?: string; duplicate?: string; rate?: string; memory?: string;
  /** network partition: the service cut off from the target, and which way */
  partner?: string; direction?: 'to' | 'from' | 'both';
  /** container kill: comma-separated container names */
  containers?: string;
  /** pod or container kill: kill again every N seconds of the window ('' = once, at the start) */
  repeat?: string;
  /** from a template: the target slot this step shares with others, filled once in the builder */
  slot?: string;
}
export interface Stage { id: number; steps: Step[] }
/** How a draft is filed when it is saved to the Catalog. None of it changes what the batch injects. */
export interface Filing { architecture: string; tags: string[]; hypothesis: string }
export const noFiling = (): Filing => ({ architecture: 'unknown', tags: [], hypothesis: '' });
/** Tags as the server accepts them: lowercase words joined by dashes, no duplicates. */
export function tagList(text: string): string[] {
  const tags = text.split(',').map(t => t.trim().toLowerCase().replace(/[^a-z0-9-]+/g, '-').replace(/^-+|-+$/g, '')).filter(Boolean);
  return [...new Set(tags)].slice(0, 12);
}
export interface Draft { name: string; description: string; gap: number; profile: string; stages: Stage[]; pristine?: boolean;
  filing?: Filing;
  /** the one Catalog entry this draft was filled from; a run sent from it is listed in that entry's run history */
  source?: string;
  /** the generated proposal this draft was loaded from; a run sent from it keeps answering that proposal's incident */
  proposal?: string }
/** From ArchitectureType in chaosgen/schemas/discovery.py, through the generated file. */
export const ARCHITECTURES: string[] = UI.architectures;

const KEY = 'chaosgen.run-draft';
let nextId = 1;
export const newId = () => nextId++;

export function newStep(patch: Partial<Step> = {}): Step {
  return { id: newId(), target: '', namespace: 'default', fault: 'process_kill', duration: '30s',
    latency: '100ms', jitter: '0ms', loss: '10', cpu: '20', corrupt: '10', duplicate: '10', rate: '1mbps',
    memory: '256Mi', partner: '', direction: 'both', containers: '', repeat: '', ...patch };
}

export const emptyDraft = (): Draft => ({ name: 'my-batch', description: '', gap: 30, profile: '', pristine: true,
  stages: [{ id: newId(), steps: [newStep()] }] });

export function loadDraft(): Draft {
  try {
    const raw = sessionStorage.getItem(KEY);
    if (!raw) return emptyDraft();
    const draft = JSON.parse(raw) as Draft;
    for (const stage of draft.stages) { stage.id = newId(); for (const step of stage.steps) step.id = newId(); }
    return draft.stages.length ? draft : emptyDraft();
  } catch {
    return emptyDraft();
  }
}

export function saveDraft(draft: Draft): void {
  try { sessionStorage.setItem(KEY, JSON.stringify(draft)); } catch { /* the builder still works without it */ }
}

const isBlank = (draft: Draft) => draft.pristine === true; // nothing edited or added since it was created

/** Add one fault as a new chained stage; a fresh, untouched draft is replaced instead. */
export function appendToDraft(step: Partial<Step>): void {
  const draft = loadDraft();
  const stage = { id: newId(), steps: [newStep(step)] };
  saveDraft({ ...draft, pristine: false, stages: isBlank(draft) ? [stage] : [...draft.stages, stage] });
}

export type BatchBody = { name: string; description?: string | null; gap_seconds?: number;
  stages: { steps: { target: { name: string; namespace?: string | null }; faults: Record<string, unknown>[] }[] }[] };

export function draftFromBatch(batch: BatchBody, filing?: Partial<Filing> | null): Draft {
  return {
    name: batch.name, description: batch.description || '', gap: batch.gap_seconds ?? 30, profile: '', pristine: false,
    filing: { ...noFiling(), ...Object.fromEntries(Object.entries(filing || {}).filter(([, v]) => v != null)) } as Filing,
    stages: batch.stages.map(stage => ({ id: newId(), steps: stage.steps.map(step => {
      const fault = step.faults[0] || {};
      const raw = String(fault.fault_type || 'process_kill');
      const kind = raw === 'resource_exhaustion' && fault.memory_bytes ? 'memory_stress' : raw;
      return newStep({
        target: step.target.name, namespace: step.target.namespace || 'default',
        fault: isBuilderFault(kind) ? kind : 'process_kill', duration: String(fault.duration || '30s'),
        ...(fault.latency != null ? { latency: String(fault.latency) } : {}),
        ...(fault.jitter != null ? { jitter: String(fault.jitter) } : {}),
        ...(fault.loss_percentage != null ? { loss: String(fault.loss_percentage) } : {}),
        ...(fault.cpu_percent != null ? { cpu: String(fault.cpu_percent) } : {}),
        ...(fault.corrupt_percentage != null ? { corrupt: String(fault.corrupt_percentage) } : {}),
        ...(fault.duplicate_percentage != null ? { duplicate: String(fault.duplicate_percentage) } : {}),
        ...(fault.rate != null ? { rate: String(fault.rate) } : {}),
        ...(fault.memory_bytes != null ? { memory: String(fault.memory_bytes) } : {}),
        ...(fault.partition_target != null ? { partner: String(fault.partition_target) } : {}),
        ...(fault.direction === 'to' || fault.direction === 'from' || fault.direction === 'both' ? { direction: fault.direction } : {}),
        ...(Array.isArray(fault.container_names) ? { containers: fault.container_names.join(', ') } : {}),
        ...(fault.repeat_every != null ? { repeat: String(fault.repeat_every) } : {}),
      });
    }) })),
  };
}

export const replaceDraft = (draft: Draft) => saveDraft(draft);

/** The profile a generated or finished batch is pinned to, so the Run builder sends it to the same system. */
export function pinOf(batch: BatchBody & { pinned_infra_id?: string | null }): string {
  const pins = batch.stages.flatMap(stage => stage.steps.map(step =>
    (step as { pinned_infra_id?: string | null }).pinned_infra_id || batch.pinned_infra_id || ''));
  return pins.length && pins.every(pin => pin === pins[0]) ? pins[0] : '';
}

/** Rename the incoming steps' template slots to letters the existing steps do not use, so two loaded templates never
 *  share a target by accident. Steps of one incoming entry keep sharing among themselves. */
export function freshSlots<S extends { slot?: string }>(existing: { steps: { slot?: string }[] }[],
  incoming: { steps: S[] }[]): { steps: S[] }[] {
  const taken = new Set(existing.flatMap(stage => stage.steps.map(step => step.slot)).filter(Boolean));
  const renamed = new Map<string, string>();
  const rename = (slot: string) => {
    if (!renamed.has(slot)) {
      const free = [...'ABCDEFGHIJKLMNOPQRSTUVWXYZ'].find(letter => !taken.has(letter)) ?? `${slot}${taken.size}`;
      taken.add(free); renamed.set(slot, free);
    }
    return renamed.get(slot)!;
  };
  return incoming.map(stage => ({ ...stage, steps: stage.steps.map(step => step.slot ? { ...step, slot: rename(step.slot) } : step) }));
}

/** Stages already in the draft; an untouched draft counts as empty. */
export const draftStageCount = () => { const draft = loadDraft(); return isBlank(draft) ? 0 : draft.stages.length; };

/** Add a Catalog entry's stages after the draft's. An untouched draft takes the entry whole (name, description, gap,
 *  filing, source); otherwise those stay and only the stages are added, and the draft no longer comes from one entry.
 *  Returns the new stages' numbers. */
export function appendDraft(incoming: Draft): { first: number; last: number } {
  const draft = loadDraft();
  if (isBlank(draft)) { saveDraft({ ...incoming, profile: draft.profile, pristine: false }); return { first: 1, last: incoming.stages.length }; }
  saveDraft({ ...draft, pristine: false, source: undefined, proposal: undefined,
    stages: [...draft.stages, ...freshSlots(draft.stages, incoming.stages)] as Stage[] });
  return { first: draft.stages.length + 1, last: draft.stages.length + incoming.stages.length };
}

export const DRAFT_SCHEMA = 'chaosgen-batch-draft/1';

/** The file Export writes: the batch as Check sees it (no profile pin) and its Catalog filing. */
export function exportFile(batch: BatchBody & Record<string, unknown>, filing: Filing): string {
  const { pinned_infra_id: _pin, ...rest } = batch as Record<string, unknown>;
  const stages = (batch.stages || []).map(stage => ({ ...stage, steps: stage.steps.map(step => {
    const { pinned_infra_id: _p, ...kept } = step as Record<string, unknown>;
    return kept;
  }) }));
  return JSON.stringify({ schema: DRAFT_SCHEMA, ...filing, batch: { ...rest, stages } }, null, 2);
}

/** Read an exported draft, a Catalog batch record, or a bare batch, into a Run draft. */
export function parseImport(text: string): Draft {
  let body: unknown;
  try { body = JSON.parse(text); } catch { throw new Error('The file is not JSON.'); }
  const record = (body && typeof body === 'object' ? body : {}) as Record<string, unknown>;
  const batch = (record.batch && typeof record.batch === 'object' ? record.batch : record) as BatchBody;
  if (typeof batch.name !== 'string' || !batch.name.trim()) throw new Error('The batch has no name.');
  if (!Array.isArray(batch.stages) || batch.stages.length === 0) throw new Error('The batch has no stages.');
  batch.stages.forEach((stage, s) => {
    if (!Array.isArray(stage?.steps) || stage.steps.length === 0) throw new Error(`Stage ${s + 1} has no steps.`);
    stage.steps.forEach((step, i) => {
      if (typeof step?.target?.name !== 'string') throw new Error(`Stage ${s + 1} step ${i + 1} has no target.`);
      const kind = String(step.faults?.[0]?.fault_type ?? '');
      const builder = kind === 'resource_exhaustion' && step.faults[0].memory_bytes ? 'memory_stress' : kind;
      if (!isBuilderFault(builder)) throw new Error(`Stage ${s + 1} step ${i + 1}: the Run builder has no ${kind || 'unnamed'} fault.`);
    });
  });
  const tags = Array.isArray(record.tags) ? record.tags.filter((t): t is string => typeof t === 'string') : undefined;
  return draftFromBatch(batch, { architecture: typeof record.architecture === 'string' ? record.architecture : undefined,
    tags, hypothesis: typeof record.hypothesis === 'string' ? record.hypothesis : undefined });
}
export const hasDraftContent = () => !isBlank(loadDraft());
