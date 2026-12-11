import { expect, it } from 'vitest';
import { countRunOutcomes, countRunUsers, passedButHurt, runOutcome } from './runOutcome';
import type { ExperimentRun } from '../types';

it.each([
  ['SUCCESS', 'COMPLETED', false, 'pass'], ['PASSED', 'COMPLETED', false, 'pass'],
  ['FAILURE', 'COMPLETED', false, 'fail'], [null, 'FAILED', false, 'fail'],
  ['FAIL', 'ROLLBACK', true, 'aborted'], ['ABORTED', 'COMPLETED', false, 'aborted'],
  ['PASS', 'RUNNING', false, 'running'], [null, 'ROLLBACK', false, 'unknown'],
  ['NOT_JUDGED', 'COMPLETED', false, 'unjudged'], ['ERROR', 'INJECTION_FAILED', false, 'error'],
  ['INCONCLUSIVE', 'COMPLETED', false, 'inconclusive'], ['WHATEVER', 'COMPLETED', false, 'unknown'], ['PARTIAL', 'COMPLETED', false, 'fail'], // retired 2026-12-11: older records read as FAIL
])('classifies %s / %s without double-counting', (outcome, status, halted, expected) => {
  expect(runOutcome({ outcome, status: status as string, halted: halted as boolean })).toBe(expected);
});

it('partitions all runs, including unknown, exactly once', () => {
  const runs = [
    { outcome: 'FAIL', status: 'HALTED' }, { outcome: 'SUCCESS', status: 'COMPLETED' },
    { outcome: 'INCONCLUSIVE', status: 'COMPLETED' }, { outcome: 'WHATEVER', status: 'COMPLETED' },
  ] as ExperimentRun[];
  const counts = countRunOutcomes(runs);
  expect(counts).toEqual({ all: 4, pass: 1, fail: 0, inconclusive: 1, aborted: 1, running: 0, unjudged: 0,
    error: 0, unknown: 1 });
});

it('keeps the users axis apart from the checks, and flags a pass that hurt users', () => {
  const run = (outcome: string, cls?: string, status = 'COMPLETED') =>
    ({ outcome, status, resilience: cls ? { class: cls } : undefined }) as ExperimentRun;
  const runs = [run('PASS', 'collapsed'), run('PASS', 'resilient'), run('FAIL', 'recovered'), run('PASS'),
    run('ERROR', 'untested'), run('PASS', 'not_judged'), run('PASS', 'resilient', 'RUNNING'), run('PASS', 'weird')];
  expect(countRunUsers(runs)).toEqual({ all: 8, resilient: 1, recovered: 1, collapsed: 1, untested: 1, not_judged: 1,
    not_rated: 2, running: 1 });
  expect(runs.map(passedButHurt)).toEqual([true, false, false, false, false, false, false, false]);
});
