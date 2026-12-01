import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowDown, ArrowUp, Plus, Send, ShieldCheck, X } from 'lucide-react';
import { api } from '../lib/api';
import { clearHostDraft, DOSE, peekHostDraft, type HostFaultRequest, type HostScenarioCheck, type HostScenarioRequest } from '../lib/hostFaults';
import { HOST_FAULTS, type HostFault, type HostTelemetry, type HostTelemetryUnit } from './HostTelemetryForm';

const field = 'mt-1 w-full rounded border border-industrial-700 bg-industrial-950 px-2 py-1 text-zinc-200';

const LABEL: Record<HostFault, string> = { cpu: 'CPU stress', memory: 'Memory stress', kill: 'Process kill', stop: 'Service stop',
  latency: 'Network latency', loss: 'Packet loss', partition: 'Network partition', db_block: 'Database port block',
  db_pause: 'Database pause', db_stop: 'Database clean stop' };
const DOSE_LABEL: Partial<Record<HostFault, string>> = { cpu: 'CPU', memory: 'Memory', latency: 'Latency', loss: 'Loss' };

type Step = HostFaultRequest & { id: number };
type Stage = { id: number; steps: Step[] };
type HostProfile = { profile_id: string; name: string; telemetry?: Partial<HostTelemetry> };
type Draft = { name: string; gap: number; stages: Stage[] };

let next = Date.now();
const newId = () => ++next;
const KEY = (profile: string) => `chaosgen.host-scenario.${profile}`;

function load(profile: string): Draft | null {
  try { return JSON.parse(sessionStorage.getItem(KEY(profile)) ?? 'null'); } catch { return null; }
}

const OPEN = 'chaosgen.host-open';

/** Put a generated scenario into this profile's builder draft and ask the Run builder to open on the profile. */
export function loadIntoBuilder(profile: string, request: HostScenarioRequest): void {
  const draft: Draft = { name: request.name, gap: request.gap_seconds, stages: request.stages.map(stage => ({ id: newId(),
    steps: stage.steps.map(step => ({ id: newId(), ...step })) })) };
  try { sessionStorage.setItem(KEY(profile), JSON.stringify(draft)); sessionStorage.setItem(OPEN, profile); } catch { /* optional */ }
}

/** The host profile a generated scenario asked to open on, once. */
export function takeOpenRequest(): string | null {
  try { const id = sessionStorage.getItem(OPEN); sessionStorage.removeItem(OPEN); return id; } catch { return null; }
}

/** Why a unit cannot run a fault, or null when it can. */
export function blockedReason(unit: HostTelemetryUnit | undefined, fault: string): string | null {
  if (!HOST_FAULTS.includes(fault as HostFault)) return 'the host script does not run it yet';
  if (!unit) return 'choose a unit';
  return unit.allowed_faults?.includes(fault as HostFault) ? null : `not allowed on ${unit.name}`;
}

/** The Run builder for a Bare Metal profile: the same stages and parallel/chained faults as a Kubernetes batch, with
 *  host units and the wrapper's faults. Check plans every step on the server; Send to queue approves; Arm is in the
 *  Pending queue tab. */
export function HostScenarioBuilder({ profileId }: { profileId: string }) {
  const client = useQueryClient();
  const settings = useQuery({ queryKey: ['settings'], queryFn: api.getSettings });
  const doc = settings.data?.settings as { connect?: { host_profiles?: HostProfile[] }; batch?: { max_parallel_faults?: number } } | undefined;
  const profile = doc?.connect?.host_profiles?.find(p => p.profile_id === profileId);
  const units = profile?.telemetry?.units ?? [];
  const targets = units.filter(u => u.role === 'target');
  const protectedUnits = units.filter(u => u.role !== 'target');
  const maxSeconds = profile?.telemetry?.max_fault_seconds ?? 120;
  const maxParallel = Number(doc?.batch?.max_parallel_faults ?? 3);

  const blank = (): Step => {
    const unit = targets[0];
    const fault = (unit?.allowed_faults?.[0] ?? 'cpu') as HostFault;
    return { id: newId(), unit: unit?.name ?? '', fault, dose: DOSE[fault]?.start ?? 0, seconds: 60 };
  };
  const [draft, setDraft] = useState<Draft>(() => load(profileId) ?? { name: 'my-scenario', gap: 30, stages: [] });
  const [drafted, setDrafted] = useState<string | null>(null);
  // a fault drafted on the Analyze page arrives once, as a new chained stage
  useEffect(() => {
    const incoming = peekHostDraft();
    if (!incoming || incoming.profile_id !== profileId) return;
    clearHostDraft();
    setDraft(d => ({ ...d, stages: [...d.stages, { id: newId(), steps: [{ id: newId(), ...incoming.request }] }] }));
    setDrafted(incoming.reason);
  }, [profileId]);
  // never overwrite a stage that arrived in the same render (the Analyze draft above)
  useEffect(() => { if (targets.length) setDraft(d => d.stages.length ? d : { ...d, stages: [{ id: newId(), steps: [blank()] }] }); },
    [targets.length]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { try { sessionStorage.setItem(KEY(profileId), JSON.stringify(draft)); } catch { /* optional */ } }, [draft, profileId]);

  const body: HostScenarioRequest = { name: draft.name.trim(), gap_seconds: draft.gap,
    stages: draft.stages.map(stage => ({ steps: stage.steps.map(({ unit, fault, dose, seconds }) => ({ unit, fault, dose, seconds })) })) };
  const json = JSON.stringify(body);
  const [report, setReport] = useState<{ json: string; result: HostScenarioCheck } | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const current = report?.json === json && report.result.valid ? report.result : null;
  const check = useMutation({ mutationFn: () => api.checkHostScenario(profileId, body),
    onMutate: () => setMessage(null), onSuccess: result => setReport({ json, result }) });
  const send = useMutation({ mutationFn: () => api.queueHostScenario(profileId, body, current!.content_id!),
    onSuccess: row => {
      setMessage(`Queued ${row.plan.name}. Nothing was injected. Arm it from the Pending queue tab.`);
      client.invalidateQueries({ queryKey: ['host-faults'] });
    } });

  const edit = (update: (stages: Stage[]) => Stage[]) => { setDraft(d => ({ ...d, stages: update(d.stages) })); setMessage(null); };
  const setStep = (s: number, i: number, patch: Partial<Step>) => edit(all => all.map((stage, si) => si !== s ? stage
    : { ...stage, steps: stage.steps.map((step, ii) => ii === i ? { ...step, ...patch } : step) }));
  const move = (from: number, to: number) => edit(all => { const copy = [...all]; const [it] = copy.splice(from, 1); copy.splice(to, 0, it); return copy; });

  if (settings.isLoading) return <p className="text-zinc-500">Loading the profile…</p>;
  if (!targets.length) return <p className="text-amber-300" data-testid="host-fault-no-targets">
    This profile has no fault targets yet. Mark a unit as a target and allow faults in Settings, Connect.</p>;
  const error = [check.error, send.error].find(Boolean) as Error | undefined;
  const failures = report?.json === json ? report.result.checks.filter(c => c.status !== 'pass') : [];

  return <div className="space-y-3" data-testid="host-scenario-builder">
    <div className="grid md:grid-cols-3 gap-3">
      <label className="text-zinc-500">Name
        <input aria-label="Scenario name" className={field} value={draft.name} onChange={e => setDraft({ ...draft, name: e.target.value })} /></label>
      <label className="text-zinc-500">Gap between stages (s)
        <input aria-label="Gap between stages" type="number" min={0} max={300} className={field} value={draft.gap}
          onChange={e => setDraft({ ...draft, gap: Number(e.target.value) })} /></label>
      <p className="text-zinc-500 self-end">Each stage waits for the system to recover before the gap. Faults in one stage run on different hosts.
        {protectedUnits.length > 0 && <> Protected, never targeted: {protectedUnits.map(u => u.name).join(', ')}.</>}</p>
    </div>
    {drafted && <p className="text-cyan-300" data-testid="host-fault-drafted">
      Added a stage drafted from Analyze evidence ({drafted}). Check the scenario before sending it to the queue.</p>}

    <ol className="space-y-2" aria-label="Stages">
      {draft.stages.map((stage, s) => <li key={stage.id} data-testid={`host-stage-${s + 1}`}
        className="rounded border border-industrial-800 bg-industrial-950/50 p-2">
        <div className="flex items-center gap-2 text-zinc-400">
          <span className="font-semibold text-zinc-200">Stage {s + 1}</span>
          <span>({stage.steps.length > 1 ? 'parallel' : 'chain'})</span>
          <span className="ml-auto flex gap-1">
            <button type="button" aria-label={`Move stage ${s + 1} up`} disabled={s === 0} onClick={() => move(s, s - 1)}>
              <ArrowUp className="w-3.5 h-3.5" /></button>
            <button type="button" aria-label={`Move stage ${s + 1} down`} disabled={s === draft.stages.length - 1} onClick={() => move(s, s + 1)}>
              <ArrowDown className="w-3.5 h-3.5" /></button>
          </span>
        </div>
        {stage.steps.map((step, i) => {
          const unit = targets.find(u => u.name === step.unit);
          const dose = DOSE[step.fault];
          const where = `Stage ${s + 1} step ${i + 1}`;
          return <div key={step.id} className="mt-2 flex flex-wrap items-end gap-2">
            <label className="text-zinc-500 w-56">Unit
              <select aria-label={`${where} unit`} className={field} value={step.unit} onChange={e => {
                const next = targets.find(u => u.name === e.target.value);
                const fault = next?.allowed_faults?.includes(step.fault) ? step.fault : (next?.allowed_faults?.[0] ?? step.fault) as HostFault;
                setStep(s, i, { unit: e.target.value, fault, dose: fault === step.fault ? step.dose : DOSE[fault]?.start ?? 0 });
              }}>
                {targets.map(u => <option key={u.name} value={u.name}>{u.name} ({u.ssh_host || '?'}, {u.service || 'no service'})</option>)}
              </select></label>
            <label className="text-zinc-500 w-60">Fault
              <select aria-label={`${where} fault`} className={field} value={step.fault}
                onChange={e => { const fault = e.target.value as HostFault; setStep(s, i, { fault, dose: DOSE[fault]?.start ?? 0 }); }}>
                {HOST_FAULTS.map(f => { const why = blockedReason(unit, f);
                  return <option key={f} value={f} disabled={!!why}>{LABEL[f]}{why ? ` (${why})` : ''}</option>; })}
              </select></label>
            {step.fault === 'partition' && <label className="text-zinc-500 w-40">Direction
              <select aria-label={`${where} dose`} className={field} value={step.dose}
                onChange={e => setStep(s, i, { dose: Number(e.target.value) })}>
                <option value={1}>one-way (requests lost)</option><option value={2}>both ways</option>
              </select></label>}
            {dose && step.fault !== 'partition' && <label className="text-zinc-500 w-32">{DOSE_LABEL[step.fault]} ({dose.unit})
              <input aria-label={`${where} dose`} type="number" min={dose.low} max={dose.high} className={field} value={step.dose}
                onChange={e => setStep(s, i, { dose: Number(e.target.value) })} /></label>}
            <label className="text-zinc-500 w-28" title={step.fault === 'kill' ? 'A kill happens once; this is how long AIO watches afterwards.' : undefined}>
              {step.fault === 'kill' ? 'Watch (s)' : 'Duration (s)'}
              <input aria-label={`${where} seconds`} type="number" min={10} max={maxSeconds} className={field} value={step.seconds}
                onChange={e => setStep(s, i, { seconds: Number(e.target.value) })} /></label>
            <button type="button" aria-label={`Remove ${where.toLowerCase()}`} className="ml-auto pb-1.5 text-zinc-500 hover:text-rose-300"
              onClick={() => edit(all => all.map((st, si) => si !== s ? st : { ...st, steps: st.steps.filter((_, ii) => ii !== i) })
                .filter(st => st.steps.length > 0))}><X className="w-3.5 h-3.5" /></button>
          </div>;
        })}
        {stage.steps.length < maxParallel && <button type="button" className="mt-2 inline-flex items-center gap-1 text-cyan-300"
          onClick={() => edit(all => all.map((st, si) => si === s ? { ...st, steps: [...st.steps, blank()] } : st))}>
          <Plus className="w-3 h-3" /> Add parallel fault</button>}
      </li>)}
    </ol>
    <button type="button" className="inline-flex items-center gap-1 text-cyan-300"
      onClick={() => edit(all => [...all, { id: newId(), steps: [blank()] }])}><Plus className="w-3 h-3" /> Add chained fault</button>

    <div className="flex flex-wrap items-center gap-2 border-t border-industrial-800 pt-3">
      <button type="button" className="inline-flex items-center gap-1 px-3 py-1.5 rounded border border-cyan-800 text-cyan-300 disabled:opacity-40"
        disabled={check.isPending || !draft.stages.length} onClick={() => check.mutate()}>
        <ShieldCheck className="w-3.5 h-3.5" /> {check.isPending ? 'Checking…' : 'Check'}</button>
      <button type="button" className="inline-flex items-center gap-1 px-3 py-1.5 rounded bg-emerald-800 text-white disabled:opacity-40"
        disabled={!current || send.isPending} onClick={() => send.mutate()}
        title={current ? 'Counts as your approval. Arm is a separate step in the Pending queue tab.' : 'Check the scenario first; any edit needs a new Check.'}>
        <Send className="w-3.5 h-3.5" /> Send to queue</button>
      {report && <span role="status" className={report.result.valid ? 'text-emerald-400' : 'text-rose-400'}>
        {report.result.valid ? `${report.result.checks.length} checks passed · ${report.result.content_id!.slice(0, 8)}${report.json !== json ? ' · edited since Check' : ''}`
          : `${report.result.checks.filter(c => c.status === 'fail').length} problem(s)`}</span>}
    </div>
    {error && <p role="alert" className="text-rose-400">{error.message}</p>}
    {message && <p role="status" className="text-emerald-300">{message}</p>}
    {failures.length > 0 && <ul aria-label="Check results" className="space-y-1">
      {failures.map((c, i) => <li key={i} className="text-rose-300"><span className="font-semibold">FAIL</span> {c.where} · {c.check}: {c.detail}</li>)}
    </ul>}
    {current?.plan && <table className="w-full font-mono text-[11px]" aria-label="Plan">
      <thead><tr className="text-zinc-500 text-left"><th>Stage</th><th>Starts</th><th>Unit</th><th>Host</th><th>Runs</th><th>Ends by</th></tr></thead>
      <tbody>{current.plan.stages.flatMap((stage, s) => stage.steps.map((p, i) => <tr key={p.run_id} className="text-zinc-300">
        <td>{s + 1}{stage.steps.length > 1 ? String.fromCharCode(97 + i) : ''}</td>
        <td>{s === 0 ? 'at Arm' : `after stage ${s} recovers, +${current.plan!.gap_seconds}s`}</td>
        <td>{p.unit}</td><td>{p.ssh.host}</td><td>{p.wrapper_argv.slice(3, -1).join(' ')}</td><td>{p.expiry}</td>
      </tr>))}</tbody>
      {current.estimated_seconds != null && <tfoot><tr><td colSpan={6} className="text-zinc-500">
        About {current.estimated_seconds}s of faults and gaps, plus each stage's recovery watch.</td></tr></tfoot>}
    </table>}
  </div>;
}
