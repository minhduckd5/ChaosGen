import React, { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useQuery, useMutation, useQueryClient, useIsMutating } from '@tanstack/react-query';
import { api } from '../lib/api';
import { CaptureAnalyzePanel } from '../components/CaptureAnalyzePanel';
import { TelemetryReviewPanel } from '../components/TelemetryReviewPanel';
import { TelemetryOutputLog } from '../components/TelemetryOutputLog';
import { LabMeshPanel } from '../components/LabMeshPanel';
import { ANALYZE_MUTATION_KEY, ANALYZE_UI_IDLE, ANALYZE_UI_KEY, useAnalysisState,
  reviewWithModelDecision, type AnalyzeUiState } from '../lib/analyzeTelemetryJob';
import { ANALYZE_REVIEW_KEY, type AnalyzeReview } from '../lib/analyzeReview';
import { TELEMETRY_OUTPUT_LOG_KEY, appendOutputLine, type OutputLogLine } from '../lib/telemetryOutputLog';

export const TelemetryAdvisorPage: React.FC = () => {
  const client = useQueryClient();
  const navigate = useNavigate();
  const [lookbackHours, setLookbackHours] = useState(24);
  const [outputCollapsed, setOutputCollapsed] = useState(false);
  const [reviewApprovalError, setReviewApprovalError] = useState<string | null>(null);
  const pilot = useQuery({ queryKey: ['frozen-pilot-status'], queryFn: api.getFrozenPilotStatus, retry: false });
  const pending = useQuery({ queryKey: ['pending'], queryFn: api.getPending, refetchInterval: 3000 });
  const ui = useAnalysisState<AnalyzeUiState>(ANALYZE_UI_KEY, ANALYZE_UI_IDLE);
  const review = useAnalysisState<AnalyzeReview | null>(ANALYZE_REVIEW_KEY, null);
  const liveBusy = useIsMutating({ mutationKey: ANALYZE_MUTATION_KEY, exact: true }) > 0 || ui.phase === 'running';
  const anyAnalysisBusy = useIsMutating({ mutationKey: ANALYZE_MUTATION_KEY }) > 0;
  const pilotOff = pilot.data?.enabled !== true || pilot.data?.live_enabled !== true;
  const validLookback = Number.isFinite(lookbackHours) && lookbackHours >= 1 && lookbackHours <= 24;
  function log(message: string, level: OutputLogLine['level']) {
    client.setQueryData<OutputLogLine[]>(TELEMETRY_OUTPUT_LOG_KEY, previous => appendOutputLine(previous, message, level));
  }
  const analyze = useMutation({
    mutationKey: ANALYZE_MUTATION_KEY,
    scope: { id: 'analyze-telemetry' },
    retry: false,
    mutationFn: async () => {
      if (pilotOff) throw new Error('Frozen live pilot is OFF. Enable it explicitly in the server terminal and restart.');
      if (!validLookback) throw new Error('Choose a lookback from 1 to 24 hours.');
      const end = Math.floor(Date.now() / 60000) * 60 - 60;
      return api.analyzeFrozenWindow(end - Math.round(lookbackHours * 60) * 60, end);
    },
    onMutate: () => {
      client.setQueryData(ANALYZE_REVIEW_KEY, null);
      client.setQueryData<AnalyzeUiState>(ANALYZE_UI_KEY, { phase: 'running' });
      setReviewApprovalError(null);
      log('Analyzing with the trained frozen detectors. No detector refitting.', 'info');
    },
    onSuccess: result => {
      client.setQueryData(ANALYZE_REVIEW_KEY, reviewWithModelDecision(result));
      client.setQueryData<AnalyzeUiState>(ANALYZE_UI_KEY, {
        phase: 'success', outcome: 'Frozen live analysis complete. No scenarios were staged.',
      });
      log('Frozen analysis complete. Review the model decision, detector agreement and groups.', 'ok');
      client.invalidateQueries({ queryKey: ['pending'] });
      client.invalidateQueries({ queryKey: ['status'] });
    },
    onError: (error: Error) => {
      client.setQueryData<AnalyzeUiState>(ANALYZE_UI_KEY, { phase: 'error', error: error.message });
      log(error.message, 'error');
    },
  });
  return (
    <div className="analyze-workspace">
      <header className="analyze-header"><div><h1>Analyze</h1><p>Analyze saved or live telemetry with the trained frozen detectors.</p></div>
        <Link className="approval-shortcut" to="/experiments?tab=approvals">Pending approvals <strong>{pending.data ? pending.data.pending.length : '—'}</strong></Link>
      </header>
      <CaptureAnalyzePanel />
      <details className="live-tools" id="live-tools"><summary>Live tools (advanced)</summary>
        <div className="advanced-body">
          <div className="bg-industrial-900 border border-industrial-800 rounded-lg p-5 space-y-3">
            <h2 className="text-lg font-bold text-zinc-100">Live analysis</h2>
            <p className="text-sm text-zinc-400">Frozen detector pilot</p>
            <p className="text-sm text-zinc-400">All three trained detectors score the telemetry without retraining. Pooled flags feed Groups (k=2, exploratory); grouping is skipped when there are too few suitable rows. No scenarios are staged.</p>
            <label className="text-sm text-zinc-300">Lookback hours
              <input aria-label="Live lookback hours" type="number" min={1} max={24} value={lookbackHours}
                disabled={liveBusy || anyAnalysisBusy} onChange={event => setLookbackHours(Number(event.target.value))}
                className="ml-2 w-20 rounded border border-industrial-700 bg-industrial-950 px-2 py-1" />
            </label>
            {!validLookback && <p role="alert">Choose a lookback from 1 to 24 hours.</p>}
            {pilotOff && <p role="status">{pilot.isError ? 'Pilot status unavailable. Analysis is blocked.' : pilot.isPending
              ? 'Checking frozen pilot status…' : 'Frozen live pilot is OFF. Enable the documented server toggle and restart.'}</p>}
            <button data-testid="analyze-telemetry-btn" onClick={() => analyze.mutate()}
              disabled={pilotOff || !validLookback || liveBusy || anyAnalysisBusy}
              className="rounded bg-cyan-600 px-3 py-2 text-white disabled:opacity-50">
              {liveBusy ? 'Analyzing…' : 'Analyze Telemetry'}
            </button>
          </div>
          {ui.phase === 'error' && <div role="alert" data-testid="advisor-analysis-error" className="rounded border border-rose-700 p-3 text-rose-300">{ui.error}</div>}
          {ui.phase === 'success' && <div data-testid="advisor-analysis-outcome" className="rounded border border-emerald-800 p-3 text-emerald-400">{ui.outcome}</div>}
          {reviewApprovalError && <p role="alert">{reviewApprovalError}</p>}
          {review && <TelemetryReviewPanel review={review} onApproveScenario={scenario => {
            if (!scenario.scenario_id) { setReviewApprovalError('This saved review has no scenario identity. Review the current queue in Experiments before approving.'); return; }
            navigate('/experiments?tab=approvals&scenario=' + encodeURIComponent(scenario.scenario_id));
          }} />}
          <LabMeshPanel />
        </div>
      </details>
      <div className="analysis-output"><TelemetryOutputLog collapsed={outputCollapsed} onToggle={() => setOutputCollapsed(value => !value)} /></div>
    </div>
  );
};
