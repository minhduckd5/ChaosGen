import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { api } from '../lib/api';
import { TelemetryReviewPanel } from './TelemetryReviewPanel';

const MAX_BYTES = 16 * 1024 * 1024;

export function CaptureAnalyzePanel() {
  const [file, setFile] = useState<File | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [fileError, setFileError] = useState('');
  const analysis = useMutation({ mutationFn: (capture: File) => api.analyzeCapture(capture), retry: false });
  const decision = analysis.data?.candidate_details?.selection;
  const error = analysis.error instanceof Error ? analysis.error.message : '';
  const refused = error.includes('UNSUPPORTED_PROFILE');

  return (
    <section aria-labelledby="capture-heading" className="rounded-lg border border-industrial-700 bg-industrial-900 p-5 space-y-4">
      <div>
        <p className="text-xs font-mono uppercase tracking-wider text-cyan-400">Saved capture · adaptive selection</p>
        <h2 id="capture-heading" className="mt-1 text-lg font-semibold text-zinc-100">Analyze a lab capture</h2>
        <p className="mt-1 text-sm text-zinc-400">Choose a numeric JSON capture, then review the result and model decision. No experiments are generated.</p>
      </div>
      <div className="flex flex-wrap items-end gap-4">
        <label className="flex-1 min-w-48 text-sm text-zinc-300">
          Capture file (JSON, up to 16 MiB)
          <input type="file" accept=".json,application/json" disabled={analysis.isPending}
            className="mt-2 block w-full text-sm text-zinc-300 file:mr-3 file:rounded file:border file:border-industrial-600 file:bg-industrial-800 file:px-3 file:py-2 file:text-zinc-100"
            onChange={(event) => {
              const next = event.target.files?.[0] ?? null;
              analysis.reset(); setConfirmed(false);
              setFileError(next && next.size > MAX_BYTES ? 'Capture exceeds the 16 MiB limit.' : '');
              setFile(next && next.size <= MAX_BYTES ? next : null);
            }} />
        </label>
        <span className="text-sm text-cyan-300">Adaptive capture</span>
        <button type="button" disabled={!file || !confirmed || analysis.isPending}
          onClick={() => file && analysis.mutate(file)}
          className="rounded bg-cyan-500 px-4 py-2 text-sm font-semibold text-industrial-950 disabled:opacity-40 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-cyan-400">
          {analysis.isPending ? 'Analyzing capture…' : 'Analyze capture'}
        </button>
      </div>
      <label className="flex items-center gap-2 text-sm text-zinc-300">
        <input type="checkbox" checked={confirmed} disabled={analysis.isPending}
          onChange={(event) => setConfirmed(event.target.checked)} />
        This capture contains synthetic lab aggregates only.
      </label>
      {fileError && <p role="alert" className="text-sm text-amber-300">{fileError}</p>}
      {analysis.isPending && <p role="status" className="text-sm text-cyan-300">Checking registered models and capture support…</p>}
      {error && (
        <div role="alert" className="rounded border border-amber-700 bg-industrial-950 p-4 text-sm text-amber-200">
          <h3 className="font-semibold">{refused ? 'Automatic selection refused' : 'Capture analysis failed'}</h3>
          <p className="mt-1">{error.includes('NO_REGISTERED_BUNDLES')
            ? 'No approved models are registered. Current model settings remain unchanged.' : error}</p>
          {refused && <p className="mt-2 font-mono text-xs">Selection reason: {error}</p>}
        </div>
      )}
      {analysis.data && (
        <div role="status" className="rounded border border-industrial-700 p-4 text-sm text-zinc-200">
          <h3 className="font-semibold">Capture analyzed</h3>
          <p className="mt-1">{analysis.data.anomalies_found} anomaly indications · {analysis.data.metric_series} metric series</p>
          <p className="mt-1">Model: {decision?.bundle_id ?? 'Not reported'}</p>
          <p>Selection reason: {decision?.reason === 'KEEP_CURRENT' ? 'KEEP_CURRENT — retained the registered reference' : decision?.reason ?? 'Not reported'}</p>
          {!!analysis.data.candidate_details?.unknown_entities?.length && <p className="mt-2 text-amber-200">Some entities have insufficient or incompatible support; they remain UNKNOWN.</p>}
        </div>
      )}
      {analysis.data?.review && <TelemetryReviewPanel review={analysis.data.review} />}
    </section>
  );
}
