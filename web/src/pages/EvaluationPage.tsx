import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Scale, AlertTriangle, ShieldCheck, FileCode } from 'lucide-react';
import { api } from '../lib/api';
import { PeekPanel } from '../components/PeekPanel';
import { NarrativeVsFactsDiff } from '../components/NarrativeVsFactsDiff';

export const EvaluationPage: React.FC = () => {
  const [peekOpen, setPeekOpen] = useState(false);

  const { data: verdict, isLoading, error } = useQuery({
    queryKey: ['last-verdict'],
    queryFn: api.getLastVerdict,
    retry: false,
  });

  const v = verdict as Record<string, unknown> | undefined;
  const runId = v?.run_id != null ? String(v.run_id) : null;

  return (
    <div className="mx-auto max-w-7xl space-y-6 p-6 font-mono">
      <div className="flex flex-col gap-4 rounded-lg border border-industrial-800 bg-industrial-900 p-5 md:flex-row md:items-center md:justify-between">
        <div>
          <div className="flex items-center gap-2">
            <Scale className="h-5 w-5 text-blue-400" />
            <h1 className="text-lg font-bold tracking-tight text-zinc-100">
              EVALUATION & VERDICT ALIGNMENT
            </h1>
          </div>
          <p className="mt-1 max-w-2xl text-xs text-zinc-400">
            Quantitative chaos outcome verification. Open PeekPanel for narrative vs hard facts
            joined by run_id.
          </p>
        </div>
        {verdict && (
          <button
            type="button"
            onClick={() => setPeekOpen(true)}
            className="rounded border border-cyan-800 bg-cyan-950/50 px-4 py-2 text-xs font-semibold text-cyan-300 hover:bg-cyan-900/40"
          >
            Open PeekPanel reconciliation
          </button>
        )}
      </div>

      <div className="space-y-4 rounded-lg border border-industrial-800 bg-industrial-900 p-6">
        <h2 className="flex items-center gap-2 text-sm font-semibold uppercase tracking-wider text-zinc-200">
          <ShieldCheck className="h-4 w-4 text-emerald-400" />
          <span>Latest Expectation Verdict</span>
        </h2>

        {isLoading ? (
          <div className="p-12 text-center text-xs text-zinc-500">
            Fetching latest expectation verdict...
          </div>
        ) : error || !verdict ? (
          <div className="space-y-2 rounded border border-industrial-850 bg-industrial-950 p-8 text-center">
            <AlertTriangle className="mx-auto h-6 w-6 text-zinc-600" />
            <div className="text-xs text-zinc-400">No expectation verdict records found.</div>
            <div className="text-[11px] text-zinc-600">
              Run a verified experiment or CTK scenario to generate an alignment report.
            </div>
          </div>
        ) : (
          <div className="space-y-4">
            <div className="flex items-center justify-between rounded border border-industrial-800 bg-industrial-950 p-4">
              <div>
                <span className="text-xs text-zinc-400">Terminal Alignment Verdict:</span>
                <div className="mt-1 text-xl font-bold text-emerald-400">
                  {String(v?.verdict || v?.outcome || 'PASS')}
                </div>
              </div>
              <div className="text-right text-xs text-zinc-500">
                <div>run_id: {runId || '—'}</div>
                <div>Generated: {String(v?.generated_at || v?.timestamp || 'Recent')}</div>
              </div>
            </div>

            <div className="space-y-2">
              <span className="flex items-center gap-1.5 text-xs font-semibold text-zinc-400">
                <FileCode className="h-4 w-4 text-cyan-400" />
                <span>Raw Verdict Manifest:</span>
              </span>
              <pre className="max-h-96 overflow-x-auto rounded border border-industrial-800 bg-industrial-950 p-4 text-xs text-zinc-300">
                {JSON.stringify(verdict, null, 2)}
              </pre>
            </div>
          </div>
        )}
      </div>

      <PeekPanel
        isOpen={peekOpen && !!verdict}
        onClose={() => setPeekOpen(false)}
        title="Verdict — Narrative vs Facts"
        badge={{
          text: String(v?.verdict || v?.outcome || 'verdict'),
          variant: 'success',
        }}
        width="xl"
      >
        {verdict && (
          <NarrativeVsFactsDiff
            joinKey="run_id"
            runId={runId}
            hypothesis={{
              rationale: String(v?.hypothesis || v?.notes || v?.description || 'Verdict record'),
              expected_degradation: v?.expected != null ? String(v.expected) : undefined,
              experiment_name: v?.experiment_name != null ? String(v.experiment_name) : null,
              confidence: typeof v?.confidence === 'number' ? v.confidence : null,
              outcome: v?.verdict != null ? String(v.verdict) : null,
            }}
            telemetryFacts={
              runId
                ? {
                    verdict: String(v?.verdict || v?.outcome || 'UNKNOWN'),
                    measured_latency_p99:
                      v?.latency_p99 != null ? String(v.latency_p99) : null,
                    error_rate_percentage:
                      v?.error_rate != null ? String(v.error_rate) : null,
                    steady_state_recovered:
                      typeof v?.steady_state_recovered === 'boolean'
                        ? v.steady_state_recovered
                        : null,
                    duration_actual: v?.duration != null ? String(v.duration) : null,
                    source: 'verdict/last (same run_id payload)',
                  }
                : null
            }
            unpairedReason={
              !runId
                ? 'Verdict has no run_id — cannot assert a paired join; facts column left empty (no fabrication).'
                : undefined
            }
          />
        )}
      </PeekPanel>
    </div>
  );
};
