import { describe, expect, it } from 'vitest';
import { networkPathText } from './EvidenceResults';
import type { NetworkPathFinding } from '../lib/analyzeEvidence';

const base: NetworkPathFinding = {
  caller: 'frontend-nginx', callee: 'backend-api', status: 'path_suspected',
  first_minute_end: 1_795_000_020 + 60, last_minute_end: 1_795_000_020 + 120, caller_peak: 0.4875, callee_peak: 0.031, units: [],
};

describe('networkPathText', () => {
  it('names the path when only the proxy slowed down', () => {
    expect(networkPathText(base)).toMatch(/frontend-nginx p95 487\.5 ms, backend-api 31 ms\): .*between them/);
    expect(networkPathText(base)).toMatch(/^11:07-11:09 UTC/);  // from the start of the first minute
  });
  it('keeps an eligible unit as a candidate and handles a missing upstream peak', () => {
    expect(networkPathText({ ...base, status: 'unit_candidate', units: ['frontend-host'] })).toMatch(/frontend-host also deviated/);
    expect(networkPathText({ ...base, status: 'callee_unknown', callee_peak: null })).toMatch(/backend-api no data\).*cannot be split/);
  });
  it('shows the proxy upstream time and blames the proxy when that time stayed low', () => {
    const text = networkPathText({ ...base, status: 'proxy_internal', caller_upstream_peak: 0.04 });
    expect(text).toMatch(/frontend-nginx upstream time 40 ms\): .*inside frontend-nginx/);
  });
});
