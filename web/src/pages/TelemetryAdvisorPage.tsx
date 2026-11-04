import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery, useMutation, useQueryClient, useIsMutating } from '@tanstack/react-query';
import {
  Sparkles,
  ShieldAlert,
  Trash2,
  Play,
  RotateCcw,
  CheckCircle2,
  AlertTriangle,
  Layers,
  Cpu,
} from 'lucide-react';
import { api } from '../lib/api';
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
import { QueryFeedback } from '../components/QueryFeedback';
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
import { PendingExperiment } from '../types';
import { ConfirmDialog } from '../components/ConfirmDialog';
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
    modelPath: '',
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
  const { connectedTargets } = useInfraContext();

  // HITL Queue State
  const [selectedExperiment, setSelectedExperiment] = useState<{
    index: number;
    exp: PendingExperiment;
  } | null>(null);
  const [armConfirmed, setArmConfirmed] = useState(false);
  const [armError, setArmError] = useState<string | null>(null);
  const [armChecking, setArmChecking] = useState(false);
  const armDialog = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!selectedExperiment || !armDialog.current) return;
    const previous = document.activeElement as HTMLElement | null;
    const dialog = armDialog.current;
    dialog.querySelector<HTMLButtonElement>('button')?.focus();
    const trap = (event: KeyboardEvent) => {
      if (event.key !== 'Tab') return;
      const elements = [...dialog.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), a[href]')];
      const first = elements[0], last = elements[elements.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
    };
    dialog.addEventListener('keydown', trap);
    return () => { dialog.removeEventListener('keydown', trap); if (previous?.isConnected) previous.focus(); };
  }, [selectedExperiment]);
  const [rejectAllOpen, setRejectAllOpen] = useState(false);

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

  const { data: mlModelsData } = useQuery({
    queryKey: ['ml-models'],
    queryFn: api.getMlModels,
  });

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
  const mismatched = experiments.filter(
    (e) => e.infra_id && activeInfraId && e.infra_id !== activeInfraId
  );

  // Approve mutation
  async function openApproval(scenario: { scenario_id?: string }) {
    setArmConfirmed(false);
    setArmError(null);
    setArmChecking(true);
    try {
      const fresh = await api.getPending();
      queryClient.setQueryData(['pending'], fresh);
      const matches = fresh.pending.filter(exp => scenario.scenario_id && exp.scenario_id === scenario.scenario_id);
      if (matches.length !== 1) throw new Error('The approval queue changed. Review the current scenario before confirming.');
      const exp = matches[0];
      if (exp.consumed || exp.arm_allowed === false || (exp.readiness_state && exp.readiness_state !== 'ready'))
        throw new Error('This scenario is not ready to run. Review its readiness in the approval queue.');
      setSelectedExperiment({ index: exp.index ?? fresh.pending.indexOf(exp), exp });
    } catch (err) { setArmError((err as Error).message); }
    finally { setArmChecking(false); }
  }
  const approveMutation = useMutation({
    mutationFn: async (selected: { index: number; exp: PendingExperiment }) => {
      const fresh = await api.getPending();
      queryClient.setQueryData(['pending'], fresh);
      const matches = fresh.pending.filter(exp => selected.exp.scenario_id && exp.scenario_id === selected.exp.scenario_id);
      if (matches.length !== 1 || matches[0].infra_id !== selected.exp.infra_id)
        throw new Error('The approval queue changed. Cancel and review the current scenario before confirming.');
      const exp = matches[0];
      if (exp.consumed || exp.arm_allowed === false || (exp.readiness_state && exp.readiness_state !== 'ready'))
        throw new Error('This scenario is no longer ready. Cancel and review its readiness.');
      return api.approvePending(exp.index ?? fresh.pending.indexOf(exp), exp.scenario_id!);
    },
    onSuccess: (res) => {
      // Always refresh readiness from backend after approve attempt.
      queryClient.invalidateQueries({ queryKey: ['pending'] });
      queryClient.invalidateQueries({ queryKey: ['status'] });
      queryClient.invalidateQueries({ queryKey: ['history'] });
      queryClient.invalidateQueries({ queryKey: ['lab-mesh'] });
      // --- START MODIFICATION ---
      // Capability drift / Arm blocked: keep dialog, surface reason, never fake success.
      if (!res.ran) {
        setArmConfirmed(false);
        setArmError(res.reason || 'Approve failed: could not execute');
        return;
      }
      setSelectedExperiment(null);
      setArmConfirmed(false);
      setArmError(null);
      // --- END MODIFICATION ---
    },
    onError: (err: any) => {
      // MODIFIED: MS-Q1 — surface 409 pin mismatch in the arm dialog
      setArmError(err.message || 'Approval failed');
    },
  });

  // Reject single mutation
  const rejectMutation = useMutation({
    mutationFn: (index: number) => api.rejectPending(index),
    onError: (error: Error) => setArmError(error.message || 'Reject failed'),
    onSuccess: () => {
      setArmError(null);
      queryClient.invalidateQueries({ queryKey: ['pending'] });
      queryClient.invalidateQueries({ queryKey: ['status'] });
    },
  });

  // Reject all mutation
  const rejectAllMutation = useMutation({
    mutationFn: () => api.rejectAllPending(),
    onError: (error: Error) => setArmError(error.message || 'Reject all failed'),
    onSuccess: () => {
      setArmError(null);
      setRejectAllOpen(false);
      queryClient.invalidateQueries({ queryKey: ['pending'] });
      queryClient.invalidateQueries({ queryKey: ['status'] });
    },
  });

  // Analyze mutation — provider from Settings cascade; job survives route unmount
  const analyzeMutation = useMutation({
    mutationKey: ANALYZE_MUTATION_KEY,
    scope: { id: 'analyze-telemetry' },
    mutationFn: async (force: boolean) => {
      const pinLabel = labelForInfraId(connectedTargets, activeInfraId);
      if (ingestMode === 'custom' && selectedSignalIds.size === 0) {
        const msg = 'Select at least one metric to proceed';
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
      pushLog('Persisting analysis options → settings…');
      await api.updateSettings(nextSettings);
      await queryClient.invalidateQueries({ queryKey: ['settings'] });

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
          generate_scenarios: analysisOpts.generateScenarios,
          model_path: analysisOpts.modelPath || undefined,
          clustering_mode: analysisOpts.clusteringMode,
          n_clusters: analysisOpts.nClusters,
        });
        if (res.review) {
          queryClient.setQueryData<AnalyzeReview>(ANALYZE_REVIEW_KEY, reviewWithModelDecision(res));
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
        <a className="approval-shortcut" href="#approvals">Pending approvals <strong>{pendingData ? experiments.length : '—'}</strong></a>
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
            Analyze live Prometheus/Loki with the selected model or dynamic fit; optionally generate scenarios.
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
              max={168}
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

          <span className="text-zinc-400">Selected model / dynamic fit</span>
          <button
            onClick={() => analyzeMutation.mutate(false)}
            disabled={analyzePending || anyAnalysisBusy || !primaryInfraId || customAnalyzeBlocked}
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
        mlModels={mlModelsData?.models || [{ label: 'None (Dynamic Fit)', path: '' }]}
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
          for execution. It does not change the Dashboard view filter.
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
      {armChecking && <p role="status">Checking the current approval queue…</p>}
      {analyzeReview ? (
        <TelemetryReviewPanel
          review={analyzeReview}
          onApproveScenario={openApproval}
          onRejectAll={() => setRejectAllOpen(true)}
        />
      ) : null}
      {/* --- END MODIFICATION --- */}

      </div></details>
      {/* HITL Table Section */}
      <div id="approvals" className="bg-industrial-900 border border-industrial-800 rounded-lg overflow-hidden">
        {/* Table Header Controls */}
        <div className="p-4 border-b border-industrial-800 flex justify-between items-center bg-industrial-950">
          <div className="flex items-center gap-2">
            <ShieldAlert className="w-4 h-4 text-amber-400" />
            <h2 className="text-sm font-semibold font-mono text-zinc-200 uppercase tracking-wider">
              Pending Human-In-The-Loop Approvals
            </h2>
            <span className="px-2 py-0.5 rounded-full text-xs font-mono font-bold bg-amber-950 text-amber-300 border border-amber-800">
              {pendingData ? experiments.length : '—'}
            </span>
          </div>

          {experiments.length > 0 && (
            <button
              onClick={() => setRejectAllOpen(true)}
              disabled={rejectAllMutation.isPending}
              className="flex items-center gap-1.5 px-3 py-1 bg-industrial-800 hover:bg-rose-950 text-zinc-400 hover:text-rose-300 border border-industrial-700 hover:border-rose-800 rounded text-xs font-mono transition"
            >
              <Trash2 className="w-3.5 h-3.5" />
              <span>Reject All</span>
            </button>
          )}
        </div>

        {/* MODIFIED: MS-Q1 — pin≠Active inject banner (Settings Active, not Dashboard filter) */}
        {mismatched.length > 0 && (
          <div
            className="px-4 py-3 bg-amber-950/50 border-b border-amber-800 text-xs font-mono text-amber-100"
            data-testid="queue-pin-mismatch-banner"
          >
            <span className="font-semibold text-amber-300">{mismatched.length}</span> queued
            item(s) pinned to a different execution profile than the saved selection (
            <span className="text-zinc-200">
              {labelForInfraId(connectedTargets, activeInfraId)}
            </span>
            ). Approve will return 409 until you restore the matching execution profile in Settings — no silent
            retarget (MS-Q0/Q1).
          </div>
        )}

        <ConfirmDialog
          open={rejectAllOpen}
          mode="danger"
          title="Reject All Pending"
          description={`Clear ${experiments.length} unapproved scenario(s) from the HITL queue.`}
          confirmLabel="REJECT ALL"
          requireArm
          armLabel="I confirm clearing the entire pending approval queue."
          confirmDisabled={rejectAllMutation.isPending}
          onCancel={() => setRejectAllOpen(false)}
          onConfirm={() => rejectAllMutation.mutate()}
        />

        <QueryFeedback label="Approval queue" query={pendingQuery} />
        {armError && !selectedExperiment && <p role="alert" className="p-4 text-rose-400">{armError}</p>}
        {/* Table Content */}
        {!pendingData ? null : experiments.length === 0 ? (
          <div className="p-12 text-center font-mono space-y-2">
            <CheckCircle2 className="w-8 h-8 text-zinc-600 mx-auto" />
            <div className="text-xs text-zinc-400">Approval queue is empty. Orchestrator status: {pendingData?.state ?? 'unknown'}.</div>
            <div className="text-[11px] text-zinc-600">
              Trigger anomaly analysis above or stage scenarios from the Scenario Catalog.
            </div>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left font-mono text-xs border-collapse">
              <thead>
                <tr className="border-b border-industrial-800 bg-industrial-950/60 text-zinc-400 text-[11px] uppercase tracking-wider">
                  <th className="py-3 px-4 font-medium">Scenario / Hypothesis</th>
                  <th className="py-3 px-4 font-medium">Pinned profile</th>
                  <th className="py-3 px-4 font-medium">Target</th>
                  <th className="py-3 px-4 font-medium">Faults</th>
                  <th className="py-3 px-4 font-medium">Origin & Confidence</th>
                  <th className="py-3 px-4 font-medium text-right">Action Gate</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-industrial-800">
                {experiments.map((exp, idx) => (
                  <tr
                    key={idx}
                    className="hover:bg-industrial-850/50 transition-colors"
                  >
                    {/* Column 1: Name & Hypothesis */}
                    <td className="py-3.5 px-4 align-top max-w-sm">
                      <div className="font-semibold text-zinc-100 flex items-center gap-1.5">
                        <span>{exp.name}</span>
                        {exp.consumed && (
                          <span className="text-[10px] px-1.5 py-0.2 rounded bg-zinc-800 text-zinc-400 border border-zinc-700">
                            consumed
                          </span>
                        )}
                      </div>
                      {exp.hypothesis && (
                        <div className="text-[11px] text-zinc-400 mt-1 line-clamp-2">
                          {exp.hypothesis}
                        </div>
                      )}
                    </td>

                    {/* MODIFIED: MS-Q1 — pinned infra_id / profile */}
                    <td className="py-3.5 px-4 align-top whitespace-nowrap">
                      <div
                        className={`text-[11px] ${
                          exp.infra_id && activeInfraId && exp.infra_id !== activeInfraId
                            ? 'text-amber-300'
                            : 'text-cyan-300'
                        }`}
                        data-testid={`queue-pin-${idx}`}
                      >
                        {labelForInfraId(connectedTargets, exp.infra_id)}
                      </div>
                      <div className="text-[10px] text-zinc-500 mt-0.5 font-mono">
                        {exp.infra_id || '—'}
                      </div>
                    </td>

                    {/* Column 2: Target & Namespace */}
                    <td className="py-3.5 px-4 align-top whitespace-nowrap">
                      <div className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-industrial-950 border border-industrial-800 text-cyan-300">
                        <Cpu className="w-3 h-3 text-cyan-400" />
                        <span>{exp.target}</span>
                      </div>
                      {exp.namespace && (
                        <div className="text-[10px] text-zinc-500 mt-0.5">
                          ns: <span className="text-zinc-400">{exp.namespace}</span>
                        </div>
                      )}
                    </td>

                    {/* Column 3: Fault Types */}
                    <td className="py-3.5 px-4 align-top">
                      <div className="flex flex-wrap gap-1">
                        {exp.fault_types.map((f, fIdx) => (
                          <span
                            key={fIdx}
                            className="px-2 py-0.5 rounded bg-rose-950/60 text-rose-300 border border-rose-900 text-[10px]"
                          >
                            {f}
                          </span>
                        ))}
                      </div>
                    </td>

                    {/* Column 4: Origin & Confidence */}
                    <td className="py-3.5 px-4 align-top whitespace-nowrap">
                      <div className="flex items-center gap-2">
                        {exp.origin === 'ai_advisor' ? (
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-cyan-950/70 border border-cyan-800 text-cyan-300 text-[10px]">
                            <Sparkles className="w-3 h-3" />
                            AI Advisor
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-purple-950/70 border border-purple-800 text-purple-300 text-[10px]">
                            <Layers className="w-3 h-3" />
                            Catalog
                          </span>
                        )}

                        {exp.confidence !== null && exp.confidence !== undefined && (
                          <span className="text-[11px] font-semibold text-emerald-400">
                            {Math.round(exp.confidence * 100)}%
                          </span>
                        )}
                      </div>

                      {exp.sci_score !== null && exp.sci_score !== undefined && (
                        <div className="text-[10px] text-zinc-500 mt-1">
                          SCI: <span className="text-zinc-300">{exp.sci_score.toFixed(2)}</span>
                        </div>
                      )}
                    </td>

                    {/* Column 5: Action Gate */}
                    <td className="py-3.5 px-4 align-top text-right whitespace-nowrap space-x-2">
                      {exp.readiness_state && exp.readiness_state !== 'ready' ? (
                        <div
                          className="text-[10px] text-amber-400/90 mb-1 max-w-[14rem] text-right ml-auto"
                          title={(exp.readiness_reasons || []).join('; ')}
                        >
                          {exp.readiness_state}
                        </div>
                      ) : null}
                      <button
                        data-testid={`arm-approve-${idx}`}
                        onClick={() => {
                          void openApproval(exp);
                        }}
                        disabled={
                          armChecking || approveMutation.isPending ||
                          exp.arm_allowed === false ||
                          (exp.readiness_state != null && exp.readiness_state !== 'ready')
                        }
                        className="px-3 py-1.5 bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 disabled:cursor-not-allowed text-white font-medium rounded text-xs transition inline-flex items-center gap-1 shadow-sm"
                      >
                        <Play className="w-3 h-3 fill-current" />
                        <span>Arm & Approve</span>
                      </button>

                      <button
                        onClick={() => rejectMutation.mutate(idx)}
                        disabled={rejectMutation.isPending}
                        title="Remove single scenario from queue"
                        className="p-1.5 text-zinc-400 hover:text-rose-400 hover:bg-industrial-950 rounded border border-transparent hover:border-industrial-700 transition inline-flex items-center"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* --- START MODIFICATION --- */}
      {/* Legacy OUTPUT dock — session stream under Telemetry workspace */}
      <div className="analysis-output">
        <TelemetryOutputLog
          collapsed={outputCollapsed}
          onToggle={() => setOutputCollapsed((v) => !v)}
        />
      </div>
      {/* --- END MODIFICATION --- */}

      {/* Arm Injection Confirmation Modal */}
      {selectedExperiment && (
        <div className="fixed inset-0 bg-scrim/80 backdrop-blur-sm z-50 flex items-center justify-center p-4">
          <div ref={armDialog} role="dialog" aria-modal="true" aria-labelledby="arm-dialog-heading" className="arm-dialog bg-industrial-900 border-2 border-amber-500 rounded-lg max-w-lg w-full p-6 shadow-2xl font-mono space-y-4">
            <div className="flex items-center gap-3 text-amber-400">
              <ShieldAlert className="w-8 h-8 shrink-0" />
              <div>
                <h3 id="arm-dialog-heading" className="text-base font-bold uppercase tracking-wider text-zinc-100">
                  ARM INJECTION — THIS IS NOT A DRILL
                </h3>
                <p className="text-xs text-amber-300">
                  Mission-critical human confirmation gate
                </p>
              </div>
            </div>

            <div className="p-3.5 rounded bg-industrial-950 border border-industrial-800 space-y-2 text-xs">
              <div>
                <span className="text-zinc-400">Experiment:</span>{' '}
                <span className="text-zinc-100 font-semibold">{selectedExperiment.exp.name}</span>
              </div>
              <div>
                <span className="text-zinc-400">Target Service:</span>{' '}
                <span className="text-cyan-300">{selectedExperiment.exp.target}</span>{' '}
                <span className="text-zinc-500">
                  ({selectedExperiment.exp.namespace || 'default'})
                </span>
              </div>
              <div>
                <span className="text-zinc-400">Fault Chain:</span>{' '}
                <span className="text-rose-300">
                  {selectedExperiment.exp.fault_types.join(', ')}
                </span>
              </div>
              <div>
                <span className="text-zinc-400">Pinned Connect:</span>{' '}
                <span className="text-cyan-300">
                  {labelForInfraId(connectedTargets, selectedExperiment.exp.infra_id)}
                </span>
                <div className="text-[10px] text-zinc-500 mt-0.5">
                  {selectedExperiment.exp.infra_id || 'unpinned'}
                </div>
              </div>
              {selectedExperiment.exp.infra_id &&
                activeInfraId &&
                selectedExperiment.exp.infra_id !== activeInfraId && (
                  <div className="text-amber-300 text-[11px]">
                    Saved execution profile is {labelForInfraId(connectedTargets, activeInfraId)} —
                    approve will be blocked (409) until the execution profile matches the pin.
                  </div>
                )}
              {selectedExperiment.exp.hypothesis && (
                <div>
                  <span className="text-zinc-400">Resilience Hypothesis:</span>
                  <p className="text-zinc-300 italic text-[11px] mt-0.5">
                    "{selectedExperiment.exp.hypothesis}"
                  </p>
                </div>
              )}
            </div>

            {/* Arming Checkbox */}
            <label className="flex items-start gap-3 p-3 rounded bg-amber-950/40 border border-amber-900 text-xs text-amber-200 cursor-pointer">
              <input
                type="checkbox"
                checked={armConfirmed}
                onChange={(e) => setArmConfirmed(e.target.checked)}
                className="mt-0.5 rounded border-amber-600 text-amber-500 focus:ring-0 focus:ring-offset-0 bg-industrial-900 w-4 h-4"
              />
              <span>
                I verify the blast radius boundaries, target namespace, and confirm that automated rollback triggers are active.
              </span>
            </label>

            {/* MODIFIED: Stage 4 — 409 conflict honesty surface */}
            {armError && (
              <div
                data-testid="error-banner"
                className="p-2.5 rounded bg-rose-950 border border-rose-800 text-rose-300 text-xs"
              >
                {armError}
              </div>
            )}

            {/* Modal Actions */}
            <div className="flex justify-end items-center gap-3 pt-2">
              <button
                type="button"
                onClick={() => setSelectedExperiment(null)}
                className="px-4 py-2 bg-industrial-800 hover:bg-industrial-700 text-zinc-300 rounded text-xs transition"
              >
                Abort / Cancel
              </button>
              <button
                type="button"
                disabled={!armConfirmed || approveMutation.isPending}
                onClick={() => approveMutation.mutate(selectedExperiment)}
                className="px-5 py-2 bg-rose-600 hover:bg-rose-500 disabled:opacity-40 text-white font-bold rounded text-xs transition flex items-center gap-2 shadow-lg"
              >
                {approveMutation.isPending ? (
                  <RotateCcw className="w-4 h-4 animate-spin" />
                ) : (
                  <Play className="w-4 h-4 fill-current" />
                )}
                <span>CONFIRM & INJECT</span>
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
