import { expect, it } from 'vitest';
import { draftStep } from './evidenceDraft';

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

it('drafts nothing for host units until the bare-metal executor exists', () => {
  expect(draftStep(row(['cpu_usage_total', 3]), 'host')).toBeNull();
});
