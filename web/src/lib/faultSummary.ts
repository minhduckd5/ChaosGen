import { FAULTS, isBuilderFault } from './runDraft';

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
