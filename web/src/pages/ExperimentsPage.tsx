import React, { useMemo, useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import {
  FlaskConical,
  OctagonAlert,
  Play,
  RotateCcw,
  CheckCircle2,
  XCircle,
  AlertTriangle,
  Clock,
  Terminal,
} from 'lucide-react';
import { api } from '../lib/api';
import { useSearchParams } from 'react-router-dom';
import { CatalogPage } from './CatalogPage';
import { PendingApprovals } from '../components/PendingApprovals';
import { QueryFeedback } from '../components/QueryFeedback';
import { ExperimentRun } from '../types';
import { ConfirmDialog } from '../components/ConfirmDialog';
import { useInfraContext } from '../context/InfraContext';
import {
  applyPrimaryConnect,
  listPrimaryConnectOptions,
  resolvePrimaryInfraId,
} from '../lib/primaryConnect';

export const ExperimentsPage: React.FC = () => {
  const queryClient = useQueryClient();
  const [params, setParams] = useSearchParams();
  const tabs = ['library', 'approvals', 'run', 'history'] as const;
  const tab = tabs.find(value => value === params.get('tab')) || 'library';
  const pendingQuery = useQuery({ queryKey: ['pending'], queryFn: api.getPending, refetchInterval: 3000 });
  const [pendingDirect, setPendingDirect] = useState<{ experiment: Record<string, unknown>; pinProfile: boolean } | null>(null);
  const { activeTarget } = useInfraContext();
  const [filterOutcome, setFilterOutcome] = useState<string>('all');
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
  const [formName, setFormName] = useState('manual-probe');
  const [formTarget, setFormTarget] = useState('frontend');
  const [formNamespace, setFormNamespace] = useState('default');
  const [formFault, setFormFault] = useState('network_latency');
  const [formDuration, setFormDuration] = useState('30s');
  const [formProfile, setFormProfile] = useState('');

  const { data: settingsData } = useQuery({
    queryKey: ['settings'],
    queryFn: api.getSettings,
  });
  const settingsDoc = (settingsData?.settings || {}) as Record<string, any>;
  const profileOptions = useMemo(
    () => listPrimaryConnectOptions(settingsDoc),
    [settingsData]
  );
  const activeProfile = resolvePrimaryInfraId(settingsDoc);
  const selectedProfile = formProfile || activeProfile || '';

  function buildFormExperiment() {
    const fault: Record<string, unknown> = {
      fault_type: formFault,
      duration: formDuration,
    };
    if (formFault === 'network_latency') fault.latency = '200ms';
    if (formFault === 'packet_loss') fault.loss_percentage = 10;
    if (formFault === 'resource_exhaustion') fault.cpu_percent = 50;
    return {
      name: formName.trim() || 'manual-probe',
      description: `Authored on Experiments against ${selectedProfile || 'execution profile'}`,
      target: {
        type: 'service',
        name: formTarget.trim() || 'frontend',
        namespace: formNamespace.trim() || 'default',
      },
      faults: [fault],
      rollback: true,
      pinned_infra_id: selectedProfile || undefined,
    };
  }

  async function pinProfileIfNeeded() {
    if (!selectedProfile || selectedProfile === activeProfile) return;
    await api.updateSettings(applyPrimaryConnect(settingsDoc, selectedProfile));
    await queryClient.invalidateQueries({ queryKey: ['settings'] });
  }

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
      setPendingDirect({ experiment: parsed, pinProfile: false });
    } catch (err: any) {
      setHatchError(`Invalid JSON format: ${err.message}`);
    }
  };

  const isActive = status?.state && status.state !== 'idle' && status.state !== 'pending_approval';

  // Counted filter tabs calculation
  const counts = {
    all: runs.length,
    pass: runs.filter((r) => (r.outcome || '').toUpperCase() === 'PASS').length,
    fail: runs.filter((r) => (r.outcome || '').toUpperCase() === 'FAIL').length,
    partial: runs.filter((r) => (r.outcome || '').toUpperCase() === 'PARTIAL').length,
    halted: runs.filter((r) => r.status === 'HALTED' || (r.outcome || '').toUpperCase() === 'ABORTED').length,
    running: runs.filter((r) => r.status === 'RUNNING').length,
  };

  const filteredRuns = runs.filter((r) => {
    if (filterOutcome === 'all') return true;
    if (filterOutcome === 'pass') return (r.outcome || '').toUpperCase() === 'PASS';
    if (filterOutcome === 'fail') return (r.outcome || '').toUpperCase() === 'FAIL';
    if (filterOutcome === 'partial') return (r.outcome || '').toUpperCase() === 'PARTIAL';
    if (filterOutcome === 'halted') return r.status === 'HALTED' || (r.outcome || '').toUpperCase() === 'ABORTED';
    if (filterOutcome === 'running') return r.status === 'RUNNING';
    return true;
  });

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
            Choose a scenario, review its approval, monitor a run and inspect its outcome. Web approval and HALT are not qualified for the real lab; use the command-line workflow.
          </p>
        </div>

        <button className="approval-shortcut" onClick={() => setParams({ tab: 'approvals' })}>Pending approvals <strong>{pendingQuery.data?.count ?? '—'}</strong></button>
        {/* Emergency HALT & Operator Direct Hatch */}
        <div className="flex items-center gap-3">
          <button
            onClick={() => { setParams({ tab: 'run' }); setShowDirectHatch(!showDirectHatch); }}
            className="flex items-center gap-1.5 px-3 py-2 bg-industrial-950 hover:bg-industrial-850 border border-industrial-700 text-zinc-300 text-xs rounded transition"
          >
            <Terminal className="w-4 h-4 text-cyan-400" />
            <span>Advanced JSON</span>
          </button>

          <button
            onClick={() => setHaltDialogOpen(true)}
            disabled={haltMutation.isPending || !isActive}
            className="flex items-center gap-2 px-5 py-2 bg-rose-600 hover:bg-rose-500 text-white font-bold text-xs rounded shadow-lg shadow-rose-900/40 transition active:scale-95 disabled:opacity-40 disabled:cursor-not-allowed"
          >
            <OctagonAlert className="w-4 h-4" />
            <span>EMERGENCY HALT</span>
          </button>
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
          {value[0].toUpperCase() + value.slice(1)}</button>)}
      </div>
      {tab === 'library' && <section role="tabpanel" id="panel-library" aria-labelledby="tab-library">
        <CatalogPage onQueued={() => setParams({ tab: 'approvals' })} />
      </section>}
      {tab === 'approvals' && <section role="tabpanel" id="panel-approvals" aria-labelledby="tab-approvals"><PendingApprovals /></section>}
      {tab === 'run' && <section role="tabpanel" id="panel-run" aria-labelledby="tab-run" className="experiment-run">
      <QueryFeedback label="Run status" query={statusQuery} />
      {/* --- START MODIFICATION --- */}
      {/* Create experiment: pick an existing Connect profile; Direct Hatch stays below */}
      <form
        className="bg-industrial-900 border border-industrial-800 rounded-lg p-4 space-y-3 text-xs"
        data-testid="experiment-create-form"
        onSubmit={async (e) => {
          e.preventDefault();
          setHatchError(null);
          try {
            const body = buildFormExperiment();
            setDirectHatchJson(JSON.stringify(body, null, 2));
            setShowDirectHatch(true);
            setPendingDirect({ experiment: body, pinProfile: true });
          } catch (err: any) {
            setHatchError(err.message || 'Create failed');
          }
        }}
      >
        <div className="font-semibold uppercase tracking-wider text-zinc-200">
          Create experiment
        </div>
        <p className="text-[11px] text-zinc-500">
          Execution profile comes from Settings → Connect (no new env form). Execute uses the same Direct Hatch path.
        </p>
        <div className="grid md:grid-cols-2 lg:grid-cols-3 gap-3">
          <label className="block text-zinc-500">
            Execution profile
            <select
              data-testid="experiment-profile-select"
              value={selectedProfile}
              onChange={(e) => setFormProfile(e.target.value)}
              className="mt-1 w-full rounded border border-industrial-700 bg-industrial-950 px-2 py-1.5 text-zinc-200"
            >
              {profileOptions.length === 0 ? (
                <option value="">No Connect profile — open Settings</option>
              ) : (
                profileOptions.map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.type} · {o.profileName || o.label}
                  </option>
                ))
              )}
            </select>
          </label>
          <label className="block text-zinc-500">
            Name
            <input
              value={formName}
              onChange={(e) => setFormName(e.target.value)}
              className="mt-1 w-full rounded border border-industrial-700 bg-industrial-950 px-2 py-1.5 text-zinc-200"
            />
          </label>
          <label className="block text-zinc-500">
            Target service
            <input
              data-testid="experiment-target"
              value={formTarget}
              onChange={(e) => setFormTarget(e.target.value)}
              className="mt-1 w-full rounded border border-industrial-700 bg-industrial-950 px-2 py-1.5 text-zinc-200"
            />
          </label>
          <label className="block text-zinc-500">
            Namespace
            <input
              value={formNamespace}
              onChange={(e) => setFormNamespace(e.target.value)}
              className="mt-1 w-full rounded border border-industrial-700 bg-industrial-950 px-2 py-1.5 text-zinc-200"
            />
          </label>
          <label className="block text-zinc-500">
            Fault
            <select
              value={formFault}
              onChange={(e) => setFormFault(e.target.value)}
              className="mt-1 w-full rounded border border-industrial-700 bg-industrial-950 px-2 py-1.5 text-zinc-200"
            >
              <option value="network_latency">network_latency</option>
              <option value="packet_loss">packet_loss</option>
              <option value="process_kill">process_kill</option>
              <option value="resource_exhaustion">resource_exhaustion</option>
            </select>
          </label>
          <label className="block text-zinc-500">
            Duration
            <input
              value={formDuration}
              onChange={(e) => setFormDuration(e.target.value)}
              className="mt-1 w-full rounded border border-industrial-700 bg-industrial-950 px-2 py-1.5 text-zinc-200"
            />
          </label>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            data-testid="experiment-fill-hatch"
            className="px-3 py-1.5 rounded border border-industrial-700 text-cyan-300"
            onClick={() => {
              setDirectHatchJson(JSON.stringify(buildFormExperiment(), null, 2));
              setShowDirectHatch(true);
            }}
          >
            Load into Direct Hatch
          </button>
          <button
            type="submit"
            disabled={directRunMutation.isPending || !selectedProfile}
            className="px-3 py-1.5 rounded bg-rose-700 text-white disabled:opacity-40"
          >
            Review direct run
          </button>
        </div>
      </form>
      {/* --- END MODIFICATION --- */}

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
          <div className="text-xs font-mono space-y-1 text-right">
            <div>
              <span className="text-zinc-500">state </span>
              <span className="text-amber-300" data-testid="active-run-fsm">
                {status?.state || 'unknown'}
              </span>
            </div>
            <div>
              <span className="text-zinc-500">run_id </span>
              <span className="text-zinc-300">
                {status?.active_run?.run_id || activeLog?.run_id || '—'}
              </span>
            </div>
            <div>
              <span className="text-zinc-500">infra </span>
              <span className="text-cyan-300">
                {status?.active_run?.infra_id || activeLog?.infra_id || '—'}
              </span>
            </div>
            <div>
              <span className="text-zinc-500">elapsed </span>
              <span className="text-zinc-300">
                {status?.active_run?.elapsed_seconds != null
                  ? `${status.active_run.elapsed_seconds}s`
                  : '—'}
              </span>
            </div>
          </div>
        </div>
        <div className="p-3 border-b border-industrial-800 text-xs font-mono text-zinc-400 flex flex-wrap gap-3">
          <span>experiment: {status?.active_run?.name || activeLog?.experiment_name || '—'}</span>
          <span>sources: {(activeLog?.sources || []).join(', ') || '—'}</span>
        </div>
        <pre
          className="p-4 max-h-64 overflow-auto text-[11px] font-mono text-zinc-300 bg-industrial-950/80 whitespace-pre-wrap"
          data-testid="active-run-log"
        >
          {activeLog?.lines?.length ? activeLog.lines.join('\n') : !status ? 'Run status unavailable.' : isActiveRun ? 'Waiting for run output.' : 'No active run.'}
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
              <span>Advanced JSON (bypasses scenario approvals)</span>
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
            <code className="text-amber-400 font-mono">path_used="operator_direct"</code> and verifies blast radius policy.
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
        {/* Counted Filter Tabs */}
        <div className="p-3 border-b border-industrial-800 bg-industrial-950/80 flex flex-wrap gap-2 text-xs">
          {[
            { id: 'all', label: 'All', count: counts.all },
            { id: 'pass', label: 'PASS', count: counts.pass },
            { id: 'fail', label: 'FAIL', count: counts.fail },
            { id: 'partial', label: 'PARTIAL', count: counts.partial },
            { id: 'halted', label: 'HALTED', count: counts.halted },
            { id: 'running', label: 'RUNNING', count: counts.running },
          ].map((tab) => (
            <button
              key={tab.id}
              onClick={() => setFilterOutcome(tab.id)}
              className={`px-3 py-1.5 rounded transition flex items-center gap-1.5 text-xs font-semibold ${
                filterOutcome === tab.id
                  ? 'bg-industrial-800 text-zinc-100 border border-zinc-700'
                  : 'text-zinc-500 hover:text-zinc-300 hover:bg-industrial-900'
              }`}
            >
              <span>{tab.label}</span>
              <span
                className={`text-[10px] px-1.5 py-0.2 rounded-full ${
                  filterOutcome === tab.id ? 'bg-industrial-950 text-cyan-400' : 'bg-industrial-900 text-zinc-600'
                }`}
              >
                {historyData ? tab.count : '—'}
              </span>
            </button>
          ))}
        </div>

        {/* Runs Table */}
        {isLoading ? (
          <div className="p-12 text-center text-xs text-zinc-500">
            Loading run history...
          </div>
        ) : !historyData ? null : filteredRuns.length === 0 ? (
          <div className="p-12 text-center text-xs text-zinc-500">
            No experiment runs found matching filter '{filterOutcome.toUpperCase()}'.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs border-collapse">
              <thead>
                <tr className="border-b border-industrial-800 bg-industrial-950 text-zinc-400 text-[11px] uppercase tracking-wider">
                  <th className="py-3 px-4 font-medium">Run ID & Name</th>
                  <th className="py-3 px-4 font-medium">Actor & Path</th>
                  <th className="py-3 px-4 font-medium">Timing / Duration</th>
                  <th className="py-3 px-4 font-medium">Outcome Status</th>
                  <th className="py-3 px-4 font-medium">Notes</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-industrial-800">
                {filteredRuns.map((run) => {
                  const outcome = (run.outcome || '').toUpperCase();
                  return (
                    <tr key={run.run_id} className="hover:bg-industrial-850/50 transition-colors">
                      {/* Run ID & Name */}
                      <td className="py-3 px-4 align-top">
                        <div className="font-semibold text-zinc-100">{run.name}</div>
                        <div className="text-[10px] text-zinc-500 mt-0.5">
                          ID: <span className="text-zinc-400">{run.run_id.substring(0, 8)}...</span>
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

                      {/* Outcome Badge */}
                      <td className="py-3 px-4 align-top whitespace-nowrap">
                        {run.status === 'RUNNING' ? (
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-cyan-950 text-cyan-400 border border-cyan-800 text-[10px] animate-pulse">
                            <RotateCcw className="w-3 h-3 animate-spin" />
                            RUNNING
                          </span>
                        ) : outcome === 'PASS' || outcome === 'SUCCESS' ? (
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-emerald-950 text-emerald-400 border border-emerald-800 text-[10px] font-bold">
                            <CheckCircle2 className="w-3 h-3" />
                            PASS
                          </span>
                        ) : outcome === 'FAIL' || outcome === 'FAILURE' ? (
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-rose-950 text-rose-400 border border-rose-800 text-[10px] font-bold">
                            <XCircle className="w-3 h-3" />
                            FAIL
                          </span>
                        ) : outcome === 'PARTIAL' ? (
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-amber-950 text-amber-400 border border-amber-800 text-[10px] font-bold">
                            <AlertTriangle className="w-3 h-3" />
                            PARTIAL
                          </span>
                        ) : run.status === 'HALTED' ? (
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-orange-950 text-orange-400 border border-orange-800 text-[10px] font-bold">
                            <OctagonAlert className="w-3 h-3" />
                            HALTED
                          </span>
                        ) : (
                          <span className="px-2 py-0.5 rounded bg-zinc-800 text-zinc-400 text-[10px]">
                            {outcome || 'UNKNOWN'}
                          </span>
                        )}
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
        description={hatchError || 'Direct execution bypasses scenario approvals. Confirm only after checking this payload and the selected execution profile. Web execution is not qualified for the real lab.'}
        confirmDisabled={directRunMutation.isPending} onCancel={() => setPendingDirect(null)}
        onConfirm={async () => {
          if (!pendingDirect) return;
          try { if (pendingDirect.pinProfile) await pinProfileIfNeeded(); directRunMutation.mutate(pendingDirect.experiment); }
          catch (error) { setHatchError((error as Error).message); }
        }} />
    </div>
  );
};
