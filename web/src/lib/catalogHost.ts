// A Catalog single-fault template as a host wrapper fault (deploy/host/aio-fault), for a host profile's Run builder.
import type { HostFault, HostTelemetryUnit } from '../components/ProfileTelemetryForm';
import type { HostFaultRequest } from './hostFaults';
import { DOSE } from './hostFaults';
import { ENVIRONMENTS } from './environments';

/** The Run builder's fault names (lib/runDraft FAULTS) and the wrapper fault that does the same to a host unit. */
export const HOST_FAULT_OF: Partial<Record<string, HostFault>> = {
  process_kill: 'kill', container_kill: 'kill', pod_failure: 'stop', network_latency: 'latency', packet_loss: 'loss',
  network_partition: 'partition', resource_exhaustion: 'cpu', memory_stress: 'memory',
};

const seconds = (duration: string) => {
  const match = /^(\d+)(s|m)?$/.exec(duration.trim());
  return match ? Number(match[1]) * (match[2] === 'm' ? 60 : 1) : NaN;
};
const number = (value: unknown) => Number.parseFloat(String(value ?? ''));
/** Kubernetes memory sizes (256Mi, 1Gi, 512M) in MiB. */
const mebibytes = (value: unknown) => {
  const match = /^(\d+(?:\.\d+)?)\s*(Ki|Mi|Gi|K|M|G)?$/i.exec(String(value ?? '').trim());
  if (!match) return NaN;
  const unit = (match[2] || 'Mi').toLowerCase();
  const scale: Record<string, number> = { ki: 1 / 1024, mi: 1, gi: 1024, k: 1000 / 1048576, m: 1e6 / 1048576, g: 1e9 / 1048576 };
  return Math.round(Number(match[1]) * scale[unit]);
};

/** The wrapper fault, dose and seconds for a Kubernetes fault, before any unit is chosen. */
export function hostStepFromFault(fault: string, params: Record<string, unknown>, duration: string,
  maxSeconds = 120): { step: Omit<HostFaultRequest, 'unit'> } | { reason: string } {
  const hostFault = HOST_FAULT_OF[fault];
  if (!hostFault) return { reason: `No ${ENVIRONMENTS.host.name} fault does what ${fault} does.` };
  const secs = Math.min(seconds(duration), maxSeconds);
  if (!Number.isFinite(secs) || secs < 10) return { reason: `Duration ${duration} is not 10 s or more.` };
  const dose = hostFault === 'cpu' ? number(params.cpu_percent)
    : hostFault === 'memory' ? mebibytes(params.memory_bytes)
      : hostFault === 'latency' ? number(params.latency)
        : hostFault === 'loss' ? number(params.loss_percentage)
          : hostFault === 'partition' ? (params.direction === 'both' ? 2 : 1) : 0;
  if (DOSE[hostFault] && !Number.isFinite(dose)) return { reason: `The template has no usable ${DOSE[hostFault]!.unit} dose.` };
  return { step: { fault: hostFault, dose: DOSE[hostFault] ? dose : 0, seconds: secs } };
}

/** The host request, or why the template cannot fill this unit. Doses keep the template's value; Check enforces limits. */
export function hostRequestFromTemplate(fault: string, params: Record<string, unknown>, duration: string,
  unit: HostTelemetryUnit | undefined, maxSeconds = 120): { request: HostFaultRequest } | { reason: string } {
  const hostFault = HOST_FAULT_OF[fault];
  if (!hostFault) return { reason: `No ${ENVIRONMENTS.host.name} fault does what ${fault} does.` };
  if (!unit) return { reason: 'Choose a unit.' };
  if (!unit.allowed_faults?.includes(hostFault)) return { reason: `${hostFault} is not allowed on ${unit.name} (Settings > Connect).` };
  const mapped = hostStepFromFault(fault, params, duration, maxSeconds);
  return 'reason' in mapped ? mapped : { request: { unit: unit.name, ...mapped.step } };
}
