import React, { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../lib/api';
import { clearHostDraft, DOSE, peekHostDraft, type HostFaultPlanResult, type HostFaultRequest, type HostFaultRow } from '../lib/hostFaults';
import type { HostFault, HostTelemetry } from './HostTelemetryForm';

type HostProfile = { profile_id: string; name: string; telemetry?: Partial<HostTelemetry> };

const input = 'mt-1 w-full rounded border border-industrial-800 bg-industrial-950 px-2 py-1 text-zinc-200';
const button = 'rounded border px-2 py-1 text-xs disabled:opacity-40';
const clock = (epoch?: number) => (epoch ? new Date(epoch * 1000).toISOString().slice(11, 16) + ' UTC' : '');

/** Bare Metal faults: Check plan (dry run), Send to queue (approval), then Arm and Halt on the queued row.
 *  embedded with profileId: the Run builder already chose the profile, so the panel shows only that one, without its own frame. */
export const HostFaultPanel: React.FC<{ profileId?: string; embedded?: boolean }> = ({ profileId: fixed, embedded }) => {
  const client = useQueryClient();
  const settings = useQuery({ queryKey: ['settings'], queryFn: api.getSettings });
  const profiles = (((settings.data?.settings as { connect?: { host_profiles?: HostProfile[] } })?.connect?.host_profiles) ?? [])
    .filter(p => p.telemetry?.units?.some(u => u.role === 'target' && u.allowed_faults?.length))
    .filter(p => !fixed || p.profile_id === fixed);
  // A fault drafted on the Analyze page prefills the form once; it is only a starting point for Check plan.
  const [drafted] = useState(peekHostDraft);
  useEffect(() => { clearHostDraft(); }, []);
  const [profileId, setProfileId] = useState(fixed ?? drafted?.profile_id ?? '');
  const profile = profiles.find(p => p.profile_id === profileId) ?? profiles[0];
  const targets = (profile?.telemetry?.units ?? []).filter(u => u.role === 'target' && u.allowed_faults?.length);
  const [form, setForm] = useState<Partial<HostFaultRequest>>(drafted?.request ?? {});
  const unit = targets.find(u => u.name === form.unit) ?? targets[0];
  const fault = (unit?.allowed_faults?.includes(form.fault as HostFault) ? form.fault : unit?.allowed_faults?.[0]) as HostFault | undefined;
  const dose = DOSE[fault ?? 'kill'];
  const body: HostFaultRequest | null = unit && fault ? {
    unit: unit.name, fault, dose: dose ? (form.dose ?? dose.start) : 0, seconds: form.seconds ?? 60,
  } : null;
  const [checked, setChecked] = useState<{ key: string; result: HostFaultPlanResult } | null>(null);
  const key = JSON.stringify([profile?.profile_id, body]);
  const plan = useMutation({ mutationFn: () => api.planHostFault(profile!.profile_id, body!),
    onSuccess: result => setChecked({ key, result }) });
  const list = useQuery({ queryKey: ['host-faults'], queryFn: api.listHostFaults, enabled: profiles.length > 0,
    refetchInterval: query => (query.state.data?.running.length ? 2000 : false) });
  const refresh = () => client.invalidateQueries({ queryKey: ['host-faults'] });
  const queue = useMutation({ mutationFn: () => api.queueHostFault(profile!.profile_id, body!),
    onSuccess: () => { setChecked(null); refresh(); } });
  const [confirming, setConfirming] = useState<string | null>(null);
  const arm = useMutation({ mutationFn: api.armHostFault, onSettled: () => { setConfirming(null); refresh(); } });
  const halt = useMutation({ mutationFn: api.haltHostFault, onSettled: refresh });
  const remove = useMutation({ mutationFn: api.deleteHostFault, onSettled: refresh });

  if (!profiles.length) return fixed && settings.data ? <p className="text-xs text-amber-300" data-testid="host-fault-no-targets">
    This profile has no fault targets yet. Mark a unit as a target and allow faults in Settings, Connect.</p> : null;
  const current = checked?.key === key ? checked.result : null;
  const set = (patch: Partial<HostFaultRequest>) => setForm({ ...form, ...patch });
  const error = [plan, queue, arm, halt, remove].map(m => m.error).find(Boolean) as Error | undefined;

  return (
    <section className={embedded ? 'text-sm' : 'rounded-lg border border-industrial-800 bg-industrial-900 p-4 text-sm'}
      aria-labelledby="host-fault-title" data-testid="host-fault-panel">
      <h3 id="host-fault-title" className="font-medium text-zinc-200">Bare Metal fault</h3>
      <p className="mt-1 text-xs text-zinc-500">
        One fault on one host unit, through the host&apos;s aio-fault wrapper. Every fault ends on the host&apos;s own timer even if
        this app goes away. Check the plan, send it to the queue, then arm it.
      </p>
      <div className={`mt-3 grid grid-cols-2 gap-2 ${fixed ? 'md:grid-cols-4' : 'md:grid-cols-5'}`}>
        {!fixed && <label className="text-xs text-zinc-400">Profile
          <select aria-label="Fault profile" className={input} value={profile?.profile_id}
            onChange={e => { setProfileId(e.target.value); setForm({}); }}>
            {profiles.map(p => <option key={p.profile_id} value={p.profile_id}>{p.name}</option>)}
          </select></label>}
        <label className="text-xs text-zinc-400">Unit
          <select aria-label="Fault unit" className={input} value={unit?.name} onChange={e => setForm({ unit: e.target.value })}>
            {targets.map(u => <option key={u.name} value={u.name}>{u.name} ({u.service || 'no service'})</option>)}
          </select></label>
        <label className="text-xs text-zinc-400">Fault
          <select aria-label="Fault type" className={input} value={fault} onChange={e => set({ fault: e.target.value as HostFault, dose: undefined })}>
            {unit?.allowed_faults?.map(f => <option key={f} value={f}>{f}</option>)}
          </select></label>
        {dose && <label className="text-xs text-zinc-400">Dose ({dose.unit})
          <input aria-label="Fault dose" type="number" min={dose.low} max={dose.high} className={input}
            value={form.dose ?? dose.start} onChange={e => set({ dose: Number(e.target.value) })} /></label>}
        <label className="text-xs text-zinc-400">Seconds
          <input aria-label="Fault seconds" type="number" min={10} max={profile?.telemetry?.max_fault_seconds ?? 120} className={input}
            value={form.seconds ?? 60} onChange={e => set({ seconds: Number(e.target.value) })} /></label>
      </div>
      <div className="mt-3 flex flex-wrap gap-2">
        <button type="button" className={`${button} border-industrial-700 text-cyan-300`} disabled={!body || plan.isPending}
          onClick={() => plan.mutate()}>Check plan</button>
        <button type="button" className={`${button} border-cyan-800 text-cyan-200`} disabled={!current?.valid || queue.isPending}
          onClick={() => queue.mutate()} title={current?.valid ? '' : 'Check the plan first'}>Send to queue</button>
      </div>
      {drafted && profile?.profile_id === drafted.profile_id && <p className="mt-2 text-xs text-cyan-300" data-testid="host-fault-drafted">
        Drafted from Analyze evidence ({drafted.reason}). Check the plan before sending it to the queue.</p>}
      {error && <p role="alert" className="mt-2 text-xs text-amber-300">{error.message}</p>}
      {current && <div className="mt-3 text-xs" data-testid="host-fault-check">
        <ul>{current.checks.map(c => <li key={c.check} className={c.status === 'pass' ? 'text-zinc-400' : 'text-amber-300'}>
          {c.status === 'pass' ? '✓' : '✗'} {c.check}: {c.detail}</li>)}</ul>
        {current.plan && <p className="mt-1 text-zinc-300">
          Runs <code>{current.plan.wrapper_argv.slice(3, -1).join(' ')}</code> as {current.plan.ssh.user}@{current.plan.ssh.host}.
          Ends by: {current.plan.expiry}.</p>}
      </div>}

      {!!list.data?.items.length && <table className="mt-4 w-full text-left text-xs" aria-label="Bare Metal fault queue">
        <thead className="text-zinc-500"><tr><th>Fault</th><th>Host</th><th>Queued</th><th>State</th><th /></tr></thead>
        <tbody>{[...list.data.items].reverse().map((row: HostFaultRow) => {
          const id = row.plan.run_id;
          return <tr key={id} className="border-t border-industrial-800" data-testid={`host-fault-row-${id}`}>
            <td>{row.plan.fault}{row.plan.dose_unit ? ` ${row.plan.dose} ${row.plan.dose_unit}` : ''} on {row.plan.unit}, {row.plan.seconds}s</td>
            <td>{row.plan.ssh.host}</td>
            <td>{row.queued_by} {clock(row.queued_at)}</td>
            <td>{row.state === 'done' ? `${row.outcome}${row.abort_reason ? `: ${row.abort_reason}` : ''}${row.error ? `: ${row.error}` : ''}`
              : row.state}{row.state === 'queued' && !row.trusted && ' (approval does not verify)'}</td>
            <td className="space-x-2 text-right">
              {row.state === 'queued' && confirming !== id && <>
                <button type="button" className={`${button} border-rose-800 text-rose-200`} disabled={!row.trusted}
                  onClick={() => setConfirming(id)}>Arm</button>
                <button type="button" className={`${button} border-industrial-700 text-zinc-400`} onClick={() => remove.mutate(id)}>Remove</button>
              </>}
              {confirming === id && <>
                <span className="text-rose-200">Run {row.plan.fault} on {row.plan.ssh.host} now?</span>
                <button type="button" className={`${button} border-rose-700 bg-rose-950 text-rose-100`} disabled={arm.isPending}
                  onClick={() => arm.mutate(id)}>Confirm arm</button>
                <button type="button" className={`${button} border-industrial-700 text-zinc-400`} onClick={() => setConfirming(null)}>Cancel</button>
              </>}
              {row.state === 'done' && <a className="text-cyan-300 underline" href={`/evaluation?run=${id}`}>Verdict</a>}
              {row.state === 'running' && <button type="button" className={`${button} border-rose-600 bg-rose-900 text-white`}
                onClick={() => halt.mutate(id)}>Halt</button>}
            </td>
          </tr>;
        })}</tbody>
      </table>}
    </section>
  );
};
