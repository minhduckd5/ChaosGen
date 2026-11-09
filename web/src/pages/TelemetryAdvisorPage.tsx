import React, { useEffect, useMemo, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useQuery, useMutation, useQueryClient, useIsMutating } from '@tanstack/react-query';
import {
  Sparkles,
  RotateCcw,
  CheckCircle2,
  AlertTriangle,
} from 'lucide-react';
import { api } from '../lib/api';
import { SYNTHETIC_DEMO } from '../demo/syntheticDemo';
import {
  ANALYZE_MUTATION_KEY,
  ANALYZE_UI_IDLE,
  ANALYZE_UI_KEY,
  formatAnalyzeOutcome,
  useAnalysisState,
  reviewWithModelDecision,
  type AnalyzeUiState,
} from '../lib/analyzeTelemetryJob';
import { ANALYZE_REVIEW_KEY, type AnalyzeReview } from '../lib/analyzeReview';
import type { DiscoveredSignal, GuidedCatalogResponse } from '../lib/guidedSignals';
import { GuidedSignalsPanel } from '../components/GuidedSignalsPanel';
import { LabMeshPanel } from '../components/LabMeshPanel';
import { TelemetryReviewPanel } from '../components/TelemetryReviewPanel';
import { CaptureAnalyzePanel } from '../components/CaptureAnalyzePanel';
import {
  TelemetryAnalysisOptions,
  type AnalysisOptionsState,
} from '../components/TelemetryAnalysisOptions';
import { TelemetryOutputLog } from '../components/TelemetryOutputLog';
import {
  TELEMETRY_OUTPUT_LOG_KEY,
  appendOutputLine,
  type OutputLogLine,
} from '../lib/telemetryOutputLog';
import { useInfraContext } from '../context/InfraContext';
import { labelForInfraId } from '../lib/connectedEnvironments';
import {
  applyPrimaryConnect,
  listPrimaryConnectOptions,
  resolvePrimaryInfraId,
} from '../lib/primaryConnect';

function defaultAnalysisOptions(settingsDoc: Record<string, any>): AnalysisOptionsState {
  const anomaly = settingsDoc.anomaly || {};
  const features = settingsDoc.features || {};
  const ranking = settingsDoc.ranking || {};
  const safety = settingsDoc.safety || {};
  return {
    generateScenarios: true,
    skipGatekeeper: false,
    showAdvanced: false,
    clusteringMode: anomaly.clustering_mode === 'fixed' ? 'fixed' : 'auto',
    nClusters: Number(anomaly.n_clusters || 5),
    zscoreThreshold: Number(features.zscore_threshold ?? 2.9),
    contamination: Number(anomaly.contamination ?? 0.1),
    rollingWindowSeconds: Number(features.rolling_window_seconds ?? 300),
    resampleStepSeconds: Number(features.resample_step_seconds ?? 59),
    weightConfidence: Math.round(Number(ranking.weight_confidence ?? 0.4) * 100),
    weightHistorical: Math.round(Number(ranking.weight_historical ?? 0.23) * 100),
    weightCoverage: Math.round(Number(ranking.weight_coverage ?? 0.18) * 100),
    weightSafety: Math.round(Number(ranking.weight_safety ?? 0.18) * 100),
    maxAffectedNodes: Number(safety.max_affected_nodes ?? 1),
    blockedNamespaces: Array.isArray(safety.blocked_namespaces)
      ? safety.blocked_namespaces.join(', ')
      : 'kube-system, monitoring',
  };
}

export const TelemetryAdvisorPage: React.FC = () => {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [reviewApprovalError, setReviewApprovalError] = useState<string | null>(null);
  const { connectedTargets } = useInfraContext();

  // Analysis Configuration
  const [lookbackHours, setLookbackHours] = useState(24);
  const [targetSaving, setTargetSaving] = useState(false);
  // --- START MODIFICATION ---
  // Guided Custom golden signals (legacy GUI parity; session-only)
  const [ingestMode, setIngestMode] = useState<'default' | 'custom'>('default');
  const [guidedCatalog, setGuidedCatalog] = useState<GuidedCatalogResponse | null>(null);
  const [selectedSignalIds, setSelectedSignalIds] = useState<Set<string>>(new Set());
  const [discoverError, setDiscoverError] = useState<string | null>(null);
  const [telemetryConnected, setTelemetryConnected] = useState(false);
  const [checkStatus, setCheckStatus] = useState<string | null>(null);
  const [analysisOpts, setAnalysisOpts] = useState<AnalysisOptionsState>(() =>
    defaultAnalysisOptions({})
  );
  const [analysisOptsSeeded, setAnalysisOptsSeeded] = useState(false);
  const [outputCollapsed, setOutputCollapsed] = useState(false);
  const [llmTestMsg, setLlmTestMsg] = useState<string | null>(null);
  // --- END MODIFICATION ---

  // MODIFIED: Analyze UI lives on QueryClient so route remount keeps pending/result
  const analyzeUi = useAnalysisState<AnalyzeUiState>(ANALYZE_UI_KEY, ANALYZE_UI_IDLE);
  const analyzeReview = useAnalysisState<AnalyzeReview | null>(ANALYZE_REVIEW_KEY, null);
  const analyzeMutating = useIsMutating({ mutationKey: ANALYZE_MUTATION_KEY, exact: true }) > 0;
  const anyAnalysisBusy = useIsMutating({ mutationKey: ANALYZE_MUTATION_KEY }) > 0;
  const analyzePending = analyzeMutating || analyzeUi.phase === 'running';
  const analysisError = analyzeUi.phase === 'error' ? analyzeUi.error || null : null;
  const analysisOutcome = analyzeUi.phase === 'success' ? analyzeUi.outcome || null : null;
  const replaceConfirmNeeded =
    analyzeUi.phase === 'conflict' || Boolean(analyzeUi.replaceConfirmNeeded);

  const { data: settingsData } = useQuery({
    queryKey: ['settings'],
    queryFn: api.getSettings,
  });
  const settingsDoc = (settingsData?.settings || {}) as Record<string, any>;
  const activeProvider = String(settingsDoc.llm_provider || 'ollama');
  const activeModel =
    settingsDoc.llm_model != null ? String(settingsDoc.llm_model) : '';

  const pilot = useQuery({ queryKey: ['frozen-pilot-status'], queryFn: api.getFrozenPilotStatus, retry: false });
  const [chosenLiveMode, setChosenLiveMode] = useState<'frozen' | 'selected' | 'fit' | null>(null);
  const liveMode = chosenLiveMode ?? (pilot.data?.enabled ? 'frozen' : 'selected');
  const liveModelMode = liveMode === 'frozen' ? 'Frozen detector pilot' : liveMode === 'fit' ? 'Fit on this run (exploratory)' : 'Selected model (Settings default)';
  const frozenLiveOff = liveMode === 'frozen' && pilot.data?.live_enabled !== true;

  useEffect(() => {
    if (!settingsData?.settings || analysisOptsSeeded) return;
    setAnalysisOpts(defaultAnalysisOptions(settingsData.settings as Record<string, any>));
    setAnalysisOptsSeeded(true);
  }, [settingsData, analysisOptsSeeded]);

  function pushLog(message: string, level: OutputLogLine['level'] = 'info') {
    queryClient.setQueryData<OutputLogLine[]>(TELEMETRY_OUTPUT_LOG_KEY, (prev) =>
      appendOutputLine(prev, message, level)
    );
  }

  // --- START MODIFICATION ---
  // Poll analyze progress into OUTPUT while mutation is in flight
  useEffect(() => {
    if (!analyzePending) return;
    let lastSeq = -1;
    let cancelled = false;
    const tick = async () => {
      try {
        const p = await api.getTelemetryAnalyzeProgress();
        if (cancelled || !p?.message) return;
        if (p.seq === lastSeq) return;
        lastSeq = p.seq;
        pushLog(`[progress] ${p.message}`, p.phase === 'error' ? 'error' : 'info');
        queryClient.setQueryData<AnalyzeUiState>(ANALYZE_UI_KEY, (prev) => ({
          ...(prev || ANALYZE_UI_IDLE),
          phase: prev?.phase === 'running' ? 'running' : prev?.phase || 'running',
          progress: p.message,
        }));
      } catch {
        // ignore transient poll errors during long analyze
      }
    };
    void tick();
    const id = window.setInterval(tick, 500);
    return () => {
      cancelled = true;
      window.clearInterval(id);
    };
  }, [analyzePending, queryClient]);
  // --- END MODIFICATION ---

  const analyzeProgressLabel = analyzeUi.progress || null;

  const primaryOptions = useMemo(
    () => listPrimaryConnectOptions(settingsDoc),
    [settingsData]
  );
  const primaryInfraId = resolvePrimaryInfraId(settingsDoc);

  // Pending queue query
  const pendingQuery = useQuery({
    queryKey: ['pending'],
    queryFn: api.getPending,
    refetchInterval: 3000,
  });
  const { data: pendingData } = pendingQuery;

  const experiments = pendingData?.pending || [];
  const activeInfraId = pendingData?.active_infra_id ?? primaryInfraId;


  // Analyze mutation — provider from Settings cascade; job survives route unmount
  const analyzeMutation = useMutation({
    mutationKey: ANALYZE_MUTATION_KEY,
    scope: { id: 'analyze-telemetry' },
    mutationFn: async (force: boolean) => {
      if (liveMode === 'frozen') {
        if (frozenLiveOff) throw new Error('Frozen live pilot is OFF. Enable it explicitly in the server terminal and restart.');
        queryClient.setQueryData<AnalyzeUiState>(ANALYZE_UI_KEY, { phase: 'running' });
        const end = Math.floor(Date.now() / 60000) * 60 - 60;
        const res = await api.analyzeFrozenWindow(end - Math.round(lookbackHours * 60) * 60, end);
        queryClient.setQueryData(ANALYZE_REVIEW_KEY, reviewWithModelDecision(res));
        queryClient.setQueryData<AnalyzeUiState>(ANALYZE_UI_KEY, { phase: 'success', outcome: 'Frozen live analysis complete. No scenarios were staged.' });
        return res;
      }
      const pinLabel = labelForInfraId(connectedTargets, activeInfraId);
      const unavailable = ingestMode === 'custom' && selectedSignalIds.size === 0 ? 'Select at least one metric to proceed' : null;
      if (!SYNTHETIC_DEMO && unavailable) {
        const msg = unavailable;
        pushLog(msg, 'error');
        queryClient.setQueryData<AnalyzeUiState>(ANALYZE_UI_KEY, {
          phase: 'error',
          error: msg,
        });
        throw Object.assign(new Error(msg), { status: 422 });
      }
      const custom_queries =
        ingestMode === 'custom'
          ? (guidedCatalog?.queries || [])
              .filter((q) => selectedSignalIds.has(q.id))
              .map((q) => ({ ...q }))
          : undefined;

      // Legacy GUI: persist advanced knobs before pipeline
      const raw = [
        analysisOpts.weightConfidence,
        analysisOpts.weightHistorical,
        analysisOpts.weightCoverage,
        analysisOpts.weightSafety,
      ];
      const total = raw.reduce((a, b) => a + b, 0) || 1;
      const nextSettings = {
        ...settingsDoc,
        anomaly: {
          ...(settingsDoc.anomaly || {}),
          clustering_mode: analysisOpts.clusteringMode,
          n_clusters: analysisOpts.nClusters,
          contamination: analysisOpts.contamination,
        },
        features: {
          ...(settingsDoc.features || {}),
          zscore_threshold: analysisOpts.zscoreThreshold,
          rolling_window_seconds: analysisOpts.rollingWindowSeconds,
          resample_step_seconds: analysisOpts.resampleStepSeconds,
        },
        ranking: {
          ...(settingsDoc.ranking || {}),
          weight_confidence: raw[0] / total,
          weight_historical: raw[1] / total,
          weight_coverage: raw[2] / total,
          weight_safety: raw[3] / total,
        },
        safety: {
          ...(settingsDoc.safety || {}),
          max_affected_nodes: analysisOpts.maxAffectedNodes,
          blocked_namespaces: analysisOpts.blockedNamespaces
            .split(',')
            .map((s) => s.trim())
            .filter(Boolean),
        },
      };
      if (!SYNTHETIC_DEMO) {
        pushLog('Persisting analysis options → settings…');
        await api.updateSettings(nextSettings);
        await queryClient.invalidateQueries({ queryKey: ['settings'] });
      }

      pushLog(
        `Running analysis (lookback=${lookbackHours}h, generate=${analysisOpts.generateScenarios}, skip_gk=${analysisOpts.skipGatekeeper})…`
      );
      queryClient.setQueryData<AnalyzeUiState>(ANALYZE_UI_KEY, { phase: 'running', progress: 'Starting…' });
      try {
        const res = await api.analyzeTelemetry({
          lookback_hours: lookbackHours,
          force,
          ingest_mode: ingestMode,
          custom_queries,
          scope_namespace:
            String(settingsDoc.ingest?.scope_namespace || '').trim() || undefined,
          skip_gatekeeper: analysisOpts.skipGatekeeper,
          generate_scenarios: !SYNTHETIC_DEMO && analysisOpts.generateScenarios,
          live_model_mode: liveMode === 'fit' ? 'fit' : 'configured',
          clustering_mode: analysisOpts.clusteringMode,
          n_clusters: analysisOpts.nClusters,
        });
        if (res.review) {
          queryClient.setQueryData<AnalyzeReview>(ANALYZE_REVIEW_KEY, reviewWithModelDecision(res, 'Configured Settings default or explicit exploratory live fit; no model override.'));
        }
        const outcome = formatAnalyzeOutcome(res, pinLabel);
        pushLog(outcome, res.generated_experiments_count ? 'ok' : 'warn');
        queryClient.setQueryData<AnalyzeUiState>(ANALYZE_UI_KEY, {
          phase: 'success',
          outcome,
        });
        return res;
      } catch (err: any) {
        if (err?.status === 409) {
          pushLog('Queue conflict — confirm force replace', 'warn');
          queryClient.setQueryData<AnalyzeUiState>(ANALYZE_UI_KEY, {
            phase: 'conflict',
            replaceConfirmNeeded: true,
          });
        } else {
          pushLog(err?.message || 'Telemetry analysis failed', 'error');
          queryClient.setQueryData<AnalyzeUiState>(ANALYZE_UI_KEY, {
            phase: 'error',
            error: err?.message || 'Telemetry analysis failed',
          });
        }
        throw err;
      }
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['pending'] });
      queryClient.invalidateQueries({ queryKey: ['status'] });
    },
    onError: (error: Error) => {
      if (liveMode === 'frozen') queryClient.setQueryData<AnalyzeUiState>(ANALYZE_UI_KEY, { phase: 'error', error: error.message });
    },
  });

  const llmTestMutation = useMutation({
    mutationFn: () => api.checkAi(),
    onSuccess: (res) => {
      const msg = `${res.ok ? 'ok' : 'fail'} ${res.provider}${res.model ? `/${res.model}` : ''} — ${res.message}`;
      setLlmTestMsg(msg);
      pushLog(`LLM test: ${msg}`, res.ok ? 'ok' : 'error');
    },
    onError: (err: Error) => {
      setLlmTestMsg(err.message);
      pushLog(`LLM test failed: ${err.message}`, 'error');
    },
  });

  const discoverMutation = useMutation({
    mutationFn: () =>
      api.guidedDiscover({
        namespace:
          String(settingsDoc.ingest?.scope_namespace || '').trim() ||
          String(settingsDoc.connect?.kubernetes?.default_namespace || '').trim() ||
          undefined,
      }),
    onSuccess: (catalog) => {
      setDiscoverError(null);
      setGuidedCatalog(catalog);
      const suggested = new Set(
        (catalog.queries || []).filter((q) => q.suggested).map((q) => q.id)
      );
      setSelectedSignalIds(suggested.size ? suggested : new Set());
      pushLog(
        `Guided discovery: ${catalog.query_count} candidates, ${catalog.suggested_count} suggested (${catalog.stack_summary || 'live'})`,
        'ok'
      );
    },
    onError: (err: Error) => {
      setGuidedCatalog(null);
      setSelectedSignalIds(new Set());
      setDiscoverError(err.message || 'Guided discovery failed');
      pushLog(err.message || 'Guided discovery failed', 'error');
    },
  });

  // MODIFIED: legacy GUI — Check connection unlocks ingest mode + prefetches catalog
  const checkMutation = useMutation({
    mutationFn: () => api.checkTelemetry(),
    onSuccess: (res) => {
      const promMsg = res.prometheus?.message || '';
      const lokiMsg = res.loki?.message || '';
      const allOk = Boolean(res.prometheus?.connected && res.loki?.connected);
      setCheckStatus(`prometheus: ${promMsg}  |  loki: ${lokiMsg}`);
      setTelemetryConnected(allOk);
      setGuidedCatalog(null);
      setSelectedSignalIds(new Set());
      setDiscoverError(null);
      pushLog(`Check connection: prometheus=${promMsg} | loki=${lokiMsg}`, allOk ? 'ok' : 'warn');
      if (!allOk) {
        setIngestMode('default');
        return;
      }
      // Prefetch guided catalog in background (warm Custom panel)
      discoverMutation.mutate();
    },
    onError: (err: Error) => {
      setTelemetryConnected(false);
      setIngestMode('default');
      setGuidedCatalog(null);
      setSelectedSignalIds(new Set());
      setCheckStatus(err.message || 'Check connection failed');
      pushLog(err.message || 'Check connection failed', 'error');
    },
  });

  const customAnalyzeBlocked =
    ingestMode === 'custom' && (selectedSignalIds.size === 0 || !guidedCatalog);

  function applySuggestedSignals(queries: DiscoveredSignal[]) {
    setSelectedSignalIds(new Set(queries.filter((q) => q.suggested).map((q) => q.id)));
  }

  async function onPrimaryTargetChange(infraId: string) {
    if (!infraId || infraId === primaryInfraId) return;
    setTargetSaving(true);
    queryClient.setQueryData<AnalyzeUiState>(ANALYZE_UI_KEY, ANALYZE_UI_IDLE);
    try {
      const next = applyPrimaryConnect(settingsDoc, infraId);
      await api.updateSettings(next);
      await queryClient.invalidateQueries({ queryKey: ['settings'] });
      await queryClient.invalidateQueries({ queryKey: ['pending'] });
    } catch (err: any) {
      queryClient.setQueryData<AnalyzeUiState>(ANALYZE_UI_KEY, {
        phase: 'error',
        error: err.message || 'Failed to update execution profile',
      });
    } finally {
      setTargetSaving(false);
    }
  }

  return (
    <div className="analyze-workspace">
      <header className="analyze-header"><div><h1>Analyze</h1><p>Understand a capture. Decide what to do next.</p></div>
        <Link className="approval-shortcut" to="/experiments?tab=approvals">Pending approvals <strong>{pendingData ? experiments.length : '—'}</strong></Link>
      </header>
      <CaptureAnalyzePanel />
      <details className="live-tools" id="live-tools"><summary>Live tools (advanced)</summary>
      <div className="advanced-body">
      {/* Top Banner: Telemetry & AI Advisor */}
      <div className="bg-industrial-900 border border-industrial-800 rounded-lg p-5 flex flex-col lg:flex-row justify-between items-start lg:items-center gap-4">
        <div>
          <div className="flex items-center gap-2">
            <Sparkles className="w-5 h-5 text-cyan-400" />
            <h2 className="text-lg font-bold text-zinc-100 tracking-tight font-mono">
              Live analysis and scenario generation
            </h2>
          </div>
          <p className="text-xs text-zinc-400 mt-1 max-w-2xl font-mono">
            Use the frozen pilot, the configured Settings model, or an explicit exploratory fit. Frozen analysis never stages scenarios.
            No inject without HITL approval.
          </p>
        </div>

        {/* Analysis Trigger Controls */}
        <div className="flex flex-wrap items-center gap-3 bg-industrial-950 p-2.5 rounded border border-industrial-800 font-mono text-xs">
          <div className="flex items-center gap-1.5">
            <span className="text-zinc-400">Lookback:</span>
            <input
              type="number"
              min={1}
              max={liveMode === 'frozen' ? 24 : 168}
              value={lookbackHours}
              onChange={(e) => setLookbackHours(Number(e.target.value))}
              className="w-16 bg-industrial-900 border border-industrial-700 px-2 py-1 rounded text-zinc-100 text-center focus:border-cyan-500 focus:outline-none"
            />
            <span className="text-zinc-500">hrs</span>
          </div>

          <div className="flex items-center gap-1.5" data-testid="telemetry-active-llm">
            <span className="text-zinc-400">LLM:</span>
            <span className="rounded border border-industrial-700 bg-industrial-900 px-2 py-1 text-zinc-200">
              {activeProvider}
              {activeModel ? ` / ${activeModel}` : ''}
            </span>
          </div>

          <label>Analysis mode
            <select aria-label="Live analysis mode" value={liveMode} disabled={analyzePending || anyAnalysisBusy}
              onChange={event => { setChosenLiveMode(event.target.value as 'frozen' | 'selected' | 'fit'); setLookbackHours(hours => Math.min(hours, 24)); }}>
              <option value="frozen">Frozen detector pilot</option>
              <option value="selected">Selected model (Settings default)</option>
              <option value="fit">Fit on this run (exploratory, live only)</option>
            </select>
          </label>
          <span className="text-zinc-400">{liveModelMode}</span>
          {frozenLiveOff && <p role="status">Frozen live pilot is OFF. Enable the documented server toggle and restart.</p>}
          <button
            onClick={() => analyzeMutation.mutate(false)}
            disabled={analyzePending || anyAnalysisBusy || frozenLiveOff || (liveMode !== 'frozen' && !SYNTHETIC_DEMO && (!primaryInfraId || customAnalyzeBlocked))}
            data-testid="analyze-telemetry-btn"
            title={analyzePending && analyzeProgressLabel ? analyzeProgressLabel : undefined}
            className="flex items-center gap-1.5 px-3 py-1.5 bg-cyan-600 hover:bg-cyan-500 disabled:opacity-50 text-white font-medium rounded transition max-w-xs"
          >
            {analyzePending ? (
              <RotateCcw className="w-3.5 h-3.5 animate-spin shrink-0" />
            ) : (
              <Sparkles className="w-3.5 h-3.5 shrink-0" />
            )}
            <span className="truncate">
              {analyzePending
                ? analyzeProgressLabel
                  ? `Analyzing… ${analyzeProgressLabel}`
                  : 'Analyzing…'
                : 'Analyze Telemetry'}
            </span>
          </button>
        </div>
      </div>

      <CaptureAnalyzePanel />
      {/* --- START MODIFICATION --- */}
      {/* Legacy GUI Guided Discovery / golden signals on Telemetry tab */}
      <GuidedSignalsPanel
        ingestMode={ingestMode}
        onIngestModeChange={(mode) => {
          setIngestMode(mode);
          setDiscoverError(null);
          if (mode === 'default') {
            setSelectedSignalIds(new Set());
            return;
          }
          // Custom: use prefetched catalog; if empty, re-trigger discover
          if (guidedCatalog) {
            applySuggestedSignals(guidedCatalog.queries || []);
          } else if (telemetryConnected && !discoverMutation.isPending) {
            discoverMutation.mutate();
          }
        }}
        catalog={guidedCatalog}
        discovering={discoverMutation.isPending}
        discoverError={discoverError}
        selectedIds={selectedSignalIds}
        onToggle={(id) => {
          setSelectedSignalIds((prev) => {
            const next = new Set(prev);
            if (next.has(id)) next.delete(id);
            else next.add(id);
            return next;
          });
        }}
        onSuggested={() => applySuggestedSignals(guidedCatalog?.queries || [])}
        onSelectAll={() =>
          setSelectedSignalIds(new Set((guidedCatalog?.queries || []).map((q) => q.id)))
        }
        onDeselectAll={() => setSelectedSignalIds(new Set())}
        onRediscover={() => discoverMutation.mutate()}
        telemetryConnected={telemetryConnected}
        checking={checkMutation.isPending}
        checkStatus={checkStatus}
        onCheckConnection={() => checkMutation.mutate()}
      />

      <TelemetryAnalysisOptions
        value={analysisOpts}
        onChange={setAnalysisOpts}
        llmProvider={activeProvider}
        llmModel={activeModel}
        onTestLlm={() => llmTestMutation.mutate()}
        testingLlm={llmTestMutation.isPending}
        llmTestMsg={llmTestMsg}
      />

      {/* --- START MODIFICATION --- */}
      {/* MS-advisor-target-honesty: mandatory Active Primary binding */}
      <div
        className="bg-industrial-900 border border-cyan-900/60 rounded-lg p-4 font-mono text-xs space-y-2"
        data-testid="advisor-target-banner"
      >
        <div className="font-semibold uppercase tracking-wider text-cyan-300">
          Execution profile
        </div>
        <p className="text-zinc-500 text-[11px]">
          Live analysis stages experiments against this saved execution profile. Changing this selection saves it
          for execution. It does not change the Overview view filter.
        </p>
        <label className="block text-zinc-400 max-w-xl">
          Execution profile
          <select
            data-testid="advisor-target-select"
            value={primaryInfraId || ''}
            disabled={targetSaving || primaryOptions.length === 0}
            onChange={(e) => onPrimaryTargetChange(e.target.value)}
            className="mt-1 w-full rounded border border-industrial-700 bg-industrial-950 px-3 py-1.5 text-zinc-200"
          >
            {primaryOptions.length === 0 ? (
              <option value="">No configured Connect profile — open Settings → Connect</option>
            ) : (
              primaryOptions.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.type} · {o.profileName || o.label}
                </option>
              ))
            )}
          </select>
        </label>
        <div className="text-zinc-400" data-testid="advisor-target-active-label">
          Saved execution profile:{' '}
          <span className="text-zinc-200">
            {labelForInfraId(connectedTargets.length ? connectedTargets : primaryOptions, primaryInfraId)}
          </span>
          {primaryInfraId ? (
            <span className="text-zinc-600 ml-2">{primaryInfraId}</span>
          ) : null}
        </div>
        <Link to="/settings" className="text-cyan-400 hover:underline text-[11px]">
          Manage profiles → Settings Lab Profile / Connect
        </Link>
      </div>
      {/* --- END MODIFICATION --- */}

      {/* Lab Mesh PR3: Prepare / End-lab */}
      <LabMeshPanel />

      {/* 409 Conflict Banner: Unapproved Queue Replacement Prompt */}
      {replaceConfirmNeeded && (
        <div className="bg-amber-950/80 border border-amber-600 rounded-lg p-4 flex items-center justify-between font-mono text-xs text-amber-200">
          <div className="flex items-center gap-3">
            <AlertTriangle className="w-5 h-5 text-amber-400 shrink-0" />
            <div>
              <div className="font-bold uppercase tracking-wider">Unapproved Scenarios Pending in Queue</div>
              <div className="text-amber-300/90 text-[11px] mt-0.5">
                The approval queue contains {experiments.length} unapproved scenario(s). Running new analysis will overwrite them.
              </div>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={() =>
                queryClient.setQueryData<AnalyzeUiState>(ANALYZE_UI_KEY, ANALYZE_UI_IDLE)
              }
              className="px-3 py-1.5 bg-zinc-800 hover:bg-zinc-700 text-zinc-300 rounded"
            >
              Cancel
            </button>
            <button
              onClick={() => analyzeMutation.mutate(true)}
              className="px-3 py-1.5 bg-amber-600 hover:bg-amber-500 text-ink font-bold rounded"
            >
              Force Replace Queue (?force=true)
            </button>
          </div>
        </div>
      )}

      {analysisError && (
        <div
          className="bg-rose-950/70 border border-rose-700 rounded p-3 text-xs text-rose-300 font-mono flex items-center gap-2"
          data-testid="advisor-analysis-error"
        >
          <AlertTriangle className="w-4 h-4 text-rose-400" />
          <span>{analysisError}</span>
        </div>
      )}

      {analysisOutcome && (
        <div
          className="bg-emerald-950/40 border border-emerald-800 rounded p-3 text-xs text-emerald-200 font-mono flex items-center gap-2"
          data-testid="advisor-analysis-outcome"
        >
          <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
          <span>{analysisOutcome}</span>
        </div>
      )}

      {/* --- START MODIFICATION --- */}
      {/* Legacy Step 3: Evidence (incl. timeline graph) / Triage / Scenarios */}
      {reviewApprovalError && <p role="alert">{reviewApprovalError}</p>}
      {analyzeReview ? (
        <TelemetryReviewPanel
          review={analyzeReview}
          onApproveScenario={scenario => {
            if (!scenario.scenario_id) { setReviewApprovalError('This saved review has no scenario identity. Review the current queue in Experiments before approving.'); return; }
            navigate(`/experiments?tab=approvals&scenario=${encodeURIComponent(scenario.scenario_id)}`);
          }}
        />
      ) : null}
      {/* --- END MODIFICATION --- */}

      </div></details>
      {/* --- START MODIFICATION --- */}
      {/* Legacy OUTPUT dock — session stream under Telemetry workspace */}
      <div className="analysis-output">
        <TelemetryOutputLog
          collapsed={outputCollapsed}
          onToggle={() => setOutputCollapsed((v) => !v)}
        />
      </div>
      {/* --- END MODIFICATION --- */}


    </div>
  );
};
