import type { ExperimentRun } from '../types';

export type RunOutcome = 'pass' | 'fail' | 'partial' | 'halted' | 'running' | 'unknown';

export function runOutcome(run: Pick<ExperimentRun, 'outcome' | 'status' | 'halted'>): RunOutcome {
  const status = run.status.toUpperCase();
  const outcome = (run.outcome || status).toUpperCase();
  if (status === 'RUNNING') return 'running';
  if (run.halted || status === 'HALTED' || ['HALTED', 'ABORTED'].includes(outcome)) return 'halted';
  if (['PASS', 'PASSED', 'SUCCESS'].includes(outcome)) return 'pass';
  if (['FAIL', 'FAILED', 'FAILURE'].includes(outcome)) return 'fail';
  return outcome === 'PARTIAL' ? 'partial' : 'unknown';
}

export function countRunOutcomes(runs: ExperimentRun[]) {
  const counts = { all: runs.length, pass: 0, fail: 0, partial: 0, halted: 0, running: 0, unknown: 0 };
  for (const run of runs) counts[runOutcome(run)]++;
  return counts;
}
