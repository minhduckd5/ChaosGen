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
}
export interface Stage { id: number; steps: Step[] }
export interface Draft { name: string; description: string; gap: number; profile: string; stages: Stage[]; pristine?: boolean }

const KEY = 'chaosgen.run-draft';
let nextId = 1;
export const newId = () => nextId++;

export function newStep(patch: Partial<Step> = {}): Step {
  return { id: newId(), target: '', namespace: 'default', fault: 'process_kill', duration: '30s',
    latency: '100ms', jitter: '0ms', loss: '10', cpu: '20', corrupt: '10', duplicate: '10', rate: '1mbps',
    memory: '256Mi', partner: '', direction: 'both', containers: '', ...patch };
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

export function draftFromBatch(batch: { name: string; description?: string | null; gap_seconds?: number;
  stages: { steps: { target: { name: string; namespace?: string | null }; faults: Record<string, unknown>[] }[] }[] }): Draft {
  return {
    name: batch.name, description: batch.description || '', gap: batch.gap_seconds ?? 30, profile: '', pristine: false,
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
      });
    }) })),
  };
}

export const replaceDraft = (draft: Draft) => saveDraft(draft);
export const hasDraftContent = () => !isBlank(loadDraft());
