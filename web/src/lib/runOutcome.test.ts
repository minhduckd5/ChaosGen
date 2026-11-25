import { expect, it } from 'vitest';
import { countRunOutcomes, runOutcome } from './runOutcome';
import type { ExperimentRun } from '../types';

it.each([
  ['SUCCESS', 'COMPLETED', false, 'pass'], ['PASSED', 'COMPLETED', false, 'pass'],
  ['FAILURE', 'COMPLETED', false, 'fail'], [null, 'FAILED', false, 'fail'],
  ['FAIL', 'ROLLBACK', true, 'halted'], ['ABORTED', 'COMPLETED', false, 'halted'],
  ['PASS', 'RUNNING', false, 'running'], [null, 'ROLLBACK', false, 'unknown'],
  ['NOT_JUDGED', 'COMPLETED', false, 'unjudged'], ['ERROR', 'INJECTION_FAILED', false, 'error'],
  ['INCONCLUSIVE', 'COMPLETED', false, 'inconclusive'], ['WHATEVER', 'COMPLETED', false, 'unknown'], ['PARTIAL', 'COMPLETED', false, 'partial'],
])('classifies %s / %s without double-counting', (outcome, status, halted, expected) => {
  expect(runOutcome({ outcome, status: status as string, halted: halted as boolean })).toBe(expected);
});

it('partitions all runs, including unknown, exactly once', () => {
  const runs = [
    { outcome: 'FAIL', status: 'HALTED' }, { outcome: 'SUCCESS', status: 'COMPLETED' },
    { outcome: 'INCONCLUSIVE', status: 'COMPLETED' }, { outcome: 'WHATEVER', status: 'COMPLETED' },
  ] as ExperimentRun[];
  const counts = countRunOutcomes(runs);
  expect(counts).toEqual({ all: 4, pass: 1, fail: 0, partial: 0, inconclusive: 1, halted: 1, running: 0, unjudged: 0,
    error: 0, unknown: 1 });
});
