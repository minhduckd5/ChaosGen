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
} from 'lucide-react';
import { api } from '../lib/api';
import { ConfirmDialog } from '../components/ConfirmDialog';
import { useInfraContext } from '../context/InfraContext';
import { ExperimentRun, FsmState } from '../types';

const ACTIVE_DETAIL_STATES: FsmState[] = [
  'injecting',
  'verifying',
  'rollback',
  'steady_state_check',
];

function formatElapsed(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return '—';
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return m > 0 ? `${m}m ${s}s` : `${s}s`;
}

export const DashboardPage: React.FC = () => {
  const queryClient = useQueryClient();
  const { activeTarget } = useInfraContext();
  const [haltOpen, setHaltOpen] = useState(false);

  const { data: status } = useQuery({
    queryKey: ['status'],
    queryFn: api.getStatus,
    refetchInterval: 2000,
  });

  const { data: health } = useQuery({
    queryKey: ['health'],
    queryFn: api.getHealth,
    refetchInterval: 10000,
  });

  const { data: telemetryReady } = useQuery({
    queryKey: ['telemetry-ready'],
    queryFn: api.getTelemetryReady,
    refetchInterval: 15000,
  });

  const { data: pendingData } = useQuery({
    queryKey: ['pending'],
    queryFn: api.getPending,
    refetchInterval: 3000,
  });

  const { data: historyData } = useQuery({
    queryKey: ['history'],
    queryFn: api.getHistory,
    refetchInterval: 5000,
  });

  const haltMutation = useMutation({
    mutationFn: (targetScope: string) => api.halt(targetScope),
    onSuccess: (res) => {
      setHaltOpen(false);
      alert(
        `HALT path_used=${res.path_used || 'api_halt'} scope=${res.target_scope || 'global'}`
      );
      queryClient.invalidateQueries({ queryKey: ['status'] });
      queryClient.invalidateQueries({ queryKey: ['history'] });
      queryClient.invalidateQueries({ queryKey: ['audit'] });
    },
    onError: (err: Error) => alert(`HALT failed: ${err.message}`),
  });

  const state: FsmState = status?.state || 'idle';
  const showActive = ACTIVE_DETAIL_STATES.includes(state);
  const active = status?.active_run;
  const pending = pendingData?.pending || [];
  const pendingCount = pendingData?.count ?? status?.pending_count ?? pending.length;
  const recent: ExperimentRun[] = (historyData?.runs || []).slice(0, 8);
  const isActiveNonIdle = state !== 'idle' && state !== 'pending_approval';

  return (
    <div className="mx-auto max-w-6xl space-y-6 p-6 font-mono text-xs">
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
              OPERATIONS DASHBOARD
            </h1>
          </div>
          <p className="mt-1 max-w-2xl text-zinc-400">
            Overview of FSM health, HITL backlog, recent outcomes, and emergency abort.
            Topology map is out of scope — Honesty Pill remains in TopBar.
          </p>
        </div>
        <button
          type="button"
          onClick={() => setHaltOpen(true)}
          disabled={haltMutation.isPending}
          className="flex items-center gap-2 rounded bg-rose-600 px-5 py-2 text-xs font-bold text-white shadow-lg shadow-rose-900/40 transition hover:bg-rose-500 active:scale-95"
        >
          <OctagonAlert className="h-4 w-4" />
          EMERGENCY HALT
        </button>
      </div>

      {/* FSM & health strip */}
      <section className="grid gap-3 md:grid-cols-3">
        <div className="rounded-lg border border-industrial-800 bg-industrial-900 p-4 space-y-2">
          <div className="flex items-center gap-2 text-[10px] uppercase tracking-wider text-zinc-500">
            <Activity className="h-3.5 w-3.5 text-cyan-400" />
            FSM state
          </div>
          <div className="text-base font-bold uppercase text-zinc-100">
            {state.replace(/_/g, ' ')}
          </div>
          {showActive && (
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
              {active?.run_id && (
                <div className="truncate text-[10px] text-zinc-500">
                  run_id: {active.run_id}
                </div>
              )}
            </div>
          )}
        </div>

        <div className="rounded-lg border border-industrial-800 bg-industrial-900 p-4 space-y-2">
          <div className="flex items-center gap-2 text-[10px] uppercase tracking-wider text-zinc-500">
            <Radio className="h-3.5 w-3.5 text-emerald-400" />
            Sidecar & telemetry
          </div>
          <div>
            Health:{' '}
            <span
              className={
                health?.status === 'ok' ? 'font-semibold text-emerald-400' : 'text-rose-400'
              }
            >
              {health?.status || '…'}
            </span>
          </div>
          <div className="flex gap-3">
            <span>
              PROM{' '}
              <span
                className={
                  telemetryReady?.prometheus_configured ? 'text-emerald-400' : 'text-zinc-500'
                }
              >
                {telemetryReady?.prometheus_configured ? 'cfg' : 'off'}
              </span>
            </span>
            <span>
              LOKI{' '}
              <span
                className={telemetryReady?.loki_configured ? 'text-emerald-400' : 'text-zinc-500'}
              >
                {telemetryReady?.loki_configured ? 'cfg' : 'off'}
              </span>
            </span>
          </div>
          <div className="text-[10px] text-zinc-600">
            Target context: {activeTarget.label}
          </div>
        </div>

        <div className="rounded-lg border border-industrial-800 bg-industrial-900 p-4 space-y-2">
          <div className="flex items-center gap-2 text-[10px] uppercase tracking-wider text-zinc-500">
            <ShieldAlert className="h-3.5 w-3.5 text-amber-400" />
            Pending HITL
          </div>
          <div className="text-2xl font-bold text-amber-300">{pendingCount}</div>
          <ul className="space-y-1 text-[11px] text-zinc-400">
            {pending.slice(0, 3).map((p, i) => (
              <li key={`${p.name}-${i}`} className="truncate">
                {p.name}
              </li>
            ))}
            {pendingCount === 0 && (
              <li className="italic text-zinc-600">Queue empty — system clear</li>
            )}
          </ul>
          <Link
            to="/telemetry"
            className="inline-block text-[11px] text-cyan-400 hover:text-cyan-300"
          >
            Open HITL gate →
          </Link>
        </div>
      </section>

      {/* Recent runs */}
      <section className="overflow-hidden rounded-lg border border-industrial-800 bg-industrial-900">
        <div className="flex items-center justify-between border-b border-industrial-800 bg-industrial-950/80 px-4 py-3">
          <div className="flex items-center gap-2 text-[10px] font-semibold uppercase tracking-wider text-zinc-400">
            <FlaskConical className="h-3.5 w-3.5 text-rose-400" />
            Recent runs
          </div>
          <Link to="/experiments" className="text-[11px] text-cyan-400 hover:text-cyan-300">
            Experiments console →
          </Link>
        </div>
        {recent.length === 0 ? (
          <div className="p-8 text-center text-zinc-600">No runs recorded yet.</div>
        ) : (
          <table className="w-full text-left text-[11px]">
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
                  <td className="px-4 py-2 text-zinc-300">{r.outcome || r.status}</td>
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
          </table>
        )}
      </section>

      <ConfirmDialog
        open={haltOpen}
        mode="danger"
        title="Emergency HALT"
        description={
          showActive && active?.target
            ? `Abort active run against ${active.target} (${(active.fault_types || []).join(', ') || 'fault'}). Audit path_used=api_halt.`
            : 'Abort active injection and trigger rollback. Audit path_used=api_halt.'
        }
        confirmLabel="EXECUTE HALT"
        requireArm
        armLabel="I understand this aborts the active chaos run and triggers rollback immediately."
        scopeOptions={[
          { value: 'global', label: 'All infrastructures (global)' },
          {
            value: activeTarget.id === 'all' ? 'global' : activeTarget.id,
            label: `Active target only (${activeTarget.label})`,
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
