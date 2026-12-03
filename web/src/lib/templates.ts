// Catalog templates (chaosgen/storage/fault_templates.py): a fault configuration without its targets. Loading one
// fills a Run builder draft whose steps carry a slot letter instead of a target; the builder asks for each slot once.
import type { CatalogTemplate } from '../types';
import { hostStepFromFault } from './catalogHost';
import type { HostScenarioRequest } from './hostFaults';
import { draftFromBatch, isBuilderFault, type Draft } from './runDraft';

/** A builder-safe name from a template title: lowercase words joined by dashes, at most 40 characters. */
export const draftName = (title: string) =>
  title.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40).replace(/-+$/, '') || 'from-template';

const builderKind = (fault: Record<string, unknown>) => {
  const kind = String(fault.fault_type ?? '');
  return kind === 'resource_exhaustion' && fault.memory_bytes ? 'memory_stress' : kind;
};

/** Every slot of a template, in the order its steps first use them. */
export const slotsOf = (stages: { steps: { slot?: string }[] }[]) =>
  [...new Set(stages.flatMap(stage => stage.steps.map(step => step.slot).filter((s): s is string => !!s)))];

const filingOf = (t: CatalogTemplate) => ({ architecture: t.architecture || 'unknown', tags: t.tags || [], hypothesis: t.hypothesis || '' });

/** A Kubernetes Run draft with empty targets and a slot on every step, or why the template cannot make one. */
export function kubernetesDraftFromTemplate(t: CatalogTemplate): { draft: Draft } | { reason: string } {
  if (t.unavailable_reason) return { reason: t.unavailable_reason };
  if (t.environment === 'host') return { reason: 'This template holds Bare Metal faults. Choose a Bare Metal profile.' };
  if (!t.stages.length) return { reason: 'This template has no faults.' };
  const missing = t.stages.flatMap(stage => stage.steps.flatMap(step => step.faults ?? []))
    .map(builderKind).find(kind => !isBuilderFault(kind));
  if (missing !== undefined) return { reason: `The Run builder has no ${missing || 'unnamed'} fault yet.` };
  const draft = draftFromBatch({ name: draftName(t.name), description: t.description, gap_seconds: t.gap_seconds,
    stages: t.stages.map(stage => ({ steps: stage.steps.flatMap(step => (step.faults ?? []).map(fault =>
      ({ target: { name: '', namespace: 'default' }, faults: [fault] }))) })) }, filingOf(t));
  draft.stages.forEach((stage, s) => {
    const slots = t.stages[s].steps.flatMap(step => (step.faults ?? []).map(() => step.slot));
    stage.steps.forEach((step, i) => { step.slot = slots[i]; });
  });
  return { draft };
}

/** A Bare Metal scenario request with empty units and a slot on every step, or why the template cannot make one. */
export function hostRequestFromCatalogTemplate(t: CatalogTemplate, maxSeconds = 120):
  { request: HostScenarioRequest & { stages: { steps: { slot?: string }[] }[] }; description?: string | null;
    filing: ReturnType<typeof filingOf> } | { reason: string } {
  if (t.unavailable_reason) return { reason: t.unavailable_reason };
  if (!t.stages.length) return { reason: 'This template has no faults.' };
  const stages = [];
  for (const stage of t.stages) {
    const steps = [];
    for (const step of stage.steps) {
      if (t.environment === 'host') { steps.push({ unit: '', slot: step.slot, fault: step.fault!, dose: step.dose ?? 0, seconds: step.seconds ?? 60 }); continue; }
      for (const fault of step.faults ?? []) {
        const mapped = hostStepFromFault(builderKind(fault), fault, String(fault.duration ?? '30s'), maxSeconds);
        if ('reason' in mapped) return mapped;
        steps.push({ unit: '', slot: step.slot, ...mapped.step });
      }
    }
    stages.push({ steps });
  }
  return { request: { name: draftName(t.name), gap_seconds: t.gap_seconds, stages }, description: t.description, filing: filingOf(t) };
}
