import type { ExperimentRun } from '../types';

export type RunOutcome = 'pass' | 'fail' | 'inconclusive' | 'aborted' | 'running' | 'unjudged' | 'error' | 'unknown';

export function runOutcome(run: Pick<ExperimentRun, 'outcome' | 'status' | 'halted'>): RunOutcome {
  const status = run.status.toUpperCase();
  const outcome = (run.outcome || status).toUpperCase();
  if (status === 'RUNNING') return 'running';
  // an operator HALT is recorded as ABORTED, the same as an abort rule; HALTED is only a run phase, never a verdict
  if (run.halted || status === 'HALTED' || ['HALTED', 'ABORTED'].includes(outcome)) return 'aborted';
  if (['PASS', 'PASSED', 'SUCCESS'].includes(outcome)) return 'pass';
  // PARTIAL was retired 2026-12-11: a check that did not hold is FAIL, older records included
  if (['FAIL', 'FAILED', 'FAILURE', 'PARTIAL'].includes(outcome)) return 'fail';
  if (outcome === 'NOT_JUDGED') return 'unjudged';
  if (outcome === 'ERROR') return 'error';
  if (outcome === 'INCONCLUSIVE') return 'inconclusive';
  return 'unknown';
}

export const outcomeLabel = (outcome: RunOutcome) => (outcome === 'unjudged' ? 'not judged' : outcome);

export function countRunOutcomes(runs: ExperimentRun[]) {
  const counts = { all: runs.length, pass: 0, fail: 0, inconclusive: 0, aborted: 0, running: 0, unjudged: 0, error: 0, unknown: 0 };
  for (const run of runs) counts[runOutcome(run)]++;
  return counts;
}

/** The users axis of a History row, apart from its checks: a running run is rated after it ends. */
export type RunUsers = 'resilient' | 'recovered' | 'collapsed' | 'untested' | 'not_judged' | 'not_rated' | 'running';

export function runUsers(run: Pick<ExperimentRun, 'outcome' | 'status' | 'halted' | 'resilience'>): RunUsers {
  if (runOutcome(run) === 'running') return 'running';
  const cls = run.resilience?.class;
  return cls === 'resilient' || cls === 'recovered' || cls === 'collapsed' || cls === 'untested' || cls === 'not_judged'
    ? cls : 'not_rated';
}

/** "Every check passed, but users were affected": the case that must never read as a plain success. */
export const passedButHurt = (run: Pick<ExperimentRun, 'outcome' | 'status' | 'halted' | 'resilience'>) =>
  runOutcome(run) === 'pass' && ['recovered', 'collapsed'].includes(runUsers(run));

export function countRunUsers(runs: ExperimentRun[]) {
  const counts = { all: runs.length, resilient: 0, recovered: 0, collapsed: 0, untested: 0, not_judged: 0, not_rated: 0, running: 0 };
  for (const run of runs) counts[runUsers(run)]++;
  return counts;
}
