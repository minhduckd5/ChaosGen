import type { Step } from './runDraft';
import { FAULTS } from './runDraft';

type Deviation = { signal: string; outside_minutes: number };

// Lowest rung of each fault: the operator raises it after a clean run, as Pack C's 10/20/100% ladder did.
const BY_SIGNAL: [RegExp, Partial<Step>][] = [
  [/^(pod_lifecycle|restarts)$/, { fault: 'process_kill', duration: '30s' }],
  [/^cpu_/, { fault: 'resource_exhaustion', cpu: '10', duration: '120s' }],
  [/^memory_/, { fault: 'memory_stress', memory: '64Mi', duration: '120s' }],
  [/^(rx|tx)_bytes$/, { fault: 'network_latency', latency: '100ms', jitter: '0ms', duration: '60s' }],
];

/** The Run builder step that reproduces an eligible service's evidence, or null when no fault fits. */
export function draftStep(service: { namespace: string; service: string; triage?: { deviations: Deviation[] } },
  resourceScope = 'pod'): Partial<Step> | null {
  if (resourceScope !== 'pod') return null; // host units need the bare-metal executor, not built yet
  // A pod event is the strongest own evidence; otherwise the signal that stayed outside its range longest.
  const deviations = [...(service.triage?.deviations ?? [])].sort((a, b) =>
    Number(/^(pod_lifecycle|restarts)$/.test(b.signal)) - Number(/^(pod_lifecycle|restarts)$/.test(a.signal))
    || b.outside_minutes - a.outside_minutes);
  for (const deviation of deviations) {
    const match = BY_SIGNAL.find(([pattern]) => pattern.test(deviation.signal));
    if (match) return { target: service.service, namespace: service.namespace, ...match[1] };
  }
  return null;
}

export const faultLabel = (fault?: string) => FAULTS.find(([value]) => value === fault)?.[1] ?? fault ?? '';
