import { useState } from 'react';
import { useIsMutating, useMutation, useQueryClient } from '@tanstack/react-query';
import { api } from '../lib/api';
import { TelemetryReviewPanel } from './TelemetryReviewPanel';
import { SYNTHETIC_DEMO } from '../demo/syntheticDemo';
import { ANALYZE_MUTATION_KEY, CAPTURE_MUTATION_KEY, ANALYZE_UI_IDLE, CAPTURE_UI_KEY, CAPTURE_RESULT_KEY, CAPTURE_REFUSAL_KEY,
  useAnalysisState, reviewWithModelDecision, type AnalyzeUiState, type AnalyzeTelemetryResult } from '../lib/analyzeTelemetryJob';

const MAX_BYTES = 16 * 1024 * 1024;

export function CaptureAnalyzePanel() {
  const [file, setFile] = useState<File | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [fileError, setFileError] = useState('');
  const client = useQueryClient();
  const ui = useAnalysisState<AnalyzeUiState>(CAPTURE_UI_KEY, ANALYZE_UI_IDLE);
  const result = useAnalysisState<AnalyzeTelemetryResult | null>(CAPTURE_RESULT_KEY, null);
  const adaptiveRefusal = useAnalysisState<string | null>(CAPTURE_REFUSAL_KEY, null);
  const analysisBusy = useIsMutating({ mutationKey: ANALYZE_MUTATION_KEY }) > 0;
  const pending = ui.phase === 'running';
  const analysis = useMutation({ mutationKey: CAPTURE_MUTATION_KEY, scope: { id: 'analyze-telemetry' },
    mutationFn: ({ capture, mode }: { capture: File; mode: 'adaptive' | 'selected' }) => api.analyzeCapture(capture, mode), retry: false,
    onMutate: ({ mode }) => {
      if (mode === 'adaptive') client.setQueryData(CAPTURE_REFUSAL_KEY, null);
      client.setQueryData(CAPTURE_RESULT_KEY, null);
      client.setQueryData<AnalyzeUiState>(CAPTURE_UI_KEY, { phase: 'running' });
    },
    onSuccess: (data, { mode, capture }) => {
      const completed = { ...data, analysis_mode: mode,
        capture: { filename: capture.name, analyzed_at: new Date().toISOString() } };
      client.setQueryData(CAPTURE_RESULT_KEY, { ...completed, review: reviewWithModelDecision(completed) });
      client.setQueryData<AnalyzeUiState>(CAPTURE_UI_KEY, { phase: 'success' });
    },
    onError: (error: Error, { mode }) => {
      if (mode === 'adaptive' && error.message.includes('UNSUPPORTED_PROFILE')) client.setQueryData(CAPTURE_REFUSAL_KEY, error.message);
      client.setQueryData<AnalyzeUiState>(CAPTURE_UI_KEY, { phase: 'error', error: error.message });
    },
  });
  const decision = result?.candidate_details?.selection;
  const error = ui.phase === 'error' ? ui.error || 'Capture analysis failed' : '';
  const refused = error.includes('UNSUPPORTED_PROFILE');

  return (
    <section aria-labelledby="capture-heading" className="rounded-lg border border-industrial-700 bg-industrial-900 p-5 space-y-4">
      <div>
        <p className="text-sm text-cyan-400">Synthetic lab capture · adaptive selection</p>
        <h2 id="capture-heading" className="mt-1 text-lg font-semibold text-zinc-100">Analyze a synthetic lab capture</h2>
        <p className="mt-1 text-sm text-zinc-400">Choose a numeric JSON capture, then review the result and model decision. No experiments are generated.</p>
      </div>
      <div className="flex flex-wrap items-end gap-4">
        {SYNTHETIC_DEMO && <div className="demo-examples">
          <span>Synthetic UI examples</span>
          {(['success', 'refusal', 'error'] as const).map(outcome => <button key={outcome} type="button" disabled={pending || analysisBusy}
            onClick={() => { setFile(new File([JSON.stringify({ schema: 'chaosgen-synthetic-ui-capture/1', outcome })], `synthetic-${outcome}.json`, { type: 'application/json' }));
              setConfirmed(false); setFileError(''); client.setQueryData(CAPTURE_UI_KEY, ANALYZE_UI_IDLE);
              client.setQueryData(CAPTURE_RESULT_KEY, null); client.setQueryData(CAPTURE_REFUSAL_KEY, null); }}>
            Load {outcome} example</button>)}
          {file && <span>Selected example: {file.name}</span>}
        </div>}
        <label className="flex-1 min-w-48 text-sm text-zinc-300">
          Capture file (JSON, up to 16 MiB)
          <input type="file" accept=".json,application/json" disabled={pending || analysisBusy}
            className="mt-2 block w-full text-sm text-zinc-300 file:mr-3 file:rounded file:border file:border-industrial-600 file:bg-industrial-800 file:px-3 file:py-2 file:text-zinc-100"
            onChange={(event) => {
              const next = event.target.files?.[0] ?? null;
              client.setQueryData(CAPTURE_UI_KEY, ANALYZE_UI_IDLE);
              client.setQueryData(CAPTURE_RESULT_KEY, null);
              client.setQueryData(CAPTURE_REFUSAL_KEY, null);
              setConfirmed(false);
              setFileError(next && next.size > MAX_BYTES ? 'Capture exceeds the 16 MiB limit.' : '');
              setFile(next && next.size <= MAX_BYTES ? next : null);
            }} />
        </label>
        <span className="text-sm text-cyan-300">Adaptive capture</span>
        <button type="button" disabled={!file || !confirmed || pending || analysisBusy}
          onClick={() => file && analysis.mutate({ capture: file, mode: 'adaptive' })}
          className="rounded bg-cyan-500 px-4 py-2 text-sm font-semibold text-industrial-950 disabled:opacity-40 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-cyan-400">
          {pending ? 'Analyzing capture…' : 'Analyze capture'}
        </button>
      </div>
      <label className="flex items-center gap-2 text-sm text-zinc-300">
        <input type="checkbox" checked={confirmed} disabled={pending || analysisBusy}
          onChange={(event) => setConfirmed(event.target.checked)} />
        This capture contains synthetic lab aggregates only.
      </label>
      {fileError && <p role="alert" className="text-sm text-amber-300">{fileError}</p>}
      {pending && <p role="status" className="text-sm text-cyan-300">Checking registered models and capture support…</p>}
      {error && (
        <div role="alert" className="rounded border border-amber-700 bg-industrial-950 p-4 text-sm text-amber-200">
          <h3 className="font-semibold">{refused ? 'Automatic selection refused' : 'Capture analysis failed'}</h3>
          <p className="mt-1">{refused
            ? `No analysis was run. ${error.includes('NO_REGISTERED_BUNDLES') ? 'No approved anomaly model is registered.' : 'No approved model could be selected for this capture.'}`
            : error}</p>
          {refused && <details className="mt-2 text-xs"><summary>Technical details</summary><code>{error}</code></details>}
        </div>
      )}
      {adaptiveRefusal && <aside className="rounded border border-amber-700 p-3 text-sm text-amber-200">
        <p>Adaptive selection was refused; no adaptive analysis was run.</p>
        {!refused && <details className="mt-1 text-xs"><summary>Adaptive refusal details</summary><code>{adaptiveRefusal}</code></details>}
        <button type="button" disabled={!file || !confirmed || pending || analysisBusy}
          onClick={() => file && analysis.mutate({ capture: file, mode: 'selected' })}
          className="mt-2 rounded border border-industrial-600 px-3 py-2 disabled:opacity-40">Run with current model</button>
        <p className="mt-1 text-xs">Selected model mode uses the currently configured saved model on the same capture. Incompatible models are refused.</p>
      </aside>}
      {result && (
        <div role="status" className="rounded border border-industrial-700 p-4 text-sm text-zinc-200">
          <h3 className="font-semibold">Last result</h3>
          <p className="mt-1 text-cyan-300">Synthetic capture result</p>
          <p className="mt-1">From {result.capture?.filename || 'a previously analyzed capture'}
            {result.capture && <> · <time dateTime={result.capture.analyzed_at}>{new Date(result.capture.analyzed_at).toLocaleString()}</time></>}
          </p>
          <p>Mode used: {result.analysis_mode === 'selected' ? 'Selected model' : 'Adaptive capture'}</p>
          <p className="mt-1">{result.anomalies_found} anomaly indications · {result.metric_series} metric series</p>
          {!result.review && <><p className="mt-1">Model: {decision?.bundle_id ?? 'Not reported'}</p>
            <p>Selection reason: {decision?.reason === 'KEEP_CURRENT' ? 'KEEP_CURRENT — retained the registered reference' : decision?.reason ?? 'Not reported'}</p></>}
          {!!result.candidate_details?.unknown_entities?.length && <p className="mt-2 text-amber-200">Some entities have insufficient or incompatible support; they remain UNKNOWN.</p>}
        </div>
      )}
      {result?.review && <TelemetryReviewPanel review={result.review} />}
    </section>
  );
}
