import type { Step } from './runDraft';
import { FAULTS } from './runDraft';
import { DOSE, type HostFaultRequest } from './hostFaults';
import type { HostFault, HostTelemetryUnit } from '../components/ProfileTelemetryForm';
import type { NetworkPathFinding } from './analyzeEvidence';

type Deviation = { signal: string; outside_minutes: number };
type Evidence = { namespace: string; service: string; kubernetes_namespace?: string; triage?: { deviations: Deviation[] } };

const isPodEvent = (signal: string) => /^(pod_lifecycle|restarts)$/.test(signal);

// A pod event is the strongest own evidence; otherwise the signal that stayed outside its range longest.
const strongestFirst = (deviations: Deviation[] = []) => [...deviations].sort((a, b) =>
  Number(isPodEvent(b.signal)) - Number(isPodEvent(a.signal)) || b.outside_minutes - a.outside_minutes);

// Lowest rung of each fault: the operator raises it after a clean run, as Pack C's 10/20/100% ladder did.
const BY_SIGNAL: [RegExp, Partial<Step>][] = [
  [/^(pod_lifecycle|restarts)$/, { fault: 'process_kill', duration: '30s' }],
  [/^(cpu_|container_cpu$|container_throttled$)/, { fault: 'resource_exhaustion', cpu: '10', duration: '120s' }],
  [/^(memory_|container_memory$)/, { fault: 'memory_stress', memory: '64Mi', duration: '120s' }],
  [/^(container_)?(rx|tx)_bytes$/, { fault: 'network_latency', latency: '100ms', jitter: '0ms', duration: '60s' }],
];

// Bare Metal signals (chaosgen/ingestion/host_evidence.py UNITS) and the wrapper fault that reproduces each.
const HOST_BY_SIGNAL: [RegExp, HostFault, number][] = [
  [/^(pod_lifecycle|restarts)$/, 'kill', 30],
  [/^(host_cpu_busy|jvm_cpu)$/, 'cpu', 60],
  [/^(host_memory_used|jvm_heap_used)$/, 'memory', 60],
  [/^(jvm_heap_after_gc|jvm_gc_per_minute)$/, 'heap', 120],
  [/^host_(rx|tx)_bytes$/, 'latency', 60],
];

/** The Run builder step that reproduces an eligible pod's evidence, or null when no fault fits or the scope is not pods. */
export function draftStep(service: Evidence, resourceScope = 'pod'): Partial<Step> | null {
  if (resourceScope !== 'pod') return null; // host units: draftHostFault
  for (const deviation of strongestFirst(service.triage?.deviations)) {
    const match = BY_SIGNAL.find(([pattern]) => pattern.test(deviation.signal));
    // a profiled Kubernetes system keys rows by profile id; its unit's own namespace comes with the row
    if (match) return { target: service.service, namespace: service.kubernetes_namespace ?? service.namespace, ...match[1] };
  }
  return null;
}

export type HostDraft = { request: HostFaultRequest; reason: string };

const request = (unit: string, fault: HostFault, seconds: number, maxSeconds: number): HostFaultRequest =>
  ({ unit, fault, dose: DOSE[fault]?.start ?? 0, seconds: Math.min(seconds, maxSeconds) });

/** The Bare Metal fault that reproduces an eligible unit's evidence: only faults the unit allows, lowest dose. */
export function draftHostFault(service: Evidence, units: HostTelemetryUnit[], maxSeconds = 120): HostDraft | null {
  const unit = units.find(u => u.name === service.service);
  if (!unit || unit.role !== 'target' || !unit.allowed_faults?.length) return null;
  for (const deviation of strongestFirst(service.triage?.deviations)) {
    const match = HOST_BY_SIGNAL.find(([pattern, fault]) => pattern.test(deviation.signal) && unit.allowed_faults!.includes(fault));
    if (match) return { request: request(unit.name, match[1], match[2], maxSeconds), reason: deviation.signal };
  }
  return null;
}

/** A suspected network path → latency on the one target unit that may add it; null when none or several could. */
export function draftPathFault(finding: NetworkPathFinding, units: HostTelemetryUnit[], maxSeconds = 120): HostDraft | null {
  if (finding.status !== 'path_suspected') return null;
  const candidates = units.filter(u => u.role === 'target' && u.allowed_faults?.includes('latency'));
  if (candidates.length !== 1) return null;
  return { request: request(candidates[0].name, 'latency', 60, maxSeconds), reason: `path ${finding.caller} → ${finding.callee}` };
}

export const faultLabel = (fault?: string) => FAULTS.find(([value]) => value === fault)?.[1] ?? fault ?? '';
