import { useState } from 'react';
import { Link } from 'react-router-dom';
import { Panel, Button, StateBlock } from './AnalyzePrimitives';
import { useIsMutating, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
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
  const [mode, setMode] = useState<'frozen' | 'adaptive' | 'selected'>('frozen');
  const client = useQueryClient();
  const pilot = useQuery({ queryKey: ['frozen-pilot-status'], queryFn: () => api.getFrozenPilotStatus(), retry: false });
  const pilotOff = mode === 'frozen' && pilot.data?.enabled !== true;
  const ui = useAnalysisState<AnalyzeUiState>(CAPTURE_UI_KEY, ANALYZE_UI_IDLE);
  const result = useAnalysisState<AnalyzeTelemetryResult | null>(CAPTURE_RESULT_KEY, null);
  const adaptiveRefusal = useAnalysisState<string | null>(CAPTURE_REFUSAL_KEY, null);
  const analysisBusy = useIsMutating({ mutationKey: ANALYZE_MUTATION_KEY }) > 0;
  const pending = ui.phase === 'running';
  const analysis = useMutation({ mutationKey: CAPTURE_MUTATION_KEY, scope: { id: 'analyze-telemetry' },
    mutationFn: ({ capture, mode }: { capture: File; mode: 'adaptive' | 'selected' | 'frozen' }) => api.analyzeCapture(capture, mode), retry: false,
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
  const frozenRefusal = error.startsWith('No eligible detector:');

  return (
    <Panel aria-labelledby="capture-heading" className="capture-panel">
      <div>
        <p className="capture-kind">Synthetic lab capture</p>
        <h2 id="capture-heading" className="mt-1 text-lg font-semibold text-zinc-100">Analyze a synthetic lab capture</h2>
        <p className="mt-1 text-sm text-zinc-400">Choose a numeric JSON capture, then review the result and model decision. Capture analysis produces evidence, not executable scenarios.</p>
      </div>
      <div className="capture-controls">
        {SYNTHETIC_DEMO && <div className="demo-examples">
          <span>Synthetic UI examples. No real model is run.</span>
          {(['success', 'refusal', 'error'] as const).map(outcome => <button key={outcome} type="button" disabled={pending || analysisBusy}
            onClick={() => { setFile(new File([JSON.stringify({ schema: 'chaosgen-synthetic-ui-capture/1', outcome })], `synthetic-${outcome}.json`, { type: 'application/json' }));
              setMode('adaptive'); setConfirmed(false); setFileError(''); client.setQueryData(CAPTURE_UI_KEY, ANALYZE_UI_IDLE);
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
        <span className="analysis-mode-label">Mode: {mode === 'frozen' ? 'Frozen detector pilot' : mode === 'adaptive' ? 'Legacy registry capture' : 'Selected current model'}</span>
        <Button variant="primary" disabled={!file || !confirmed || pending || analysisBusy || pilotOff}
          onClick={() => file && analysis.mutate({ capture: file, mode })}
          className="capture-submit">
          {pending ? 'Analyzing capture…' : 'Analyze capture'}
        </Button>
      </div>
      {pilotOff && <p role="status">{pilot.isError ? 'Pilot status unavailable. Analysis is blocked.' : 'Frozen pilot is OFF. Set CHAOSGEN_FROZEN_PILOT=1 in the server terminal and restart to enable saved captures. Live collection stays disabled.'}</p>}
      {mode === 'frozen' && <p>Requires a saved pod-resource capture with source sample clocks. For a server-fetched window, use Frozen detector pilot in Live tools; its separate server toggle is OFF by default.</p>}
      <details><summary>Advanced</summary><label>Analysis path
        <select aria-label="Analysis path" value={mode} disabled={pending || analysisBusy}
          onChange={event => { setMode(event.target.value as typeof mode); client.setQueryData(CAPTURE_UI_KEY, ANALYZE_UI_IDLE);
            client.setQueryData(CAPTURE_RESULT_KEY, null); client.setQueryData(CAPTURE_REFUSAL_KEY, null); }}>
          <option value="frozen">Frozen detector pilot</option><option value="adaptive">Legacy registry capture</option>
          <option value="selected">Selected current model</option>
        </select></label></details>
      <label className="flex items-center gap-2 text-sm text-zinc-300">
        <input type="checkbox" checked={confirmed} disabled={pending || analysisBusy}
          onChange={(event) => setConfirmed(event.target.checked)} />
        This capture contains synthetic lab aggregates only.
      </label>
      {fileError && <p role="alert" className="text-sm text-amber-300">{fileError}</p>}
      {pending && <StateBlock title="Analyzing capture…"><p>Please wait. You can leave this page; the job stays in this session.</p></StateBlock>}
      {(error || adaptiveRefusal) && <StateBlock failed title={frozenRefusal ? 'No eligible detector' : error ? (refused ? 'Automatic selection refused' : 'Capture analysis failed') : 'Adaptive selection refused'}>
        {error && <p>{refused
          ? `No analysis was run. ${error.includes('NO_REGISTERED_BUNDLES') ? 'No approved anomaly model is registered.' : 'No approved model could be selected for this capture.'}`
          : error.includes('Queue contains') || error.includes('(409)')
            ? 'The pending approval queue blocks capture analysis (409). Run capture first, then stage a Library scenario. Review the existing queue; capture cannot replace it.'
          : error.replace(/^No eligible detector:\s*/, '')}</p>}
        {adaptiveRefusal && !refused && <p>Adaptive selection was refused; no adaptive analysis was run.</p>}
        <details><summary>Technical details</summary><code>{adaptiveRefusal || error}</code></details>
        <div className="state-actions">
          {adaptiveRefusal && <><Button disabled={!file || !confirmed || pending || analysisBusy}
            onClick={() => file && analysis.mutate({ capture: file, mode: 'selected' })}>Run with current model</Button>
            <span>{SYNTHETIC_DEMO ? 'Synthetic saved-model example only. No real configuration or model is read.' : 'Selected model uses a compatible configured saved model on the same capture.'}</span></>}
          {error && !refused && <Button disabled={!file || !confirmed || pending || analysisBusy}
            onClick={() => file && analysis.mutate({ capture: file, mode: analysis.variables?.mode ?? mode })}>Retry</Button>}
        </div>
      </StateBlock>}
      {ui.phase === 'idle' && !result && <StateBlock title="Ready when you are"><p>Choose a capture and confirm its provenance to begin. No analysis has run.</p></StateBlock>}
      {result && (
        <div role="status" className="rounded border border-industrial-700 p-4 text-sm text-zinc-200">
          <h3 className="font-semibold">Last result</h3>
          {!file && <p className="result-retained">Saved in this session. The file picker is empty; this is your previous result.</p>}
          <p className="mt-1 text-cyan-300">Synthetic capture result</p>
          <p className="mt-1">From {result.capture?.filename || 'a previously analyzed capture'}
            {result.capture && <> · <time dateTime={result.capture.analyzed_at}>{new Date(result.capture.analyzed_at).toLocaleString()}</time></>}
          </p>
          {!result.review && <p>Mode used: {result.analysis_mode === 'frozen' ? 'Frozen detector pilot' : result.analysis_mode === 'selected' ? 'Selected model' : 'Adaptive capture'}</p>}
          {result.review?.frozen_analysis
            ? <p className="mt-1">{result.review.frozen_analysis.clustering.flagged_rows} raw pooled flags across {result.metric_series} metric series</p>
            : <p className="mt-1">{result.anomalies_found} anomaly indications · {result.metric_series} metric series</p>}
          {!result.review && <><p className="mt-1">Model: {decision?.bundle_id ?? 'Not reported'}</p>
            <p>Selection reason: {decision?.reason === 'KEEP_CURRENT' ? 'KEEP_CURRENT — retained the registered reference' : decision?.reason ?? 'Not reported'}</p></>}
          {!!result.candidate_details?.unknown_entities?.length && <p className="mt-2 text-amber-200">Some entities have insufficient or incompatible support; they remain UNKNOWN.</p>}
        </div>
      )}
      {result?.review && <TelemetryReviewPanel review={result.review} />}
      <div className="analysis-next-step"><h3>Continue to a scenario</h3>
        <p>Capture does not create scenarios. Choose a Library scenario manually, then review its readiness and approval. A pending queue blocks further capture analysis.</p>
        <Link to="/experiments?tab=library">Choose from the Scenario library</Link>
        <p>Web approval and HALT are not qualified for the real lab yet. Use the command-line workflow.</p>
      </div>
    </Panel>
  );
}
