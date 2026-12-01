import { expect, it } from 'vitest';
import { summarizeFault } from './faultSummary';

it('names each saved fault with its family, dose and duration', () => {
  expect(summarizeFault({ fault_type: 'process_kill', duration: '30s' }))
    .toEqual({ family: 'process', label: 'Pod kill', dose: null, duration: '30s' });
  expect(summarizeFault({ fault_type: 'resource_exhaustion', cpu_percent: 10, duration: '120s' }))
    .toEqual({ family: 'resource', label: 'CPU stress', dose: '10% CPU', duration: '120s' });
  expect(summarizeFault({ fault_type: 'resource_exhaustion', memory_bytes: '256Mi', duration: '60s' }))
    .toMatchObject({ family: 'resource', label: 'Memory stress', dose: '256Mi' });
  expect(summarizeFault({ fault_type: 'network_latency', latency: '100ms', jitter: '20ms', duration: '60s' }))
    .toMatchObject({ family: 'network', label: 'Network latency', dose: '100ms ±20ms' });
  expect(summarizeFault({ fault_type: 'network_partition', partition_target: 'redis-cart', direction: 'to' }).dose).toBe('from redis-cart (to)');
  expect(summarizeFault({ fault_type: 'process_kill', repeat_every: '20s' }).dose).toBe('every 20s');
  expect(summarizeFault(undefined)).toMatchObject({ family: 'process', label: 'unknown' });
});
