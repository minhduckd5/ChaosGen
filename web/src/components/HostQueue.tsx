import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../lib/api';
import type { HostFaultRow } from '../lib/hostFaults';

const button = 'rounded border px-2 py-1 text-xs disabled:opacity-40';
const clock = (epoch?: number) => (epoch ? new Date(epoch * 1000).toISOString().slice(11, 16) + ' UTC' : '');
const dose = (p: { dose: number; dose_unit: string | null }) => (p.dose_unit ? ` ${p.dose} ${p.dose_unit}` : '');

/** One line per step: "1a latency 200 ms on frontend-host 60s", with its outcome once it ran. */
function Steps({ row }: { row: HostFaultRow }) {
  const stages = row.plan.stages ?? [{ steps: [row.plan] }];
  const outcome = (runId: string) => row.steps?.find(s => s.run_id === runId);
  return <ol className="mt-1 space-y-0.5 text-zinc-400">
    {stages.map((stage, s) => stage.steps.map((p, i) => {
      const done = outcome(p.run_id);
      return <li key={p.run_id}>
        <span className="text-zinc-500">{s + 1}{stage.steps.length > 1 ? String.fromCharCode(97 + i) : ''}</span>{' '}
        {p.fault}{dose(p)} on {p.unit} ({p.ssh.host}), {p.seconds}s
        {done && <span className={done.outcome === 'success' ? 'text-emerald-400' : 'text-amber-300'}> · {done.outcome}
          {done.abort_reason ? `: ${done.abort_reason}` : ''}</span>}
      </li>;
    }))}
  </ol>;
}

/** Queued and running Bare Metal faults and scenarios: the second gate (Arm, with an in-page confirm) and Halt.
 *  Finished runs are in the History tab and on the Verdict page. */
export function HostQueue() {
  const client = useQueryClient();
  const list = useQuery({ queryKey: ['host-faults'], queryFn: () => api.listHostFaults(),
    refetchInterval: query => (query.state.data?.running.length ? 2000 : 10000) });
  const refresh = () => client.invalidateQueries({ queryKey: ['host-faults'] });
  const [confirming, setConfirming] = useState<string | null>(null);
  const arm = useMutation({ mutationFn: (id: string) => api.armHostFault(id), onSettled: () => { setConfirming(null); refresh(); } });
  const halt = useMutation({ mutationFn: (id: string) => api.haltHostFault(id), onSettled: refresh });
  const remove = useMutation({ mutationFn: (id: string) => api.deleteHostFault(id), onSettled: refresh });
  const open = (list.data?.items ?? []).filter(row => row.state !== 'done');
  if (!open.length) return null;
  const error = [arm, halt, remove].map(m => m.error).find(Boolean) as Error | undefined;

  return <section className="mt-4 rounded-lg border border-industrial-800 bg-industrial-900 p-4 text-xs" data-testid="host-queue"
    aria-labelledby="host-queue-title">
    <h3 id="host-queue-title" className="font-semibold uppercase tracking-wider text-zinc-200">Bare Metal queue</h3>
    <p className="mt-1 text-zinc-500">Every step ends on its host's own timer even if this app goes away. EMERGENCY HALT stops these too.</p>
    {error && <p role="alert" className="mt-2 text-amber-300">{error.message}</p>}
    <ul className="mt-3 space-y-2">
      {open.map(row => {
        const id = row.plan.run_id;
        const title = row.kind === 'scenario' ? `Scenario ${row.plan.name}` : `${row.plan.fault}${dose(row.plan)} on ${row.plan.unit}`;
        return <li key={id} className="rounded border border-industrial-800 bg-industrial-950/50 p-2" data-testid={`host-queue-row-${id}`}>
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-semibold text-zinc-100">{title}</span>
            <span className="text-zinc-500">queued by {row.queued_by} {clock(row.queued_at)}</span>
            <span className={row.state === 'running' ? 'text-rose-300' : 'text-zinc-400'}>{row.state}</span>
            {row.state === 'queued' && !row.trusted && <span className="text-amber-300">approval does not verify; queue it again</span>}
            <span className="ml-auto space-x-2">
              {row.state === 'queued' && confirming !== id && <>
                <button type="button" className={`${button} border-rose-800 text-rose-200`} disabled={!row.trusted}
                  onClick={() => setConfirming(id)}>Arm</button>
                <button type="button" className={`${button} border-industrial-700 text-zinc-400`} onClick={() => remove.mutate(id)}>Remove</button>
              </>}
              {confirming === id && <>
                <span className="text-rose-200">Run {title} now?</span>
                <button type="button" className={`${button} border-rose-700 bg-rose-950 text-rose-100`} disabled={arm.isPending}
                  onClick={() => arm.mutate(id)}>Confirm arm</button>
                <button type="button" className={`${button} border-industrial-700 text-zinc-400`} onClick={() => setConfirming(null)}>Cancel</button>
              </>}
              {row.state === 'running' && <button type="button" className={`${button} border-rose-600 bg-rose-900 text-white`}
                onClick={() => halt.mutate(id)}>Halt</button>}
            </span>
          </div>
          <Steps row={row} />
        </li>;
      })}
    </ul>
  </section>;
}
