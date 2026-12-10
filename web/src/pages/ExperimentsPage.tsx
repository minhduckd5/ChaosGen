import React, { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import {
  FlaskConical,
  Play,
  RotateCcw,
  Clock,
  Terminal,
} from 'lucide-react';
import { api } from '../lib/api';
import { Navigate, useSearchParams } from 'react-router-dom';
import { PendingApprovals } from '../components/PendingApprovals';
import { QueryFeedback } from '../components/QueryFeedback';
import { ExperimentRun } from '../types';
import { hostInfraId, hostRunName, runningHost, useQueueState } from '../lib/queue';
import { countRunOutcomes, countRunUsers, passedButHurt, runOutcome, runUsers } from '../lib/runOutcome';
import { resilienceStatus, runOutcomeStatus } from '../lib/status';
import { StatusIndicator } from '../components/StatusIndicator';
import { ConfirmDialog } from '../components/ConfirmDialog';
import { useInfraContext } from '../context/InfraContext';
import { BatchBuilder } from '../components/BatchBuilder';
import { HaltButton } from '../components/HaltButton';

export const ExperimentsPage: React.FC = () => {
  const queryClient = useQueryClient();
  const [params, setParams] = useSearchParams();
  const tabs = ['queue', 'run', 'history'] as const;
  const tab = tabs.find(value => value === params.get('tab')) || 'queue'; // also old ?tab=approvals links
  const queue = useQueueState();
  const [pendingDirect, setPendingDirect] = useState<{ experiment: Record<string, unknown> } | null>(null);
  const { activeTarget } = useInfraContext();
  const [filterOutcome, setFilterOutcome] = useState<string>('all');
  const [filterUsers, setFilterUsers] = useState<string>('all');
  const [showDirectHatch, setShowDirectHatch] = useState(false);
  const [haltDialogOpen, setHaltDialogOpen] = useState(false);
  const [directHatchJson, setDirectHatchJson] = useState(`{
  "name": "manual-pod-kill",
  "target": {
    "type": "service",
    "name": "frontend",
    "namespace": "default"
  },
  "faults": [
    {
      "fault_type": "process_kill",
      "duration": "10s"
    }
  ],
  "rollback": true
}`);
  const [hatchError, setHatchError] = useState<string | null>(null);
  // Status query for active experiment
  const statusQuery = useQuery({
    queryKey: ['status'],
    queryFn: api.getStatus,
    refetchInterval: 2000,
  });

  const { data: status } = statusQuery;

  // --- START MODIFICATION ---
  // MS-Q2: verbose log for the single active run
  const isActiveRun =
    !!status?.state &&
    status.state !== 'idle' &&
    status.state !== 'pending_approval';
  const activeLogQuery = useQuery({
    queryKey: ['active-run-log', status?.active_run?.run_id, status?.state],
    queryFn: api.getActiveRunLog,
    refetchInterval: isActiveRun ? 2000 : false,
    enabled: true,
  });
  const { data: activeLog } = activeLogQuery;
  // --- END MODIFICATION ---

  // History query
  const historyQuery = useQuery({
    queryKey: ['history'],
    queryFn: api.getHistory,
    refetchInterval: 4000,
  });

  const { data: historyData, isLoading } = historyQuery;
  const runs: ExperimentRun[] = historyData?.runs || [];

  // HALT mutation — Stage 2a: scoped + ConfirmDialog
  const haltMutation = useMutation({
    mutationFn: (targetScope: string) => api.halt(targetScope),
    onSuccess: (res) => {
      setHaltDialogOpen(false);
      alert(
        `HALT triggered. path_used=${res.path_used || 'api_halt'} scope=${res.target_scope || 'global'} state=${res.state || 'idle'}`
      );
      queryClient.invalidateQueries({ queryKey: ['status'] });
      queryClient.invalidateQueries({ queryKey: ['history'] });
      queryClient.invalidateQueries({ queryKey: ['audit'] });
    },
    onError: (err: any) => {
      alert(`HALT failed: ${err.message}`);
    },
  });

  // Direct run mutation
  const directRunMutation = useMutation({
    mutationFn: (experimentObj: unknown) => api.runDirect(experimentObj),
    onSuccess: () => {
      setHatchError(null);
      setPendingDirect(null);
      setShowDirectHatch(false);
      queryClient.invalidateQueries({ queryKey: ['status'] });
      queryClient.invalidateQueries({ queryKey: ['history'] });
      queryClient.invalidateQueries({ queryKey: ['audit'] });
    },
    onError: (err: any) => {
      setHatchError(err.message || 'Direct experiment execution failed');
    },
  });

  const handleDirectRunSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    try {
      const parsed = JSON.parse(directHatchJson);
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error('Experiment JSON must be an object.');
      setPendingDirect({ experiment: parsed });
    } catch (err: any) {
      setHatchError(`Invalid JSON format: ${err.message}`);
    }
  };

  // a batch holds the run between stages, so HALT must stay available in its gaps too
  // EMERGENCY HALT also reaches host faults, which run outside the orchestrator's state machine
  const isActive = !!status?.run_in_progress || (status?.state && status.state !== 'idle' && status.state !== 'pending_approval')
    || queue.counts.running > 0;
  // Active run detail follows the Kubernetes orchestrator; while it is idle, a running Bare Metal run takes its place
  const host = isActiveRun ? undefined : runningHost(queue);
  const hostSteps = host?.steps ?? [];
  const hostTotal = host?.plan.stages?.reduce((n, stage) => n + stage.steps.length, 0) ?? (host ? 1 : 0);

  const counts = countRunOutcomes(runs);
  const userCounts = countRunUsers(runs);
  const filteredRuns = runs.filter(run => (filterOutcome === 'all' || runOutcome(run) === filterOutcome)
    && (filterUsers === 'all' || runUsers(run) === filterUsers));
  const filterTabs = (axis: string, selected: string, choose: (id: string) => void, tabs: { id: string; label: string; count: number }[]) => (
    <div role="group" aria-label={`Filter by ${axis}`} className="flex flex-wrap items-center gap-2">
      <span className="w-14 text-[11px] font-semibold uppercase tracking-wider text-zinc-500">{axis}</span>
      {tabs.map((tab) => (
        <button
          key={tab.id}
          onClick={() => choose(tab.id)}
          aria-pressed={selected === tab.id}
          className={`px-3 py-1.5 rounded transition flex items-center gap-1.5 text-xs font-semibold focus-visible:ring-2 focus-visible:ring-cyan-500 ${
            selected === tab.id
              ? 'bg-industrial-800 text-zinc-100 border border-zinc-700'
              : 'text-zinc-500 hover:text-zinc-300 hover:bg-industrial-900'
          }`}
        >
          <span>{tab.label}</span>
          <span
            className={`text-[10px] px-1.5 py-0.2 rounded-full ${
              selected === tab.id ? 'bg-industrial-950 text-cyan-400' : 'bg-industrial-900 text-zinc-600'
            }`}
          >
            {historyData ? tab.count : '—'}
          </span>
        </button>
      ))}
    </div>
  );

  if (params.get('tab') === 'library') return <Navigate to="/catalog" replace />; // old links and bookmarks

  return (
    <div className="experiments-workspace analyze-workspace">
      {/* Top Banner & Emergency HALT Button */}
      <div
        className={`border rounded-lg p-5 flex flex-col md:flex-row justify-between items-start md:items-center gap-4 transition-colors ${
          isActive
            ? 'bg-rose-950/40 border-rose-600 shadow-lg shadow-rose-950/50'
            : 'bg-industrial-900 border-industrial-800'
        }`}
      >
        <div>
          <div className="flex items-center gap-2">
            <FlaskConical className="w-5 h-5 text-rose-400" />
            <h1 className="text-lg font-bold text-zinc-100 tracking-tight">
              Experiments
            </h1>
          </div>
          <p className="text-xs text-zinc-400 mt-1 max-w-2xl">
            Arm scripts from the pending queue, monitor a run and inspect its outcome.
          </p>
        </div>

        <button className="approval-shortcut" onClick={() => setParams({ tab: 'queue' })}>Pending queue <strong>{queue.loaded ? queue.counts.queued : '—'}</strong></button>
        {/* Emergency HALT & Operator Direct Hatch */}
        <div className="flex items-center gap-3">
          <button
            onClick={() => { setParams({ tab: 'run' }); setShowDirectHatch(!showDirectHatch); }}
            className="flex items-center gap-1.5 px-3 py-2 bg-industrial-950 hover:bg-industrial-850 border border-industrial-700 text-zinc-300 text-xs rounded transition"
          >
            <Terminal className="w-4 h-4 text-cyan-400" />
            <span>Advanced JSON</span>
          </button>

          <HaltButton active={isActive} busy={haltMutation.isPending} onClick={() => setHaltDialogOpen(true)} />
        </div>
      </div>

      <div className="experiment-tabs" role="tablist" aria-label="Experiment workflow">
        {tabs.map(value => <button key={value} role="tab" id={`tab-${value}`} aria-controls={`panel-${value}`}
          aria-selected={tab === value} tabIndex={tab === value ? 0 : -1} onClick={() => setParams({ tab: value })}
          onKeyDown={event => {
            const index = tabs.indexOf(tab);
            const next = event.key === 'ArrowRight' ? tabs[(index + 1) % tabs.length]
              : event.key === 'ArrowLeft' ? tabs[(index + tabs.length - 1) % tabs.length]
              : event.key === 'Home' ? tabs[0] : event.key === 'End' ? tabs[tabs.length - 1] : null;
            if (next) { event.preventDefault(); setParams({ tab: next }); document.getElementById(`tab-${next}`)?.focus(); }
          }}>
          {value === 'queue' ? 'Pending queue' : value[0].toUpperCase() + value.slice(1)}</button>)}
      </div>
      {tab === 'queue' && <section role="tabpanel" id="panel-queue" aria-labelledby="tab-queue"><PendingApprovals stage="queued" /></section>}
      {tab === 'run' && <section role="tabpanel" id="panel-run" aria-labelledby="tab-run" className="experiment-run">
      <QueryFeedback label="Run status" query={statusQuery} />
      <BatchBuilder />

      {/* MODIFIED: MS-Q2 — per-run detail (FSM + verbose); G2=A one run */}
      <div
        className="bg-industrial-900 border border-industrial-800 rounded-lg overflow-hidden"
        data-testid="active-run-detail"
      >
        <div className="p-4 border-b border-industrial-800 bg-industrial-950 flex flex-wrap gap-4 justify-between items-start">
          <div>
            <h2 className="text-sm font-semibold text-zinc-200 uppercase tracking-wider">
              Active run detail
            </h2>
            <p className="text-[11px] text-zinc-500 mt-1">
              FSM step + journal/CTK/audit verbose for the single live run (G2=A). SSE is
              state-only — logs come from /v1/runs/active/log.
            </p>
          </div>
          <div className="text-xs space-y-1 text-right [font-variant-numeric:tabular-nums]">
            <div>
              <span className="text-zinc-500">state </span>
              <span className="text-zinc-200" data-testid="active-run-fsm">
                {host ? 'bare metal running' : status?.state || 'unknown'}
              </span>
            </div>
            <div>
              <span className="text-zinc-500">run_id </span>
              <span className="text-zinc-300">
                {host?.plan.run_id || status?.active_run?.run_id || activeLog?.run_id || '—'}
              </span>
            </div>
            <div>
              <span className="text-zinc-500">infra </span>
              <span className="font-mono text-zinc-300">
                {host ? hostInfraId(host.profile_id) : status?.active_run?.infra_id || activeLog?.infra_id || '—'}
              </span>
            </div>
            <div>
              <span className="text-zinc-500">elapsed </span>
              <span className="text-zinc-300">
                {host?.armed_at != null
                  ? `${Math.max(0, Math.round(Date.now() / 1000 - host.armed_at))}s`
                  : status?.active_run?.elapsed_seconds != null
                  ? `${status.active_run.elapsed_seconds}s`
                  : '—'}
              </span>
            </div>
          </div>
        </div>
        <div className="p-3 border-b border-industrial-800 text-xs text-zinc-400 flex flex-wrap gap-3">
          <span>experiment: {host ? hostRunName(host) : status?.active_run?.name || activeLog?.experiment_name || '—'}</span>
          <span>sources: {host ? 'Bare Metal queue' : (activeLog?.sources || []).join(', ') || '—'}</span>
        </div>
        <pre
          className="p-4 max-h-[32rem] overflow-auto text-[11px] font-mono text-zinc-300 bg-industrial-950/80 whitespace-pre-wrap"
          data-testid="active-run-log"
        >
          {host
            ? [`Bare Metal run in progress, armed by ${host.armed_by || 'unknown'}: ${hostSteps.length} of ${hostTotal} step(s) finished.`,
              ...hostSteps.map(s => `stage ${s.stage} · ${s.fault} on ${s.unit}: ${s.outcome}${s.abort_reason ? ` (${s.abort_reason})` : ''}`),
              'Each step ends on its host\'s own timer; EMERGENCY HALT or the row\'s Halt in Pending queue reverts it now.'].join('\n')
            : activeLog?.lines?.length ? activeLog.lines.join('\n') : !status ? 'Run status unavailable.' : isActiveRun ? 'Waiting for run output.' : 'No active run.'}
        </pre>
      </div>

      <QueryFeedback label="Run output" query={activeLogQuery} />
      {/* Operator Direct Hatch Modal / Drawer */}
      {showDirectHatch && (
        <form
          onSubmit={handleDirectRunSubmit}
          className="p-5 bg-industrial-950 border border-industrial-800 rounded-lg space-y-3"
        >
          <div className="flex justify-between items-center">
            <div className="text-xs font-bold text-cyan-400 uppercase tracking-wider flex items-center gap-2">
              <Terminal className="w-4 h-4" />
              <span>Advanced JSON (no queue, same safety gates)</span>
            </div>
            <button
              type="button"
              onClick={() => setShowDirectHatch(false)}
              className="text-zinc-500 hover:text-zinc-300 text-xs"
            >
              Close
            </button>
          </div>

          <p className="text-[11px] text-zinc-400">
            Executes a validated experiment payload directly. Emits an audit event tagged as{' '}
            <code className="text-amber-400 font-mono">path_used="operator_direct"</code> and applies the approval safety gates and blast radius policy.
          </p>

          <textarea
            rows={8}
            value={directHatchJson}
            onChange={(e) => setDirectHatchJson(e.target.value)}
            placeholder='{"name":"ucal-direct",...}'
            data-testid="direct-hatch-json"
            className="w-full bg-industrial-900 border border-industrial-800 rounded p-3 text-xs text-zinc-200 font-mono focus:outline-none focus:border-cyan-500"
          />

          {/* MODIFIED: Stage 4 — honesty error surfaces (409 FSM / 422 blast) */}
          {hatchError && (
            <div
              data-testid={
                /blast radius/i.test(hatchError) ? 'blast-radius-alert' : 'error-banner'
              }
              className="p-2.5 bg-rose-950 border border-rose-800 text-rose-300 text-xs rounded"
            >
              {hatchError}
            </div>
          )}

          <div className="flex justify-end gap-2">
            <button
              type="submit"
              disabled={directRunMutation.isPending}
              data-testid="direct-hatch-execute"
              className="px-4 py-2 bg-cyan-600 hover:bg-cyan-500 text-white font-bold rounded text-xs transition flex items-center gap-2"
            >
              {directRunMutation.isPending ? (
                <RotateCcw className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Play className="w-3.5 h-3.5 fill-current" />
              )}
              <span>Review direct run</span>
            </button>
          </div>
        </form>
      )}

      </section>}
      {tab === 'history' && <section role="tabpanel" id="panel-history" aria-labelledby="tab-history">
      <QueryFeedback label="Run history" query={historyQuery} />
      {/* Filter Tabs & History Table */}
      <div className="bg-industrial-900 border border-industrial-800 rounded-lg overflow-hidden">
        {/* Counted filter tabs, one row per axis: what users felt, and whether the checks held */}
        <div className="p-3 border-b border-industrial-800 bg-industrial-950/80 flex flex-col gap-2 text-xs">
          {filterTabs('Users', filterUsers, setFilterUsers, [
            { id: 'all', label: 'All', count: userCounts.all },
            { id: 'resilient', label: 'SURVIVED', count: userCounts.resilient },
            { id: 'recovered', label: 'RECOVERED', count: userCounts.recovered },
            { id: 'collapsed', label: 'COLLAPSED', count: userCounts.collapsed },
            { id: 'untested', label: 'UNTESTED', count: userCounts.untested },
            { id: 'not_judged', label: 'PENDING', count: userCounts.not_judged },
            { id: 'not_rated', label: 'NOT RATED', count: userCounts.not_rated },
          ])}
          {filterTabs('Checks', filterOutcome, setFilterOutcome, [
            { id: 'all', label: 'All', count: counts.all },
            { id: 'pass', label: 'PASS', count: counts.pass },
            { id: 'fail', label: 'FAIL', count: counts.fail },
            { id: 'partial', label: 'PARTIAL', count: counts.partial },
            { id: 'inconclusive', label: 'INCONCLUSIVE', count: counts.inconclusive },
            { id: 'aborted', label: 'ABORTED', count: counts.aborted },
            { id: 'unjudged', label: 'NOT JUDGED', count: counts.unjudged },
            { id: 'error', label: 'ERROR', count: counts.error },
            { id: 'running', label: 'RUNNING', count: counts.running },
            { id: 'unknown', label: 'UNKNOWN', count: counts.unknown },
          ])}
        </div>

        {/* Runs Table */}
        {isLoading ? (
          <div className="p-12 text-center text-xs text-zinc-500">
            Loading run history...
          </div>
        ) : !historyData ? null : filteredRuns.length === 0 ? (
          <div className="p-12 text-center text-xs text-zinc-500">
            No experiment runs match these filters.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs border-collapse">
              <thead>
                <tr className="border-b border-industrial-800 bg-industrial-950 text-zinc-400 text-[11px] uppercase tracking-wider">
                  <th className="py-3 px-4 font-medium">Run ID & Name</th>
                  <th className="py-3 px-4 font-medium">Actor & Path</th>
                  <th className="py-3 px-4 font-medium">Timing / Duration</th>
                  <th className="py-3 px-4 font-medium" title="What users felt over the run window: survived, recovered or collapsed">Users</th>
                  <th className="py-3 px-4 font-medium" title="Expectation Verdict: did the steady-state checks hold">Checks</th>
                  <th className="py-3 px-4 font-medium">Notes</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-industrial-800">
                {filteredRuns.map((run) => {
                  return (
                    <tr key={run.run_id} className="hover:bg-industrial-850/50 transition-colors">
                      {/* Run ID & Name */}
                      <td className="py-3 px-4 align-top">
                        <div className="font-semibold text-zinc-100">{run.name}</div>
                        <div className="text-[10px] text-zinc-500 mt-0.5">
                          ID: <span className="text-zinc-400">{run.run_id.substring(0, 8)}...</span>
                          {runOutcome(run) !== 'running' && <a className="ml-2 text-cyan-300 underline" href={`/evaluation?run=${run.run_id}`}>Verdict</a>}
                        </div>
                      </td>

                      {/* Actor & Path */}
                      <td className="py-3 px-4 align-top whitespace-nowrap">
                        <div className="text-zinc-300 font-medium">{run.actor}</div>
                        <div className="text-[10px] text-zinc-500 mt-0.5">
                          path:{' '}
                          <span
                            className={
                              run.path_used === 'operator_direct'
                                ? 'text-amber-400 font-semibold'
                                : run.path_used === 'api_halt'
                                  ? 'text-rose-400 font-semibold'
                                  : 'text-cyan-400'
                            }
                          >
                            {run.path_used}
                          </span>
                        </div>
                      </td>

                      {/* Timing */}
                      <td className="py-3 px-4 align-top text-zinc-400 whitespace-nowrap">
                        <div className="flex items-center gap-1 text-[11px]">
                          <Clock className="w-3 h-3 text-zinc-500" />
                          <span>{new Date(run.started_at).toLocaleTimeString()}</span>
                        </div>
                        {run.duration_seconds !== null && run.duration_seconds !== undefined && (
                          <div className="text-[10px] text-zinc-500 mt-0.5">
                            {run.duration_seconds}s total
                          </div>
                        )}
                      </td>

                      {/* Users: the resilience class, from cached run-window evidence only */}
                      <td className="py-3 px-4 align-top whitespace-nowrap">
                        {runUsers(run) === 'running'
                          ? <span className="text-[11px] text-zinc-500">after the run</span>
                          : <StatusIndicator status={resilienceStatus(run.resilience?.class)} variant="compact" className="text-[11px]"
                              title={run.resilience?.reason ?? 'No verdict to rate users on.'} testId="history-users" />}
                      </td>

                      {/* Checks: the Expectation Verdict, or the run outcome when there was no answer */}
                      <td className="py-3 px-4 align-top whitespace-nowrap">
                        <StatusIndicator status={runOutcomeStatus(runOutcome(run))} variant="compact" className="text-[11px]" testId="history-checks" />
                        {passedButHurt(run) && <div className="mt-0.5 text-[10px] text-recovered">checks passed, users affected</div>}
                      </td>

                      {/* Notes */}
                      <td className="py-3 px-4 align-top text-zinc-400 text-[11px] max-w-xs">
                        {run.notes || <span className="text-zinc-600 italic">None recorded</span>}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
      </section>}
      <ConfirmDialog
        open={haltDialogOpen}
        mode="danger"
        title="Emergency HALT"
        description="Abort the single active injection and trigger rollback. Scope choices are audit intent labels only — FSM is serial (G2=A). path_used=api_halt."
        confirmLabel="EXECUTE HALT"
        cancelLabel="Abort / Cancel"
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
        onCancel={() => setHaltDialogOpen(false)}
        onConfirm={(scope) => haltMutation.mutate(scope || 'global')}
      />

      <ConfirmDialog open={pendingDirect !== null} mode="danger" title="Confirm direct execution" confirmLabel="Confirm & run" requireArm
        armLabel="I reviewed the execution profile, target, blast radius and rollback settings."
        description={hatchError || 'Direct execution skips the approval queue. The server still checks role, readiness, success check and selector. Confirm only after checking this payload and the selected execution profile.'}
        confirmDisabled={directRunMutation.isPending} onCancel={() => setPendingDirect(null)}
        onConfirm={async () => {
          if (!pendingDirect) return;
          try {
            setHatchError(null);
            setPendingDirect(null); // the request lasts the whole run, and an overlay would cover HALT
            directRunMutation.mutate(pendingDirect.experiment);
          }
          catch (error) { setHatchError((error as Error).message); }
        }} />
    </div>
  );
};
