import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  LayoutDashboard,
  OctagonAlert,
  ShieldAlert,
  Activity,
  FlaskConical,
  Radio,
  Waypoints,
  ExternalLink,
} from 'lucide-react';
import { api } from '../lib/api';
import { EvaluationPage } from './EvaluationPage';
import { countRunOutcomes, runOutcome, outcomeLabel, type RunOutcome } from '../lib/runOutcome';
import { QueryFeedback } from '../components/QueryFeedback';
import { ConfirmDialog } from '../components/ConfirmDialog';
import { useInfraContext } from '../context/InfraContext';
import { matchesInfraFilter } from '../lib/connectedEnvironments';
import { useQueueState } from '../lib/queue';
import { ExperimentRun, FsmState } from '../types';

const ACTIVE_DETAIL_STATES: FsmState[] = [
  'injecting',
  'verifying',
  'rollback',
  'steady_state_check',
];

type SettingsDoc = {
  hints?: {
    observability?: Array<{ tool?: string; url?: string }>;
  };
};

function formatElapsed(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return '—';
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return m > 0 ? `${m}m ${s}s` : `${s}s`;
}

function obsUrl(settings: SettingsDoc | undefined, tool: string): string {
  const obs = settings?.hints?.observability;
  if (!Array.isArray(obs)) return '';
  const hit = obs.find((h) => String(h?.tool || '').toLowerCase() === tool);
  return hit?.url ? String(hit.url) : '';
}

/** MS-D2/D3a: display filter only — does not reopen G2 (serial FSM). */
/** One color per run outcome, so halted, error and not-judged runs never share a bar color. */
const OUTCOME_TONES: { outcome: RunOutcome; label: string; tone: string }[] = [
  { outcome: 'pass', label: 'pass', tone: 'bg-emerald-500' },
  { outcome: 'fail', label: 'fail', tone: 'bg-rose-500' },
  { outcome: 'error', label: 'error', tone: 'bg-purple-600' },
  { outcome: 'partial', label: 'partial', tone: 'bg-yellow-400' },
  { outcome: 'inconclusive', label: 'inconclusive', tone: 'bg-indigo-400' },
  { outcome: 'halted', label: 'halted', tone: 'bg-orange-500' },
  { outcome: 'running', label: 'running', tone: 'bg-sky-500' },
  { outcome: 'unjudged', label: 'not judged', tone: 'bg-zinc-400' },
  { outcome: 'unknown', label: 'unknown', tone: 'bg-zinc-600' },
];

function outcomeTone(outcome: RunOutcome): string {
  return OUTCOME_TONES.find((t) => t.outcome === outcome)?.tone ?? 'bg-zinc-600';
}

export const DashboardPage: React.FC = () => {
  const queryClient = useQueryClient();
  const { activeTarget, setActiveTarget, connectedTargets, settingsLoading } = useInfraContext();
  const [haltOpen, setHaltOpen] = useState(false);

  const statusQuery = useQuery({
    queryKey: ['status'],
    queryFn: api.getStatus,
    refetchInterval: 2000,
  });
  const { data: status } = statusQuery;

  const healthQuery = useQuery({
    queryKey: ['health'],
    queryFn: api.getHealth,
    refetchInterval: 10000,
  });
  const { data: health } = healthQuery;

  const telemetryReadyQuery = useQuery({
    queryKey: ['telemetry-ready'],
    queryFn: api.getTelemetryReady,
    refetchInterval: 15000,
  });
  const { data: telemetryReady } = telemetryReadyQuery;

  const pendingQuery = useQuery({
    queryKey: ['pending'],
    queryFn: api.getPending,
    refetchInterval: 3000,
  });
  const { data: pendingData } = pendingQuery;
  const queue = useQueueState(activeTarget);

  const historyQuery = useQuery({
    queryKey: ['history'],
    queryFn: api.getHistory,
    refetchInterval: 5000,
  });
  const { data: historyData } = historyQuery;

  // --- START MODIFICATION ---
  // MS-D2: Evaluation one-liner + outbound Prom/Loki URLs from settings

  const settingsQuery = useQuery({
    queryKey: ['settings'],
    queryFn: api.getSettings,
    refetchInterval: 30000,
  });
  const { data: settingsWrap } = settingsQuery;
  // --- END MODIFICATION ---

  const haltMutation = useMutation({
    mutationFn: (targetScope: string) => api.halt(targetScope),
    onSuccess: (res) => {
      setHaltOpen(false);
      alert(
        `HALT path_used=${res.path_used || 'api_halt'} scope=${res.target_scope || 'global'} (audit intent; FSM aborts the single active run)`
      );
      queryClient.invalidateQueries({ queryKey: ['status'] });
      queryClient.invalidateQueries({ queryKey: ['history'] });
      queryClient.invalidateQueries({ queryKey: ['audit'] });
    },
    onError: (err: Error) => alert(`HALT failed: ${err.message}`),
  });

  const state: FsmState = status?.state || 'unknown';
  const showActive = ACTIVE_DETAIL_STATES.includes(state);
  const active = status?.active_run;
  const filterId = activeTarget.id;
  const settingsDoc = (settingsWrap?.settings || {}) as SettingsDoc;
  const promExternal = obsUrl(settingsDoc, 'prometheus');
  const lokiExternal = obsUrl(settingsDoc, 'loki');

  // --- START MODIFICATION ---
  // MS-D2/D3a: filter by infra_id + legacy bare alias (G2=A unchanged)
  const allRuns: ExperimentRun[] = historyData?.runs || [];
  const filteredRuns = allRuns.filter((r) => matchesInfraFilter(r.infra_id, activeTarget));
  const recent = filteredRuns.slice(0, 8);

  const pendingCount = queue.counts.waiting;
  const waitingNames = [...queue.pending.map(p => p.name), ...queue.host.filter(r => r.state === 'queued').map(r =>
    r.kind === 'scenario' ? r.plan.name! : `${r.plan.fault} on ${r.plan.unit}`), ...queue.proposals.map(p => p.scenario.name)];

  const outcomeCounts = countRunOutcomes(filteredRuns);
  const { pass: passCount, fail: failCount, halted: haltCount, error: errorCount, partial: partialCount,
    inconclusive: inconclusiveCount } = outcomeCounts;
  const sparkSource = filteredRuns.slice(0, 12).reverse();
  const aliasedBareCount =
    activeTarget.isLegacySingleton && activeTarget.bareInfraId
      ? filteredRuns.filter((r) => (r.infra_id || '') === activeTarget.bareInfraId).length
      : 0;

  const activeMatches =
    !active || filterId === 'all' || matchesInfraFilter(active.infra_id, activeTarget);
  const showActiveDetail = showActive && activeMatches;

  // a batch is still running between its stages, when the state alone reads pending_approval
  const isActiveNonIdle = !!status?.run_in_progress || (state !== 'unknown' && state !== 'idle' && state !== 'pending_approval');
  const configuredOnly = connectedTargets.filter((t) => t.id !== 'all');
  const scopeLabel = filterId === 'all' ? 'all connected' : activeTarget.label;

  return (
    <div className="overview-workspace analyze-workspace">
      <div
        className={`flex flex-col gap-4 rounded-lg border p-5 md:flex-row md:items-center md:justify-between ${
          isActiveNonIdle
            ? 'border-rose-600 bg-rose-950/30 shadow-lg shadow-rose-950/40'
            : 'border-industrial-800 bg-industrial-900'
        }`}
      >
        <div>
          <div className="flex items-center gap-2">
            <LayoutDashboard className="h-5 w-5 text-cyan-400" />
            <h1 className="text-lg font-bold tracking-tight text-zinc-100">
              Overview
            </h1>
          </div>
          <p className="mt-1 max-w-2xl text-zinc-400">
            Review operational health, recent outcomes and the latest verdict.
          </p>
        </div>
        <button
          type="button"
          onClick={() => setHaltOpen(true)}
          disabled={haltMutation.isPending || !isActiveNonIdle}
          className="flex items-center gap-2 rounded bg-rose-600 px-5 py-2 text-xs font-bold text-white shadow-lg shadow-rose-900/40 transition hover:bg-rose-500 active:scale-95 disabled:opacity-40"
        >
          <OctagonAlert className="h-4 w-4" />
          EMERGENCY HALT
        </button>
      </div>

      <div className="space-y-2" aria-label="Data availability">
        <QueryFeedback label="FSM status" query={statusQuery} />
        <QueryFeedback label="API health" query={healthQuery} />
        <QueryFeedback label="Telemetry configuration" query={telemetryReadyQuery} />
        <QueryFeedback label="Approval queue" query={pendingQuery} />
        <QueryFeedback label="Run history" query={historyQuery} />
        <QueryFeedback label="Connection profiles" query={settingsQuery} />
      </div>

      {/* MS-D1: Connected environments on Dashboard (honesty) */}
      <section
        data-testid="connected-environments"
        className="rounded-lg border border-industrial-800 bg-industrial-900 p-4 space-y-3"
      >
        <div className="flex items-center gap-2 text-[10px] uppercase tracking-wider text-zinc-500">
          <Waypoints className="h-3.5 w-3.5 text-cyan-400" />
          Connected environments
        </div>
        <p className="text-[11px] text-zinc-500">
          View filter scopes Overview counts, recent runs and waiting scripts (infra_id filter, including
          pre-D3a bare tags aliased to the legacy profile). It does not switch kubeconfig for
          inject unless that profile is also set as the execution profile in Settings → Connect. Selection does
          not prove live connectivity or enable multi-run — G2=A serial FSM unchanged.
        </p>
        {aliasedBareCount > 0 && activeTarget.bareInfraId ? (
          <p className="text-[11px] text-amber-200/90" data-testid="legacy-infra-alias-note">
            Includes pre-D3a runs tagged `{activeTarget.bareInfraId}` ({aliasedBareCount} in
            scope).
          </p>
        ) : null}
        <label className="block text-zinc-400">
          View filter
          <select
            data-testid="connected-env-select"
            value={activeTarget.id}
            disabled={settingsLoading}
            onChange={(e) => {
              const next = connectedTargets.find((t) => t.id === e.target.value);
              if (next) setActiveTarget(next);
            }}
            className="mt-1 w-full max-w-md rounded border border-industrial-700 bg-industrial-950 px-2 py-1.5 text-zinc-200"
          >
            {connectedTargets.map((t) => (
              <option key={t.id} value={t.id}>
                {t.label}
                {t.id !== 'all' && t.configured ? ' (saved config)' : ''}
              </option>
            ))}
          </select>
        </label>
        {!settingsWrap ? <p className="text-zinc-500">Connection profiles unavailable.</p> : configuredOnly.length === 0 ? (
          <div className="text-[11px] text-amber-300/90">
            No Connect drivers have saved fields yet.{' '}
            <Link to="/settings" className="text-cyan-400 hover:text-cyan-300">
              Open Settings → Connect
            </Link>
          </div>
        ) : (
          <ul className="flex flex-wrap gap-2 text-[10px]">
            {configuredOnly.map((t) => (
              <li
                key={t.id}
                className={`rounded border px-2 py-1 ${
                  t.id === activeTarget.id
                    ? 'border-cyan-600 bg-cyan-950/40 text-cyan-200'
                    : 'border-industrial-700 text-zinc-400'
                }`}
              >
                {t.type}: configured
              </li>
            ))}
          </ul>
        )}
      </section>

      {/* --- START MODIFICATION --- MS-D2 ops KPIs (Option C; no idle KPI) */}
      <section
        data-testid="ops-kpis"
        className="rounded-lg border border-industrial-800 bg-industrial-900 p-4 space-y-3"
      >
        <div className="text-[10px] uppercase tracking-wider text-zinc-500">
          Run outcomes · scope: {scopeLabel}
        </div>
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4 lg:grid-cols-7">
          <div>
            <div className="text-[10px] text-zinc-500">PASS</div>
            <div className="text-xl font-bold text-emerald-400" data-testid="kpi-pass">
              {historyData ? passCount : '—'}
            </div>
          </div>
          <div>
            <div className="text-[10px] text-zinc-500">FAIL</div>
            <div className="text-xl font-bold text-rose-400" data-testid="kpi-fail">
              {historyData ? failCount : '—'}
            </div>
          </div>
          <div>
            <div className="text-[10px] text-zinc-500">ERROR</div>
            <div className="text-xl font-bold text-purple-500" data-testid="kpi-error">
              {historyData ? errorCount : '—'}
            </div>
          </div>
          <div>
            <div className="text-[10px] text-zinc-500">PARTIAL</div>
            <div className="text-xl font-bold text-yellow-500" data-testid="kpi-partial">
              {historyData ? partialCount : '—'}
            </div>
          </div>
          <div>
            <div className="text-[10px] text-zinc-500">INCONCLUSIVE</div>
            <div className="text-xl font-bold text-indigo-400" data-testid="kpi-inconclusive">
              {historyData ? inconclusiveCount : '—'}
            </div>
          </div>
          <div>
            <div className="text-[10px] text-zinc-500">Halted</div>
            <div className="text-xl font-bold text-orange-500" data-testid="kpi-halt">
              {historyData ? haltCount : '—'}
            </div>
          </div>
          <div>
            <div className="text-[10px] text-zinc-500">Approvals + queue</div>
            <div className="text-xl font-bold text-amber-300" data-testid="kpi-pending">
              {pendingData ? pendingCount : '—'}
            </div>
          </div>
        </div>
        <div data-testid="ops-sparkline">
          {!historyData ? <p className="text-zinc-500">Run history unavailable.</p> : sparkSource.length === 0 ? (
            <div className="text-[11px] italic text-zinc-600">
              No run history in this scope — sparkline omitted (honest empty).
            </div>
          ) : (
            <div className="flex h-8 items-end gap-0.5" title="Last outcomes in scope (oldest→newest)">
              {sparkSource.map((r) => (
                <div
                  key={r.run_id}
                  className={`w-2 min-h-[4px] flex-1 rounded-sm ${outcomeTone(runOutcome(r))}`}
                  style={{ height: '100%' }}
                  title={`${r.name}: ${outcomeLabel(runOutcome(r))}`}
                />
              ))}
            </div>
          )}
          {historyData && sparkSource.length > 0 && (
            <ul className="mt-2 flex flex-wrap gap-3 text-[10px] text-zinc-500" data-testid="ops-sparkline-legend">
              {OUTCOME_TONES.filter((t) => sparkSource.some((r) => runOutcome(r) === t.outcome)).map((t) => (
                <li key={t.outcome} className="flex items-center gap-1">
                  <span className={`inline-block h-2 w-2 rounded-sm ${t.tone}`} />
                  {t.label} ({sparkSource.filter((r) => runOutcome(r) === t.outcome).length})
                </li>
              ))}
            </ul>
          )}
        </div>
      </section>
      {/* --- END MODIFICATION --- */}

      {/* FSM & health strip */}
      <section className="grid gap-3 md:grid-cols-3">
        <div className="rounded-lg border border-industrial-800 bg-industrial-900 p-4 space-y-2">
          <div className="flex items-center gap-2 text-[10px] uppercase tracking-wider text-zinc-500">
            <Activity className="h-3.5 w-3.5 text-cyan-400" />
            FSM state
          </div>
          <div className="text-base font-bold uppercase text-zinc-100">
            {statusQuery.isPending ? 'Loading…' : state.replace(/_/g, ' ')}
          </div>
          {showActiveDetail && (
            <div className="mt-2 space-y-1 rounded border border-rose-900/60 bg-rose-950/40 p-2.5 text-[11px] text-rose-100">
              <div className="font-semibold text-rose-300">Active run (HALT context)</div>
              <div>
                <span className="text-zinc-500">Name:</span> {active?.name || '—'}
              </div>
              <div>
                <span className="text-zinc-500">Target:</span>{' '}
                <span className="text-cyan-300">{active?.target || '—'}</span>
                {active?.namespace ? (
                  <span className="text-zinc-500"> ns/{active.namespace}</span>
                ) : null}
              </div>
              <div>
                <span className="text-zinc-500">Faults:</span>{' '}
                <span className="text-amber-300">
                  {(active?.fault_types || []).join(', ') || '—'}
                </span>
              </div>
              <div>
                <span className="text-zinc-500">Elapsed:</span>{' '}
                {formatElapsed(active?.elapsed_seconds)}
              </div>
              {active?.infra_id && (
                <div className="text-[10px] text-zinc-500">infra_id: {active.infra_id}</div>
              )}
              {active?.run_id && (
                <div className="truncate text-[10px] text-zinc-500">
                  run_id: {active.run_id}
                </div>
              )}
            </div>
          )}
          {showActive && !activeMatches && (
            <div className="mt-2 rounded border border-amber-900/50 bg-amber-950/30 p-2 text-[11px] text-amber-200/90">
              Active run tagged {active?.infra_id || 'untagged'} — outside the current view filter.
              HALT still aborts the single FSM run (G2=A).
            </div>
          )}
        </div>

        <div className="rounded-lg border border-industrial-800 bg-industrial-900 p-4 space-y-2">
          <div className="flex items-center gap-2 text-[10px] uppercase tracking-wider text-zinc-500">
            <Radio className="h-3.5 w-3.5 text-emerald-400" />
            API sidecar & telemetry cfg
          </div>
          <div>
            API sidecar:{' '}
            <span
              className={
                health?.status === 'ok' ? 'font-semibold text-emerald-400' : 'text-rose-400'
              }
            >
              {health?.status || '…'}
            </span>
            <span className="ml-1 text-[10px] text-zinc-600">(process liveness, not infra)</span>
          </div>
          <div className="flex gap-3">
            <span>
              PROM{' '}
              <span
                className={
                  telemetryReady?.prometheus_configured ? 'text-emerald-400' : 'text-zinc-500'
                }
              >
                {!telemetryReady ? 'unknown' : telemetryReady.prometheus_configured ? 'cfg' : 'off'}
              </span>
            </span>
            <span>
              LOKI{' '}
              <span
                className={telemetryReady?.loki_configured ? 'text-emerald-400' : 'text-zinc-500'}
              >
                {!telemetryReady ? 'unknown' : telemetryReady.loki_configured ? 'cfg' : 'off'}
              </span>
            </span>
          </div>
          <div className="text-[10px] text-zinc-600">
            View filter context for Copilot/HALT labels: {activeTarget.label}
          </div>
          {/* --- START MODIFICATION --- MS-D2 outbound links (Option C; no embed) */}
          <div className="flex flex-wrap gap-x-3 gap-y-1 pt-1" data-testid="outbound-obs-links">
            <Link to="/telemetry" className="text-[11px] text-cyan-400 hover:text-cyan-300">
              Analyze →
            </Link>
            {promExternal ? (
              <a
                href={promExternal}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-0.5 text-[11px] text-cyan-400 hover:text-cyan-300"
              >
                Prom <ExternalLink className="h-3 w-3" />
              </a>
            ) : (
              <span className="text-[11px] text-zinc-600">Prom URL unset</span>
            )}
            {lokiExternal ? (
              <a
                href={lokiExternal}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-0.5 text-[11px] text-cyan-400 hover:text-cyan-300"
              >
                Loki <ExternalLink className="h-3 w-3" />
              </a>
            ) : (
              <span className="text-[11px] text-zinc-600">Loki URL unset</span>
            )}
          </div>
          {/* --- END MODIFICATION --- */}
        </div>

        <div className="rounded-lg border border-industrial-800 bg-industrial-900 p-4 space-y-2">
          <div className="flex items-center gap-2 text-[10px] uppercase tracking-wider text-zinc-500">
            <ShieldAlert className="h-3.5 w-3.5 text-amber-400" />
            Waiting on you
          </div>
          <div className="text-2xl font-bold text-amber-300">{pendingData ? pendingCount : '—'}</div>
          <ul className="space-y-1 text-[11px] text-zinc-400">
            {waitingNames.slice(0, 3).map((name, i) => (
              <li key={`${name}-${i}`} className="truncate">
                {name}
              </li>
            ))}
            {pendingData && pendingCount === 0 && (
              <li className="italic text-zinc-600">Queue empty in this scope</li>
            )}
          </ul>
          <Link to="/telemetry#approvals" className="block text-[11px] text-cyan-400 hover:text-cyan-300">
            Pending approvals ({pendingData ? queue.counts.approval : '—'}) →
          </Link>
          <Link to="/experiments?tab=queue" className="block text-[11px] text-cyan-400 hover:text-cyan-300">
            Pending queue ({pendingData ? queue.counts.queued : '—'}) →
          </Link>
        </div>
      </section>

      <EvaluationPage />

      {/* Recent runs */}
      <section className="overflow-hidden rounded-lg border border-industrial-800 bg-industrial-900">
        <div className="flex items-center justify-between border-b border-industrial-800 bg-industrial-950/80 px-4 py-3">
          <div className="flex items-center gap-2 text-[10px] font-semibold uppercase tracking-wider text-zinc-400">
            <FlaskConical className="h-3.5 w-3.5 text-rose-400" />
            Recent runs
            <span className="font-normal normal-case text-zinc-600">
              (filtered by {scopeLabel})
            </span>
          </div>
          <Link to="/experiments" className="text-[11px] text-cyan-400 hover:text-cyan-300">
            Experiments console →
          </Link>
        </div>
        {!historyData ? <p className="p-4 text-zinc-500">Run history unavailable.</p> : recent.length === 0 ? (
          <div className="p-8 text-center text-zinc-600">
            No runs recorded in this scope yet.
          </div>
        ) : (
          <div className="overflow-x-auto"><table className="w-full text-left text-[11px]">
            <thead className="border-b border-industrial-800 text-zinc-500">
              <tr>
                <th className="px-4 py-2 font-medium">Name</th>
                <th className="px-4 py-2 font-medium">Outcome</th>
                <th className="px-4 py-2 font-medium">Actor / path</th>
                <th className="px-4 py-2 font-medium">Started</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-industrial-800">
              {recent.map((r) => (
                <tr key={r.run_id} className="hover:bg-industrial-850/40">
                  <td className="px-4 py-2 text-zinc-200">{r.name}</td>
                  <td className="px-4 py-2 text-zinc-300">{outcomeLabel(runOutcome(r)).toUpperCase()}</td>
                  <td className="px-4 py-2 text-zinc-400">
                    {r.actor}{' '}
                    <span className="text-cyan-500">{r.path_used}</span>
                  </td>
                  <td className="px-4 py-2 text-zinc-500">
                    {r.started_at ? new Date(r.started_at).toLocaleString() : '—'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table></div>
        )}
      </section>

      <ConfirmDialog
        open={haltOpen}
        mode="danger"
        title="Emergency HALT"
        description={
          (showActive && active?.target
            ? `Abort the single active run against ${active.target} (${(active.fault_types || []).join(', ') || 'fault'}). `
            : 'Abort the single active injection and trigger rollback. ') +
          'Scope choices below are audit intent labels only — FSM is serial (G2=A); one active run is halted regardless of view filter. path_used=api_halt.'
        }
        confirmLabel="EXECUTE HALT"
        requireArm
        armLabel="I understand this aborts the active chaos run and triggers rollback immediately."
        scopeOptions={[
          {
            value: 'global',
            label: 'All connected (audit label — still one FSM halt)',
          },
          {
            value: activeTarget.id === 'all' ? 'global' : activeTarget.id,
            label: `View filter label: ${activeTarget.label} (audit intent)`,
          },
        ]}
        defaultScope="global"
        confirmDisabled={haltMutation.isPending}
        onCancel={() => setHaltOpen(false)}
        onConfirm={(scope) => haltMutation.mutate(scope || 'global')}
      />
    </div>
  );
};
