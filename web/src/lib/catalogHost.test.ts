import { expect, it } from 'vitest';
import { hostRequestFromTemplate } from './catalogHost';

const unit = { name: 'backend-jvm', resources: 'jvm_actuator' as const, job: 'app', instance: '', role: 'target' as const,
  ssh_host: '10.50.1.231', service: 'petclinic.service', allowed_faults: ['cpu' as const, 'kill' as const, 'memory' as const, 'latency' as const] };

it('maps a template to the wrapper fault with its own dose and clamps the time to the profile limit', () => {
  expect(hostRequestFromTemplate('network_latency', { latency: '200ms', jitter: '0ms' }, '3m', unit, 120))
    .toEqual({ request: { unit: 'backend-jvm', fault: 'latency', dose: 200, seconds: 120 } });
  expect(hostRequestFromTemplate('memory_stress', { memory_bytes: '256Mi' }, '60s', unit))
    .toEqual({ request: { unit: 'backend-jvm', fault: 'memory', dose: 256, seconds: 60 } });
  expect(hostRequestFromTemplate('memory_stress', { memory_bytes: '1Gi' }, '60s', unit)).toMatchObject({ request: { dose: 1024 } });
  expect(hostRequestFromTemplate('process_kill', {}, '30s', unit)).toEqual({ request: { unit: 'backend-jvm', fault: 'kill', dose: 0, seconds: 30 } });
  expect(hostRequestFromTemplate('resource_exhaustion', { cpu_percent: 80 }, '30s', unit)).toMatchObject({ request: { fault: 'cpu', dose: 80 } });
});

it('says why a template cannot fill a unit', () => {
  expect(hostRequestFromTemplate('packet_corrupt', {}, '30s', unit)).toEqual({ reason: 'No Bare Metal fault does what packet_corrupt does.' });
  expect(hostRequestFromTemplate('packet_loss', { loss_percentage: 10 }, '30s', unit)).toEqual({ reason: 'loss is not allowed on backend-jvm (Settings > Connect).' });
  expect(hostRequestFromTemplate('process_kill', {}, '30s', undefined)).toEqual({ reason: 'Choose a unit.' });
  expect(hostRequestFromTemplate('process_kill', {}, '5s', unit)).toEqual({ reason: 'Duration 5s is not 10 s or more.' });
  expect(hostRequestFromTemplate('memory_stress', { memory_bytes: 'lots' }, '30s', unit)).toEqual({ reason: 'The template has no usable MiB dose.' });
});
