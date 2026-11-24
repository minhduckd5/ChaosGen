import React from 'react';

/** Gate 3: join Narrative vs Facts on run_id — never fabricate unpaired metrics. */

export interface HypothesisNarrative {
  rationale: string;
  expected_degradation?: string;
  confidence?: number | null;
  experiment_name?: string | null;
  path_used?: string | null;
  outcome?: string | null;
  notes?: string | null;
}

export interface TelemetryFacts {
  sli_status?: 'HEALTHY' | 'DEGRADED' | 'BREACHED' | 'UNKNOWN';
  measured_latency_p99?: string | null;
  error_rate_percentage?: string | null;
  steady_state_recovered?: boolean | null;
  duration_actual?: string | null;
  verdict?: string | null;
  source?: string | null;
}

export interface NarrativeVsFactsDiffProps {
  runId: string | null | undefined;
  hypothesis: HypothesisNarrative | null;
  /** null = unpaired — show honesty empty state, do not invent numbers */
  telemetryFacts: TelemetryFacts | null;
  joinKey: 'run_id';
  unpairedReason?: string;
}

// MODIFIED: ground-truth labels inherit the recorded outcome's severity.
function factVerdictColor(value: string): string {
  const outcome = value.toUpperCase();
  if (outcome.includes('FAIL') || outcome.includes('BREACH')) return 'text-rose-400';
  if (outcome.includes('PARTIAL') || outcome.includes('INCONCLUSIVE') || outcome.includes('DEGRADED')) return 'text-amber-400';
  if (outcome.includes('PASS') || outcome.includes('HEALTHY')) return 'text-emerald-400';
  return 'text-zinc-300';
}

export const NarrativeVsFactsDiff: React.FC<NarrativeVsFactsDiffProps> = ({
  runId,
  hypothesis,
  telemetryFacts,
  joinKey,
  unpairedReason,
}) => {
  const unpaired = telemetryFacts === null;

  return (
    <div className="space-y-2 font-mono text-xs">
      <div className="text-[10px] uppercase tracking-wider text-zinc-500">
        Join key: <span className="text-cyan-400">{joinKey}</span>
        {' = '}
        <span className="text-zinc-300">{runId || '(missing)'}</span>
      </div>

      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        <div className="rounded border border-indigo-900/40 bg-industrial-950/80 p-3">
          <div className="mb-2 flex items-center gap-1.5 font-semibold uppercase tracking-wider text-indigo-400">
            <span className="h-2 w-2 rounded-full bg-indigo-500" />
            AI / Operator Narrative
          </div>
          {hypothesis ? (
            <div className="space-y-2 text-zinc-300">
              {hypothesis.experiment_name && (
                <div>
                  <span className="block text-zinc-500">Experiment:</span>
                  <p className="text-zinc-200">{hypothesis.experiment_name}</p>
                </div>
              )}
              <div>
                <span className="block text-zinc-500">Rationale / notes:</span>
                <p className="mt-0.5 whitespace-pre-wrap text-zinc-200">
                  {hypothesis.rationale || hypothesis.notes || '—'}
                </p>
              </div>
              {hypothesis.expected_degradation && (
                <div>
                  <span className="block text-zinc-500">Expected:</span>
                  <p className="mt-0.5 text-zinc-200">{hypothesis.expected_degradation}</p>
                </div>
              )}
              <div className="flex flex-wrap gap-3 pt-1 text-zinc-400">
                {hypothesis.path_used && (
                  <span>
                    path: <span className="text-purple-300">{hypothesis.path_used}</span>
                  </span>
                )}
                {hypothesis.outcome && (
                  <span>
                    outcome: <span className="text-cyan-300">{hypothesis.outcome}</span>
                  </span>
                )}
                {hypothesis.confidence != null && (
                  <span>
                    confidence:{' '}
                    <span className="font-bold text-indigo-300">
                      {(hypothesis.confidence * 100).toFixed(0)}%
                    </span>
                  </span>
                )}
              </div>
            </div>
          ) : (
            <p className="italic text-zinc-600">No narrative payload for this event.</p>
          )}
        </div>

        <div className="rounded border border-emerald-900/40 bg-industrial-950/80 p-3">
          <div className="mb-2 flex items-center gap-1.5 font-semibold uppercase tracking-wider text-emerald-400">
            <span className="h-2 w-2 rounded-full bg-emerald-500" />
            Ground Truth (Hard Facts)
          </div>
          {unpaired ? (
            <div className="space-y-2 rounded border border-amber-900/50 bg-amber-950/30 p-3 text-amber-200">
              <div className="font-semibold uppercase tracking-wider text-amber-400">
                No matching telemetry / verdict
              </div>
              <p className="text-[11px] text-amber-200/90">
                {unpairedReason ||
                  `No paired ground-truth row for run_id=${runId || '∅'}. Numbers are not fabricated.`}
              </p>
            </div>
          ) : (
            <div className="space-y-1.5 text-zinc-300">
              <div className="flex justify-between">
                <span className="text-zinc-500">Verdict / SLI:</span>
                <span className={`font-bold ${factVerdictColor(telemetryFacts.verdict || telemetryFacts.sli_status || 'UNKNOWN')}`}>
                  {telemetryFacts.verdict || telemetryFacts.sli_status || 'UNKNOWN'}
                </span>
              </div>
              {telemetryFacts.measured_latency_p99 != null && (
                <div className="flex justify-between">
                  <span className="text-zinc-500">P99 Latency:</span>
                  <span className="text-zinc-200">{telemetryFacts.measured_latency_p99}</span>
                </div>
              )}
              {telemetryFacts.error_rate_percentage != null && (
                <div className="flex justify-between">
                  <span className="text-zinc-500">Error Rate:</span>
                  <span className="text-zinc-200">{telemetryFacts.error_rate_percentage}</span>
                </div>
              )}
              {telemetryFacts.steady_state_recovered != null && (
                <div className="flex justify-between">
                  <span className="text-zinc-500">Steady State Restored:</span>
                  <span
                    className={
                      telemetryFacts.steady_state_recovered ? 'text-emerald-400' : 'text-amber-400'
                    }
                  >
                    {telemetryFacts.steady_state_recovered ? 'YES' : 'NO / DRIFT'}
                  </span>
                </div>
              )}
              {telemetryFacts.duration_actual != null && (
                <div className="flex justify-between">
                  <span className="text-zinc-500">Actual Duration:</span>
                  <span className="text-zinc-200">{telemetryFacts.duration_actual}</span>
                </div>
              )}
              {telemetryFacts.source && (
                <div className="pt-1 text-[10px] text-zinc-600">source: {telemetryFacts.source}</div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
