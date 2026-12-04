import { FAULTS, isBuilderFault } from './runDraft';
import type { HostFaultRequest } from './hostFaults';

export type FaultFamily = 'process' | 'resource' | 'network';
export interface FaultSummary { family: FaultFamily; label: string; dose: string | null; duration: string | null }

const NETWORK = /^(network_|packet_|bandwidth_)/;

/** One saved fault (server shape, as in a batch template) in words a reader takes in at a glance. */
export function summarizeFault(fault: Record<string, unknown> | undefined): FaultSummary {
  const type = String(fault?.fault_type ?? 'unknown');
  const memory = type === 'resource_exhaustion' && fault?.memory_bytes != null;
  const key = memory ? 'memory_stress' : type;
  const label = isBuilderFault(key) ? FAULTS.find(([value]) => value === key)![1] : type.replace(/_/g, ' ');
  const family: FaultFamily = NETWORK.test(type) ? 'network' : type === 'resource_exhaustion' ? 'resource' : 'process';
  const dose = memory ? String(fault!.memory_bytes)
    : type === 'resource_exhaustion' && fault?.cpu_percent != null ? `${fault.cpu_percent}% CPU`
    : type === 'network_latency' ? [fault?.latency, fault?.jitter && fault.jitter !== '0ms' ? `±${fault.jitter}` : null].filter(Boolean).join(' ') || null
    : type === 'packet_loss' ? `${fault?.loss_percentage}% loss`
    : type === 'packet_corrupt' ? `${fault?.corrupt_percentage}% corrupt`
    : type === 'packet_duplicate' ? `${fault?.duplicate_percentage}% duplicate`
    : type === 'bandwidth_limit' ? String(fault?.rate ?? '')
    : type === 'network_partition' ? `from ${fault?.partition_target ?? '?'}${fault?.direction && fault.direction !== 'both' ? ` (${fault.direction})` : ''}`
    : fault?.repeat_every ? `every ${fault.repeat_every}` : null;
  return { family, label, dose: dose || null, duration: fault?.duration ? String(fault.duration) : null };
}

const HOST: Record<string, [FaultFamily, string, (dose: number) => string | null]> = {
  cpu: ['resource', 'CPU stress', d => `${d}% CPU`],
  memory: ['resource', 'Memory stress', d => `${d}Mi`],
  kill: ['process', 'Process kill', () => null],
  stop: ['process', 'Service stop', () => null],
  latency: ['network', 'Network latency', d => `${d}ms`],
  loss: ['network', 'Packet loss', d => `${d}% loss`],
  partition: ['network', 'Network partition', d => (d === 2 ? 'both ways' : 'one-way')],
  db_block: ['network', 'Database port block', () => null],
  db_pause: ['process', 'Database pause', () => null],
  db_stop: ['process', 'Database stop', () => null],
  heap: ['resource', 'JVM heap limit', d => `-Xmx${d}m`],
};

/** One Bare Metal step (unit, fault, dose, seconds) in the same words as a Kubernetes fault. */
export function summarizeHostFault(step: Pick<HostFaultRequest, 'fault' | 'dose' | 'seconds'>): FaultSummary {
  const [family, label, dose] = HOST[step.fault] ?? ['process', String(step.fault).replace(/_/g, ' '), () => null];
  return { family, label, dose: dose(step.dose), duration: `${step.seconds}s` };
}
