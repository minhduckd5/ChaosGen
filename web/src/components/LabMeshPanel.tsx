import React from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Wrench, Power } from 'lucide-react';
import { api, type LabMeshStatus } from '../lib/api';

/**
 * Lab Mesh Prepare / End-lab controls (PR3).
 * Prepare never auto-approves or injects; End-lab retains CRDs by policy.
 * Experiment cleanup ≠ environment teardown (End lab).
 */
export const LabMeshPanel: React.FC<{ system?: string }> = ({ system }) => {
  const qc = useQueryClient();
  const { data, isLoading, error, isFetching } = useQuery({
    queryKey: ['lab-mesh', system ?? null],
    queryFn: () => api.getLabMeshStatus(system),
    refetchInterval: 5000,
  });

  const prepareMut = useMutation({
    mutationFn: () => api.prepareLabMesh(system),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['lab-mesh'] });
      qc.invalidateQueries({ queryKey: ['pending'] });
    },
  });

  const teardownMut = useMutation({
    mutationFn: () => api.teardownLabMesh(system),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['lab-mesh'] });
    },
  });

  const status: LabMeshStatus | undefined = data;
  const state = String(status?.state ?? 'absent');
  const busy = state === 'preparing' || state === 'tearing_down';
  const activeRun = Boolean(status?.active_run || status?.run_claimed);
  const bindingUnavailable = status?.binding?.available === false;
  // Prefer backend gates; fall back to local state rules.
  const canPrepare =
    !busy &&
    !activeRun &&
    !bindingUnavailable &&
    !prepareMut.isPending &&
    (status?.can_prepare ??
      (state === 'absent' ||
        state === 'failed' ||
        state === 'needs_recovery' ||
        state === 'identity_unverified' ||
        state === 'ready'));
  const canTeardown =
    !busy &&
    !activeRun &&
    !bindingUnavailable &&
    !teardownMut.isPending &&
    (status?.can_teardown ??
      (state === 'ready' || state === 'failed' || state === 'needs_recovery'));

  const prepareErr =
    prepareMut.error instanceof Error
      ? prepareMut.error.message
      : prepareMut.error
        ? String(prepareMut.error)
        : null;
  const teardownErr =
    teardownMut.error instanceof Error
      ? teardownMut.error.message
      : teardownMut.error
        ? String(teardownMut.error)
        : null;

  const teardownSessionState = teardownMut.data?.session?.state;
  const teardownComplete =
    Boolean(teardownMut.data?.torn_down) && teardownSessionState === 'absent';
  const teardownIncomplete =
    teardownMut.isSuccess &&
    teardownMut.data &&
    (!teardownMut.data.torn_down || teardownSessionState !== 'absent');

  return (
    <section
      data-testid="lab-mesh-panel"
      className="rounded-md border border-industrial-800 bg-industrial-900/50 p-3 space-y-2"
    >
      <div className="flex items-center justify-between gap-2">
        <div className="text-[10px] font-mono uppercase tracking-wider text-zinc-500 font-semibold">
          Lab Mesh Environment
        </div>
        <span
          data-testid="lab-mesh-state"
          className="text-[11px] font-mono text-cyan-300/90"
        >
          {isLoading && !status ? '…' : state}
          {isFetching && status ? '' : ''}
        </span>
      </div>
      <p className="text-[11px] text-zinc-500 leading-snug">
        Prepare installs a pinned Chaos Mesh session. End lab tears down AIO-owned
        workloads only (CRDs retained). Never auto-approves or injects. Distinct from
        experiment CR cleanup.
      </p>
      {activeRun ? (
        <div className="text-[11px] text-recovered" data-testid="lab-mesh-active-run">
          Active experiment run — End lab blocked until run finishes / claim released
        </div>
      ) : null}
      {bindingUnavailable ? (
        <div className="text-[11px] text-recovered" data-testid="lab-mesh-binding">
          End lab unavailable: {(status?.binding?.reasons || []).join('; ') || 'binding incomplete'}
        </div>
      ) : null}
      {status?.chart_version ? (
        <div className="text-[10px] font-mono text-zinc-600">
          chart {status.chart}@{status.chart_version}
        </div>
      ) : null}
      {status?.error ? (
        <div className="text-[11px] text-recovered" data-testid="lab-mesh-error">
          {status.error}
        </div>
      ) : null}
      {error ? (
        <div className="text-[11px] text-collapsed" data-testid="lab-mesh-load-error">
          Failed to load lab mesh status
        </div>
      ) : null}
      {prepareErr ? (
        <div className="text-[11px] text-collapsed" data-testid="lab-mesh-prepare-error">
          {prepareErr}
        </div>
      ) : null}
      {teardownErr ? (
        <div className="text-[11px] text-collapsed" data-testid="lab-mesh-teardown-error">
          {teardownErr}
        </div>
      ) : null}
      <div className="flex flex-wrap gap-2 pt-1">
        <button
          type="button"
          data-testid="lab-mesh-prepare"
          disabled={!canPrepare}
          onClick={() => prepareMut.mutate()}
          className="inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs rounded bg-cyan-800/80 hover:bg-cyan-700 disabled:opacity-60 text-cyan-50"
        >
          <Wrench className="w-3 h-3" />
          Prepare Environment
        </button>
        <button
          type="button"
          data-testid="lab-mesh-teardown"
          disabled={!canTeardown}
          onClick={() => teardownMut.mutate()}
          className="inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs rounded bg-zinc-800 hover:bg-zinc-700 disabled:opacity-60 text-zinc-200 border border-zinc-700"
        >
          <Power className="w-3 h-3" />
          End Lab
        </button>
      </div>
      {prepareMut.data && (
        <div className="text-[10px] text-zinc-500" data-testid="lab-mesh-prepare-result">
          prepared={String(prepareMut.data.prepared)} session=
          {String(prepareMut.data.session?.state ?? '')} auto_approved=
          {String(prepareMut.data.auto_approved)} auto_injected=
          {String(prepareMut.data.auto_injected)}
        </div>
      )}
      {teardownMut.data && (
        <div
          className="text-[10px] text-zinc-500"
          data-testid="lab-mesh-teardown-result"
          data-complete={teardownComplete ? 'true' : 'false'}
        >
          torn_down={String(teardownMut.data.torn_down)} session=
          {String(teardownSessionState ?? '')} foreign_deleted=
          {String(teardownMut.data.foreign_deleted)} crds_retained=
          {String(teardownMut.data.crds_retained)}
          {teardownIncomplete ? ' (incomplete — not environment-clean)' : ''}
        </div>
      )}
    </section>
  );
};
