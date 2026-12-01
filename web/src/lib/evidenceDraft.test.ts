import { expect, it } from 'vitest';
import { draftHostFault, draftPathFault, draftStep } from './evidenceDraft';
import type { HostTelemetryUnit } from '../components/ProfileTelemetryForm';
import type { NetworkPathFinding } from './analyzeEvidence';

const row = (...signals: [string, number][]) => ({ namespace: 'shop', service: 'cartservice',
  triage: { deviations: signals.map(([signal, outside_minutes]) => ({ signal, outside_minutes })) } });

it('drafts the lowest rung of the fault that matches the evidence', () => {
  expect(draftStep(row(['cpu_usage_total', 3]))).toEqual(
    { target: 'cartservice', namespace: 'shop', fault: 'resource_exhaustion', cpu: '10', duration: '120s' });
  expect(draftStep(row(['memory_working_set', 4]))?.fault).toBe('memory_stress');
  expect(draftStep(row(['rx_bytes', 2]))?.fault).toBe('network_latency');
});

it('prefers a pod event, then the longest deviation, and skips signals with no fault', () => {
  expect(draftStep(row(['cpu_usage_total', 9], ['pod_lifecycle', 1]))?.fault).toBe('process_kill');
  expect(draftStep(row(['cpu_usage_user', 2], ['memory_usage', 6]))?.fault).toBe('memory_stress');
  expect(draftStep(row(['jvm_threads', 9], ['cpu_usage_user', 2]))?.fault).toBe('resource_exhaustion');
  expect(draftStep(row(['jvm_threads', 9]))).toBeNull();
});

it('leaves host units to draftHostFault', () => {
  expect(draftStep(row(['cpu_usage_total', 3]), 'host')).toBeNull();
});

const unit = (name: string, allowed_faults: HostTelemetryUnit['allowed_faults'], role: 'target' | 'protected' = 'target'): HostTelemetryUnit =>
  ({ name, resources: 'jvm_actuator', job: 'app', instance: '', role, allowed_faults });
const host = (service: string, ...signals: [string, number][]) => ({ namespace: 'p12', service,
  triage: { deviations: signals.map(([signal, outside_minutes]) => ({ signal, outside_minutes })) } });
const units = [unit('backend-jvm', ['cpu', 'memory', 'kill', 'stop']), unit('frontend-host', ['cpu', 'latency']),
  unit('backend-host', [], 'protected')];

it('drafts the lowest dose of an allowed Bare Metal fault from the strongest host signal', () => {
  expect(draftHostFault(host('backend-jvm', ['jvm_cpu', 4]), units)).toEqual(
    { request: { unit: 'backend-jvm', fault: 'cpu', dose: 10, seconds: 60 }, reason: 'jvm_cpu' });
  expect(draftHostFault(host('backend-jvm', ['jvm_heap_used', 2], ['restarts', 1]), units)?.request)
    .toEqual({ unit: 'backend-jvm', fault: 'kill', dose: 0, seconds: 30 });
  expect(draftHostFault(host('backend-jvm', ['host_memory_used', 5]), units, 45)?.request)
    .toEqual({ unit: 'backend-jvm', fault: 'memory', dose: 64, seconds: 45 });
});

it('skips faults the unit does not allow and never drafts on protected or unknown units', () => {
  // frontend-host allows cpu and latency, not memory: the memory deviation is skipped for the next one.
  expect(draftHostFault(host('frontend-host', ['host_memory_used', 9], ['host_tx_bytes', 2]), units)?.request.fault).toBe('latency');
  expect(draftHostFault(host('frontend-host', ['host_memory_used', 9]), units)).toBeNull();
  expect(draftHostFault(host('backend-host', ['host_cpu_busy', 9]), units)).toBeNull();
  expect(draftHostFault(host('missing', ['host_cpu_busy', 9]), units)).toBeNull();
  expect(draftHostFault(host('backend-jvm', ['jvm_threads', 9]), units)).toBeNull();
});

const path = (status: NetworkPathFinding['status']): NetworkPathFinding => ({ caller: 'frontend-nginx', callee: 'backend-api', status,
  first_minute_end: 60, last_minute_end: 120, caller_peak: 0.5, callee_peak: 0.01, units: [] });

it('drafts path latency only for a suspected path with exactly one unit that may add it', () => {
  expect(draftPathFault(path('path_suspected'), units)).toEqual(
    { request: { unit: 'frontend-host', fault: 'latency', dose: 100, seconds: 60 }, reason: 'path frontend-nginx → backend-api' });
  expect(draftPathFault(path('callee_slow'), units)).toBeNull();
  expect(draftPathFault(path('path_suspected'), [...units, unit('edge', ['latency'])])).toBeNull();
});

it('drafts from container signals into the unit\'s own Kubernetes namespace, not the profile id', () => {
  const row = { namespace: 'c0a7a1e2b3c4', kubernetes_namespace: 'default', service: 'cartservice',
    triage: { deviations: [{ signal: 'container_cpu', outside_minutes: 5, longest_episode_minutes: 5 }] } };
  expect(draftStep(row as never)).toMatchObject({ target: 'cartservice', namespace: 'default', fault: 'resource_exhaustion' });
  const memory = { ...row, triage: { deviations: [{ signal: 'container_memory', outside_minutes: 5, longest_episode_minutes: 5 }] } };
  expect(draftStep(memory as never)).toMatchObject({ fault: 'memory_stress', namespace: 'default' });
});
