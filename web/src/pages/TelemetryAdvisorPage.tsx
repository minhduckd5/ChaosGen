import React, { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useQuery, useMutation, useQueryClient, useIsMutating } from '@tanstack/react-query';
import { api } from '../lib/api';
import { CaptureAnalyzePanel } from '../components/CaptureAnalyzePanel';
import { EvidenceCapturePanel, EvidenceResults } from '../components/EvidenceCapturePanel';
import { ScenarioGenerator, ScenarioGeneratorUnavailable } from '../components/ScenarioGenerator';
import type { EvidenceResult, LiveWindow } from '../lib/analyzeEvidence';
import { SYNTHETIC_DEMO } from '../demo/syntheticDemo';
import { TelemetryReviewPanel } from '../components/TelemetryReviewPanel';
import { TelemetryOutputLog } from '../components/TelemetryOutputLog';
import { PendingApprovals } from '../components/PendingApprovals';
import { useQueueState } from '../lib/queue';
import { LabMeshPanel } from '../components/LabMeshPanel';
import { ANALYZE_MUTATION_KEY, ANALYZE_UI_IDLE, ANALYZE_UI_KEY, useAnalysisState,
  reviewWithModelDecision, type AnalyzeUiState } from '../lib/analyzeTelemetryJob';
import { ANALYZE_REVIEW_KEY, type AnalyzeReview } from '../lib/analyzeReview';
import { TELEMETRY_OUTPUT_LOG_KEY, appendOutputLine, type OutputLogLine } from '../lib/telemetryOutputLog';

// Guided Discovery (Custom ingest) is commented out below, not deleted: its signal selection was
// never sent to any analysis, and live evidence still uses the fixed lab roster and queries.
// Kept as the seed for auto-mapping per-service golden signals on other architectures.
// import type { DiscoveredSignal, GuidedCatalogResponse } from '../lib/guidedSignals';
// import { GuidedSignalsPanel } from '../components/GuidedSignalsPanel';
import {
  TelemetryAnalysisOptions,
  type AnalysisOptionsState,
} from '../components/TelemetryAnalysisOptions';
import { SystemProfileSummary } from '../components/SystemProfileSummary';
import { envOfDriver, envOfScope } from '../lib/environments';
import { BOUTIQUE_SYSTEM, linkedBoutique, readySystems } from '../lib/systemProfiles';
import { useInfraContext } from '../context/InfraContext';
import { labelForInfraId } from '../lib/connectedEnvironments';
import {
  applyPrimaryConnect,
  listPrimaryConnectOptions,
  resolvePrimaryInfraId,
} from '../lib/primaryConnect';

const utcTime = (epoch: number) => new Date(epoch * 1000).toISOString().slice(0, 16).replace('T', ' ');
const LIVE_SETTLE_SECONDS = 120;            // mirrors the server: the newest two minutes are left out
const LIVE_MAX_AGE_SECONDS = 13 * 86400;    // about the lab telemetry retention
// Hidden, not removed: the saved synthetic capture and the frozen detectors.
// VITE_CHAOSGEN_LEGACY_ANALYZE=1 shows them again; the synthetic demo always does.
const legacyAnalyze = () => SYNTHETIC_DEMO || import.meta.env.VITE_CHAOSGEN_LEGACY_ANALYZE === '1';

function defaultAnalysisOptions(settingsDoc: Record<string, any>): AnalysisOptionsState {
  const anomaly = settingsDoc.anomaly || {};
  const features = settingsDoc.features || {};
  const ranking = settingsDoc.ranking || {};
  const safety = settingsDoc.safety || {};
  return {
    generateScenarios: true,
    skipGatekeeper: false,
    showAdvanced: false,
    clusteringMode: 'fixed',
    nClusters: 2,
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
  const client = useQueryClient();
  const navigate = useNavigate();
  const toRun = () => navigate('/experiments?tab=run');
  const legacy = legacyAnalyze();
  const [source, setSource] = useState<'live' | 'offline'>('live');
  const [lookbackHours, setLookbackHours] = useState(24);
  // Live analysis with the current evidence pipeline (observation window + earlier baseline).
  const [observationMinutes, setObservationMinutes] = useState(15);
  const [liveInspect, setLiveInspect] = useState(false);
  // host systems: generate scenarios into Pending approvals when the analysis finds a real anomaly
  const [autoGenerate, setAutoGenerate] = useState(true);
  // 'lookback' ends now. 'specific' starts at a chosen time in the browser's local zone.
  const [windowKind, setWindowKind] = useState<'lookback' | 'specific'>('lookback');
  const [startLocal, setStartLocal] = useState('');
  // Empty: the baseline is the hours right before the window. Set: a fixed baseline ending at this time.
  const [baselineEndLocal, setBaselineEndLocal] = useState('');
  // Which system to read: the Boutique lab (default, no profile) or a repo-pinned evidence profile.
  const [liveSystem, setLiveSystem] = useState(BOUTIQUE_SYSTEM);
  const systemProfiles = useQuery({ queryKey: ['system-profiles'], queryFn: api.listSystemProfiles, retry: false });
  // A Kubernetes profile on the pinned Boutique source stands in for the built-in lab and runs exactly like it.
  const linkedLab = linkedBoutique(systemProfiles.data);
  const shownSystem = liveSystem === BOUTIQUE_SYSTEM && linkedLab ? linkedLab.id : liveSystem;
  const picked = readySystems(systemProfiles.data).find(system => system.id === shownSystem);
  const selectedProfile = picked?.collector === 'builtin_boutique' ? undefined : picked;
  const env = envOfDriver(selectedProfile?.driver);
  // The generator plans Bare Metal profiles and the Boutique lab (Chaos Mesh batches); other systems not yet.
  const generates = env.kind === 'host' || !selectedProfile;
  const [liveResult, setLiveResult] = useState<(EvidenceResult & { live_window: LiveWindow }) | null>(null);
  const [outputCollapsed, setOutputCollapsed] = useState(false);
  const [reviewApprovalError, setReviewApprovalError] = useState<string | null>(null);
  const { connectedTargets } = useInfraContext();
  const [targetSaving, setTargetSaving] = useState(false);
  // Guided Discovery state (commented out, see the import note).
  // const [ingestMode, setIngestMode] = useState<'default' | 'custom'>('default');
  // const [guidedCatalog, setGuidedCatalog] = useState<GuidedCatalogResponse | null>(null);
  // const [selectedSignalIds, setSelectedSignalIds] = useState<Set<string>>(new Set());
  // const [discoverError, setDiscoverError] = useState<string | null>(null);
  // const [telemetryConnected, setTelemetryConnected] = useState(false);
  // const [checkStatus, setCheckStatus] = useState<string | null>(null);
  const [analysisOpts, setAnalysisOpts] = useState<AnalysisOptionsState>(() =>
    defaultAnalysisOptions({})
  );
  const [analysisOptsSeeded, setAnalysisOptsSeeded] = useState(false);
  const [llmTestMsg, setLlmTestMsg] = useState<string | null>(null);
  const { data: settingsData } = useQuery({
    queryKey: ['settings'],
    queryFn: api.getSettings,
  });
  const settingsDoc = (settingsData?.settings || {}) as Record<string, any>;
  const activeProvider = String(settingsDoc.llm_provider || 'ollama');
  const activeModel =
    settingsDoc.llm_model != null ? String(settingsDoc.llm_model) : '';

  useEffect(() => {
    if (!settingsData?.settings || analysisOptsSeeded) return;
    setAnalysisOpts(previous => ({
      ...defaultAnalysisOptions(settingsData.settings),
      showAdvanced: previous.showAdvanced,
      clusteringMode: previous.clusteringMode,
      nClusters: previous.nClusters,
    }));
    setAnalysisOptsSeeded(true);
  }, [settingsData, analysisOptsSeeded]);

  const primaryOptions = listPrimaryConnectOptions(settingsDoc);
  const primaryInfraId = resolvePrimaryInfraId(settingsDoc);
  const { clusteringMode: clusterMode, nClusters: clusterCount } = analysisOpts;
  const queue = useQueueState();
  const ui = useAnalysisState<AnalyzeUiState>(ANALYZE_UI_KEY, ANALYZE_UI_IDLE);
  const review = useAnalysisState<AnalyzeReview | null>(ANALYZE_REVIEW_KEY, null);
  const liveBusy = useIsMutating({ mutationKey: ANALYZE_MUTATION_KEY, exact: true }) > 0 || ui.phase === 'running';
  const anyAnalysisBusy = useIsMutating({ mutationKey: ANALYZE_MUTATION_KEY }) > 0;
  const validLookback = Number.isFinite(lookbackHours) && lookbackHours >= 1 && lookbackHours <= 24;
  const validObservation = Number.isInteger(observationMinutes) && observationMinutes >= 5 && observationMinutes <= 1440;
  const startEpoch = startLocal ? Math.floor(new Date(startLocal).getTime() / 60000) * 60 : null;
  // the clock moves on while the form is open: a window that ends too recently becomes valid without retyping
  const [nowMs, setNowMs] = useState(() => Date.now());
  useEffect(() => {
    const tick = window.setInterval(() => setNowMs(Date.now()), 15000);
    return () => window.clearInterval(tick);
  }, []);
  const nowEpoch = Math.floor(nowMs / 1000);
  const readyAt = startEpoch !== null && Number.isFinite(startEpoch) ? startEpoch + observationMinutes * 60 + LIVE_SETTLE_SECONDS : null;
  // A profiled system has its own retention, and its baseline must fit inside it too.
  const maxAgeSeconds = selectedProfile
    ? (selectedProfile.retention_seconds || 0) - (selectedProfile.baseline_hours || 0) * 3600
    : LIVE_MAX_AGE_SECONDS;
  const validWindowStart = windowKind === 'lookback' || (startEpoch !== null && Number.isFinite(startEpoch)
    && startEpoch + observationMinutes * 60 <= nowEpoch - LIVE_SETTLE_SECONDS
    && startEpoch >= nowEpoch - maxAgeSeconds);
  const baselineEndEpoch = baselineEndLocal ? Math.floor(new Date(baselineEndLocal).getTime() / 60000) * 60 : null;
  const baselineHours = selectedProfile ? (selectedProfile.baseline_hours || 2) : 2;
  const windowStartEpoch = windowKind === 'specific' ? startEpoch : nowEpoch - LIVE_SETTLE_SECONDS - observationMinutes * 60;
  const validBaselineEnd = baselineEndEpoch === null || (Number.isFinite(baselineEndEpoch)
    && windowStartEpoch !== null && baselineEndEpoch <= windowStartEpoch
    && baselineEndEpoch - baselineHours * 3600 >= nowEpoch - (selectedProfile ? (selectedProfile.retention_seconds || 0) : LIVE_MAX_AGE_SECONDS));
  const validClusters = clusterMode === 'auto' || (Number.isInteger(clusterCount) && clusterCount >= 2 && clusterCount <= 20);
  function log(message: string, level: OutputLogLine['level']) {
    client.setQueryData<OutputLogLine[]>(TELEMETRY_OUTPUT_LOG_KEY, previous => appendOutputLine(previous, message, level));
  }
  const analyze = useMutation({
    mutationKey: ANALYZE_MUTATION_KEY,
    scope: { id: 'analyze-telemetry' },
    retry: false,
    mutationFn: async () => {
      if (!validLookback) throw new Error('Choose a lookback from 1 to 24 hours.');
      if (!validClusters) throw new Error('Choose a whole cluster count from 2 to 20.');
      const end = Math.floor(Date.now() / 60000) * 60 - 60;
      return api.analyzeFrozenWindow(end - Math.round(lookbackHours * 60) * 60, end,
        clusterMode, clusterMode === 'fixed' ? clusterCount : 2);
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
  const liveEvidence = useMutation({
    mutationKey: [...ANALYZE_MUTATION_KEY, 'live-evidence'],
    scope: { id: 'analyze-telemetry' },
    retry: false,
    mutationFn: () => {
      const specific = {
        ...(windowKind === 'specific' && startEpoch !== null ? { observationStart: startEpoch } : {}),
        ...(baselineEndEpoch !== null ? { baselineEnd: baselineEndEpoch } : {}),
      };
      if (!selectedProfile) return api.analyzeLiveEvidence(observationMinutes, liveInspect, { ...specific, autoGenerate });
      // Model review is built for pod captures; a profiled system returns triage only.
      return api.analyzeLiveEvidence(observationMinutes, false,
        { ...specific, system: selectedProfile.id, baselineHours: selectedProfile.baseline_hours, autoGenerate: autoGenerate && generates });
    },
    onMutate: () => {
      setLiveResult(null);
      const where = selectedProfile ? selectedProfile.id : 'the lab';
      log(windowKind === 'specific' && startEpoch !== null
        ? `Collecting ${observationMinutes} min from ${utcTime(startEpoch)} UTC and the preceding baseline from ${where} (read-only).`
        : `Collecting the last ${observationMinutes} min and the preceding baseline from ${where} (read-only).`, 'info');
    },
    onSuccess: result => {
      setLiveResult(result);
      const flagged = result.report.services.filter(service => service.triage && service.triage.verdict !== 'noise').length;
      log(`Live analysis complete: ${result.report.services.length} services, ${flagged} flagged for review. Nothing was staged.`, 'ok');
    },
    onError: (error: Error) => log(error.message, 'error'),
  });
  const llmTestMutation = useMutation({
    mutationFn: () => api.checkAi(),
    onSuccess: (res) => {
      const msg = `${res.ok ? 'ok' : 'fail'} ${res.provider}${res.model ? `/${res.model}` : ''} — ${res.message}`;
      setLlmTestMsg(msg);
      log(`LLM test: ${msg}`, res.ok ? 'ok' : 'error');
    },
    onError: (err: Error) => {
      setLlmTestMsg(err.message);
      log(`LLM test failed: ${err.message}`, 'error');
    },
  });

  /* Guided Discovery mutations (commented out, see the import note).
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
      log(
        `Guided discovery: ${catalog.query_count} candidates, ${catalog.suggested_count} suggested (${catalog.stack_summary || 'live'})`,
        'ok'
      );
    },
    onError: (err: Error) => {
      setGuidedCatalog(null);
      setSelectedSignalIds(new Set());
      setDiscoverError(err.message || 'Guided discovery failed');
      log(err.message || 'Guided discovery failed', 'error');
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
      log(`Check connection: prometheus=${promMsg} | loki=${lokiMsg}`, allOk ? 'ok' : 'warn');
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
      log(err.message || 'Check connection failed', 'error');
    },
  });

  function applySuggestedSignals(queries: DiscoveredSignal[]) {
    setSelectedSignalIds(new Set(queries.filter((q) => q.suggested).map((q) => q.id)));
  }
  */

  async function onPrimaryTargetChange(infraId: string) {
    if (!infraId || infraId === primaryInfraId) return;
    setTargetSaving(true);
    try {
      const next = applyPrimaryConnect(settingsDoc, infraId);
      await api.updateSettings(next);
      await client.invalidateQueries({ queryKey: ['settings'] });
      await client.invalidateQueries({ queryKey: ['pending'] });
    } catch (err: any) {
      client.setQueryData<AnalyzeUiState>(ANALYZE_UI_KEY, {
        phase: 'error',
        error: err.message || 'Failed to update execution profile',
      });
    } finally {
      setTargetSaving(false);
    }
  }

  return (
    <div className="analyze-workspace">
      <header className="analyze-header"><div><h1>Analyze</h1><p>Analyze live lab telemetry, or a dataset you pulled earlier. Both use the same evidence triage and optional model review.</p></div>
        <Link className="approval-shortcut" to="/telemetry#approvals">Pending approvals <strong>{queue.loaded ? queue.counts.approval : '—'}</strong></Link>
      </header>
      {legacy && <CaptureAnalyzePanel />}
      {!SYNTHETIC_DEMO && <fieldset className="flex flex-wrap gap-4 text-sm text-zinc-300" data-testid="analysis-source">
        <legend className="text-zinc-400">Telemetry source</legend>
        <label className="flex items-center gap-2">
          <input type="radio" name="analysis-source" checked={source === 'live'} disabled={anyAnalysisBusy}
            onChange={() => setSource('live')} />
          Live lab
        </label>
        <label className="flex items-center gap-2">
          <input type="radio" name="analysis-source" checked={source === 'offline'} disabled={anyAnalysisBusy}
            onChange={() => setSource('offline')} />
          Offline (pulled dataset)
        </label>
      </fieldset>}
      {source === 'offline' && <EvidenceCapturePanel onDrafted={toRun} />}
      {source === 'live' && <section className="live-analysis-form ui-panel" aria-labelledby="live-analysis-heading">
            <div>
              <h2 id="live-analysis-heading" className="font-semibold">Live analysis</h2>
              <p className="text-sm text-zinc-400">Read the latest lab telemetry, compare it with an earlier baseline, and triage each service. Read-only: nothing is injected or staged.</p>
            </div>
            <label className="block text-sm text-zinc-300">System
              <select data-testid="live-system-select" value={shownSystem} disabled={anyAnalysisBusy}
                onChange={event => { setLiveSystem(event.target.value); setLiveResult(null); }}
                className="mt-1 block rounded border border-industrial-800 bg-industrial-950 px-2 py-1.5 text-zinc-200">
                {!linkedLab && <option value={BOUTIQUE_SYSTEM} title="Built in, read through the approved lab Prometheus that the thesis evidence came from; it knows the 12 Boutique services only. Any other system is analyzed through its Connect profile.">
                  Boutique lab (Kubernetes, pinned thesis source)</option>}
                {readySystems(systemProfiles.data).map(system => (
                  <option key={system.id} value={system.id}>{system.name || system.id} ({system.collector === 'builtin_boutique'
                    ? 'Kubernetes, built-in Boutique collector, pinned thesis source'
                    : String(system.architecture).replace(/_/g, ' ')})</option>
                ))}
              </select>
            </label>
            {picked?.collector === 'builtin_boutique' && <p className="text-[11px] text-zinc-500" data-testid="live-system-linked">
              {picked.name || picked.id} uses the pinned Boutique lab Prometheus, so it is read by the built-in Boutique collector:
              the same queries and services as the thesis evidence. The profile&apos;s own units are not used.</p>}
            {selectedProfile && <div className="rounded border border-industrial-800 p-2" data-testid="live-system-summary">
              <SystemProfileSummary profile={selectedProfile} />
              <p className="mt-1 text-[11px] text-zinc-500">Its Prometheus is read through a local tunnel: the profile&apos;s own SSH tunnel if turned on in Settings, otherwise one you open by hand.</p>
            </div>}
            <fieldset className="flex flex-wrap gap-4 text-sm text-zinc-300">
              <legend className="text-zinc-400">Window</legend>
              <label className="flex items-center gap-2">
                <input type="radio" name="live-window-kind" checked={windowKind === 'lookback'} disabled={anyAnalysisBusy}
                  onChange={() => setWindowKind('lookback')} />
                Last N minutes (ending now)
              </label>
              <label className="flex items-center gap-2">
                <input type="radio" name="live-window-kind" checked={windowKind === 'specific'} disabled={anyAnalysisBusy}
                  onChange={() => setWindowKind('specific')} />
                Specific window
              </label>
            </fieldset>
            <div className="live-analysis-fields">
              {windowKind === 'specific' && <label>Window start (your local time)
                <input type="datetime-local" value={startLocal} disabled={anyAnalysisBusy}
                  onChange={event => setStartLocal(event.target.value)} />
                {startEpoch !== null && Number.isFinite(startEpoch) &&
                  <span className="block text-xs text-zinc-500" data-testid="live-start-utc">
                    {startLocal.replace('T', ' ')} local (24 h) = {utcTime(startEpoch)} UTC</span>}
              </label>}
              <label>{windowKind === 'specific' ? 'Window length (minutes)' : 'Observation window (minutes)'}
                <input type="number" min={5} max={1440} value={observationMinutes}
                  disabled={anyAnalysisBusy} onChange={event => setObservationMinutes(Number(event.target.value))} />
              </label>
              <label>Fixed baseline end (optional, your local time)
                <input type="datetime-local" value={baselineEndLocal} disabled={anyAnalysisBusy} data-testid="live-baseline-end"
                  onChange={event => setBaselineEndLocal(event.target.value)} />
                <span className="block text-xs text-zinc-500">
                  {baselineEndEpoch !== null && Number.isFinite(baselineEndEpoch)
                    ? `Baseline: the ${baselineHours} h ending ${utcTime(baselineEndEpoch)} UTC. Reuse it to judge every step of a ladder against one clean reference.`
                    : `Empty: the ${baselineHours} h right before the window.`}</span>
              </label>
              <button type="button" className="ui-button ui-button-primary" data-testid="analyze-live-evidence-btn"
                onClick={() => liveEvidence.mutate()} disabled={!validObservation || !validWindowStart || !validBaselineEnd || anyAnalysisBusy}>
                {liveEvidence.isPending ? 'Analyzing...' : 'Analyze Telemetry'}
              </button>
            </div>
            <label className="flex items-center gap-2 text-sm text-zinc-300">
              <input type="checkbox" checked={liveInspect && !selectedProfile} disabled={anyAnalysisBusy || !!selectedProfile}
                aria-describedby="live-inspect-note" onChange={event => setLiveInspect(event.target.checked)} />
              Also send flagged services to the configured model for review.
            </label>
            <div className="flex flex-wrap items-center gap-3 text-sm text-zinc-300" data-testid="auto-generate-controls">
              <label className="flex items-center gap-2">
                <input type="checkbox" checked={autoGenerate && generates} disabled={anyAnalysisBusy || !generates}
                  aria-describedby="auto-generate-note" onChange={event => setAutoGenerate(event.target.checked)} />
                Generate chaos scenarios automatically when a real anomaly is found.
              </label>
              <button type="button" className="ui-button" data-testid="test-model-btn" disabled={llmTestMutation.isPending}
                onClick={() => llmTestMutation.mutate()}>{llmTestMutation.isPending ? 'Testing model…' : 'Test model'}</button>
              {llmTestMsg && <span role="status" className="text-xs text-zinc-400" data-testid="test-model-result">{llmTestMsg}</span>}
            </div>
            <p id="auto-generate-note" className="-mt-2 text-[11px] text-zinc-500">
              {generates
                ? `Uses the Settings → AI model (${activeProvider}${activeModel ? ` / ${activeModel}` : ''}) inside the generator's rules, rule draft if it fails. Proposals go to Pending approvals; nothing is queued.`
                : `Not available for ${env.name} yet: the generator plans Bare Metal and Boutique lab faults only.`}</p>
            <p id="live-inspect-note" className="-mt-2 text-[11px] text-zinc-500" data-testid="live-inspect-note">
              {selectedProfile
                ? `Not available for ${selectedProfile.name || selectedProfile.id}: model review reads Kubernetes pod captures only. The scenario generator below uses the Settings → AI model.`
                : 'Uses the inspection model set on the API server (CHAOSGEN_INSPECTION_*), not the Settings → AI model.'}</p>
            {!validObservation && <p role="alert">Choose an observation window from 5 to 1440 minutes.</p>}
            {windowKind === 'specific' && !validWindowStart && <p role="alert" data-testid="live-window-invalid">
              {startLocal
                ? readyAt !== null && readyAt > nowEpoch && startEpoch! >= nowEpoch - maxAgeSeconds
                  ? `The window must end at least two minutes ago: Analyze opens at ${new Date(readyAt * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false })} local.`
                  : `The window must start within the last ${Math.floor(maxAgeSeconds / 86400)} days and end at least two minutes ago.`
                : 'Choose a start time for the window.'}
            </p>}
            {!validBaselineEnd && <p role="alert" data-testid="live-baseline-end-invalid">
              The fixed baseline must end no later than the window start and stay inside the telemetry retention.</p>}
            {liveEvidence.error && <p role="alert" className="text-sm text-collapsed">{liveEvidence.error.message}</p>}
            {liveResult && <p className="text-xs text-zinc-400" data-testid="live-window-note">
              {liveResult.live_window.window_kind === 'specific' ? 'Specific window: ' : 'Latest window: '}
              {utcTime(liveResult.live_window.observation_start)} to {utcTime(liveResult.live_window.observation_end).slice(11)} UTC,{' '}
              {liveResult.live_window.baseline_kind === 'fixed'
                ? `compared with the fixed baseline ${utcTime(liveResult.live_window.baseline_start)} to ${utcTime(liveResult.live_window.baseline_end).slice(11)} UTC.`
                : `compared with the ${Math.round((liveResult.live_window.baseline_end - liveResult.live_window.baseline_start) / 3600)} h before it.`}
            </p>}
            {liveResult && liveResult.live_window.window_kind === 'specific' && (() => {
              const unknown = liveResult.report.services.filter(service => service.triage?.verdict === 'unknown').length;
              return unknown > 0 && <p role="status" className="text-xs text-recovered" data-testid="live-window-no-data">
                {unknown} of {liveResult.report.services.length} services have no usable data in that window. Collection uses the pods
                running now, so a service whose pod was replaced after the window cannot be analyzed.
              </p>;
            })()}
            {liveResult && <EvidenceResults result={liveResult} onDrafted={toRun} />}
            {liveResult && ((selectedProfile && liveResult.report.resource_scope === 'host') || !selectedProfile
              ? <ScenarioGenerator key={`${selectedProfile?.id ?? BOUTIQUE_SYSTEM}-${liveResult.live_window.observation_start}`}
                profileId={selectedProfile?.id ?? BOUTIQUE_SYSTEM}
                window={liveResult.live_window} onLoaded={toRun} auto={liveResult.auto_generate} />
              : <ScenarioGeneratorUnavailable envName={envOfScope(liveResult.report.resource_scope).name} />)}
      </section>}
      <div className="advanced-body" id="live-tools" style={{ padding: 0 }}>
          {legacy && <details className="ui-panel" data-testid="frozen-rollback">
            <summary className="cursor-pointer text-sm text-zinc-300">Rollback: frozen detectors (legacy)</summary>
            {/* Previous live analysis, kept as the rollback path. It scores the trained frozen detectors and
                refuses when pod identity no longer matches the frozen bundle. */}
            <p className="mt-2 text-[11px] text-zinc-500">The options and execution profile below apply only to this frozen path.
              The live analysis above ignores them; the Run builder picks the profile an experiment runs on.</p>
            <div className="live-analysis-fields mt-3">
              <label>Lookback hours
                <input type="number" min={1} max={24} value={lookbackHours}
                  disabled={liveBusy || anyAnalysisBusy} onChange={event => setLookbackHours(Number(event.target.value))} />
              </label>
              <button type="button" className="ui-button" data-testid="analyze-frozen-btn"
                onClick={() => analyze.mutate()} disabled={!validLookback || !validClusters || liveBusy || anyAnalysisBusy}>
                {liveBusy ? 'Analyzing...' : 'Analyze with frozen detectors'}
              </button>
            </div>
            {!validLookback && <p role="alert">Choose a lookback from 1 to 24 hours.</p>}
            {!validClusters && <p role="alert">Choose a whole cluster count from 2 to 20.</p>}
          </details>}
          {/* Guided Discovery panel (commented out, see the import note).
          {source === 'live' && <section className="live-diagnostics">
            <p className="text-sm text-zinc-400">Discovery only: does not change the frozen analysis</p>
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
          </section>}
          */}

          {legacy && <>
          <TelemetryAnalysisOptions
            frozen
            clusteringBusy={liveBusy || anyAnalysisBusy}
            value={analysisOpts}
            onChange={setAnalysisOpts}
            llmProvider={activeProvider}
            llmModel={activeModel}
            onTestLlm={() => llmTestMutation.mutate()}
            testingLlm={llmTestMutation.isPending}
            llmTestMsg={llmTestMsg}
          />

          <div
            className="ui-panel space-y-2 text-sm"
            data-testid="advisor-target-banner"
          >
            <div className="font-semibold uppercase tracking-wider text-cyan-300">
              Execution profile
            </div>
            <p className="text-zinc-500 text-[11px]">
              This saved profile is used for experiment execution. Frozen analysis uses its pinned source.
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
          </>}

          <section className="ui-panel space-y-2 text-sm" data-testid="environment-preparation" aria-labelledby="env-prep-title">
            <h2 id="env-prep-title" className="flex items-center gap-2 font-semibold">Environment preparation
              <span className="rounded border border-industrial-700 px-1.5 text-[10px] uppercase tracking-wider text-zinc-300"
                data-testid="environment-badge">{env.name}</span></h2>
            {selectedProfile
              ? <p className="text-zinc-400" data-testid="environment-preparation-note">{env.kind === 'host'
                ? `Nothing to prepare for ${selectedProfile.name || selectedProfile.id}: ${env.name} faults run through the aio-fault script installed on each host.`
                : `Not available for ${selectedProfile.name || selectedProfile.id} yet: Lab Mesh prepares the Boutique lab only.`}</p>
              : <LabMeshPanel />}
          </section>
          {ui.phase === 'error' && <div role="alert" data-testid="advisor-analysis-error" className="rounded border border-collapsed-border bg-collapsed-muted p-3 text-collapsed">{ui.error}</div>}
          {ui.phase === 'success' && <div data-testid="advisor-analysis-outcome" className="review-outcome">{ui.outcome}</div>}
          {reviewApprovalError && <p role="alert">{reviewApprovalError}</p>}
          {review && <TelemetryReviewPanel key={review.review_id} review={review} onApproveScenario={scenario => {
            if (!scenario.scenario_id) { setReviewApprovalError('This saved review has no scenario identity. Review Pending approvals before approving.'); return; }
            navigate('/telemetry?scenario=' + encodeURIComponent(scenario.scenario_id) + '#approvals');
          }} />}
      </div>
      <PendingApprovals stage="approval" />
      <div className="analysis-output"><TelemetryOutputLog collapsed={outputCollapsed} onToggle={() => setOutputCollapsed(value => !value)} /></div>
    </div>
  );
};
