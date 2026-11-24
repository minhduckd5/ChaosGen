import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { api } from '../lib/api';
import type { TargetInventory } from '../types';

const FIELD = 'w-full bg-industrial-950 border border-industrial-800 px-2 py-1 rounded text-zinc-200 text-xs mt-0.5';
const INJECTABLE = ['application', 'experiment_subject'];

export function TargetSetup({ profile, namespace, target, open = false,
  savedNote = 'Saved. Stage again to apply it to a queued item.' }: {
  profile: string;
  namespace: string;
  target: TargetInventory['namespaces'][string][number];
  /** start expanded, so Save is visible without opening the summary */
  open?: boolean;
  savedNote?: string;
}) {
  const queryClient = useQueryClient();
  const [role, setRole] = useState('');
  const [minReady, setMinReady] = useState('1');
  const [within, setWithin] = useState('60');
  const effectiveRole = target.role || role;
  const needsCheck = !effectiveRole || INJECTABLE.includes(effectiveRole);
  const valid = !!effectiveRole && (!needsCheck || (Number.isInteger(Number(minReady)) && Number(minReady) >= 1
    && Number(minReady) <= 50 && Number.isInteger(Number(within)) && Number(within) >= 5 && Number(within) <= 120));

  const save = useMutation({
    mutationFn: () => api.setUpTarget({
      profile, namespace, name: target.name, role: target.role ? undefined : role,
      min_ready: needsCheck ? Number(minReady) : 1, within_seconds: needsCheck ? Number(within) : 60,
    }),
    onSuccess: (saved) => {
      queryClient.setQueryData<TargetInventory>(['target-inventory', profile], (old) => old && ({
        ...old,
        namespaces: {
          ...old.namespaces,
          [namespace]: old.namespaces[namespace].map((s) => s.name !== target.name ? s : {
            ...s, role: saved.role, has_check: saved.has_check, has_abort: saved.has_abort, blocked: !INJECTABLE.includes(saved.role),
          }),
        },
      }));
      void queryClient.invalidateQueries({ queryKey: ['settings'] });
    },
  });

  const unlocked = !!target.role && target.has_check;
  const ready = unlocked && target.has_abort;
  return (
    <details className="text-[10px] text-zinc-500" open={open}>
      <summary className={`cursor-pointer ${ready ? 'text-emerald-400' : 'text-amber-300'}`}>
        {ready
          ? 'Role, success check and automatic abort set'
          : unlocked
            ? 'No automatic abort. Save again to add it.'
            : `Set up target (needs ${[!target.role && 'role', !target.has_check && 'success check'].filter(Boolean).join(' and ')}). Approval stays locked until then.`}
      </summary>
      <div className="grid grid-cols-2 gap-2 pt-2">
        {!target.role && (
          <label className="col-span-2">Role
            <select value={role} onChange={(e) => setRole(e.target.value)} className={FIELD}>
              <option value="" disabled>Choose a role</option>
              <option value="application">application (can be a fault target)</option>
              <option value="experiment_subject">experiment_subject (can be a fault target)</option>
              <option value="traffic_source">traffic_source (never a target)</option>
              <option value="observability">observability (never a target)</option>
              <option value="infrastructure">infrastructure (never a target)</option>
            </select>
          </label>
        )}
        {needsCheck && <>
          <label>Minimum ready replicas
            <input type="number" min={1} max={50} value={minReady} onChange={(e) => setMinReady(e.target.value)} className={FIELD} />
          </label>
          <label>Recover within (seconds from injection)
            <input type="number" min={5} max={120} value={within} onChange={(e) => setWithin(e.target.value)} className={FIELD} />
          </label>
          <p className="col-span-2">
            Checked before injection and after the fault. While it runs, the fault is aborted if another deployment in {namespace} loses readiness for 15s or that signal has no data. Targets of the same parallel stage do not count.
            {target.has_check && ' Saving replaces the current check.'}
          </p>
        </>}
        <button type="button" disabled={!valid || save.isPending} onClick={() => save.mutate()}
          className="col-span-2 px-2 py-1 border border-industrial-700 rounded text-zinc-200 disabled:opacity-40">
          {save.isPending ? 'Saving...' : 'Save target setup'}
        </button>
        {save.isError && <p role="alert" className="col-span-2 text-rose-300">{save.error.message}</p>}
        {save.isSuccess && <p role="status" className="col-span-2 text-emerald-400">{savedNote}</p>}
      </div>
    </details>
  );
}
