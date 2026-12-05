import { describe, expect, it } from 'vitest';
import { verdictDisplay, type VerdictReport } from './verdict';

const inconclusive = (metadata: Record<string, unknown>): VerdictReport =>
  ({ verdict: 'fail', metadata: { run_outcome: 'INCONCLUSIVE', effect: { status: 'none' }, ...metadata } }) as VerdictReport;

describe('verdictDisplay for an inconclusive run', () => {
  it('says no effect only when nothing was measured and the client kept sending', () => {
    expect(verdictDisplay(inconclusive({})).label).toBe('NO EFFECT OBSERVED');
  });
  it('never says no effect when a step was measured or the client stopped', () => {
    expect(verdictDisplay(inconclusive({ measured_steps: ['s1 recovered'] })).label).toBe('INCONCLUSIVE');
    expect(verdictDisplay(inconclusive({ client_stopped: true })).label).toBe('INCONCLUSIVE');
  });
});
