import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { CheckFindings, CheckSendBar, DraftExtras, FilingPanel, LinkedNote, PlanTable, StageEditor } from './StageEditor';
import { draftFromBatch, freshSlots, noFiling, pinOf, saveDraft, type Filing } from '../lib/runDraft';
import { ConfirmDialog } from './ConfirmDialog';
import { ENVIRONMENTS } from '../lib/environments';
import { api } from '../lib/api';
import { clearHostDraft, DOSE, peekHostDraft, type HostFaultRequest, type HostScenarioCheck, type GeneratedScenario, type HostScenarioRequest } from '../lib/hostFaults';
import { HOST_FAULTS, type HostFault, type HostTelemetry, type HostTelemetryUnit } from './ProfileTelemetryForm';

const field = 'mt-1 w-full rounded border border-industrial-700 bg-industrial-950 px-2 py-1 text-zinc-200';

const LABEL: Record<HostFault, string> = { cpu: 'CPU stress', memory: 'Memory stress', kill: 'Process kill', stop: 'Service stop',
  latency: 'Network latency', loss: 'Packet loss', partition: 'Network partition', db_block: 'Database port block',
  db_pause: 'Database pause', db_stop: 'Database clean stop', heap: 'JVM heap limit',
  load: 'Request load (flat)', load_ramp: 'Request load (ramp, then hold)',
  vm_stop: 'VM hard stop (Proxmox)' };
const DOSE_LABEL: Partial<Record<HostFault, string>> = { cpu: 'CPU', memory: 'Memory', latency: 'Latency', loss: 'Loss', heap: 'Heap limit', load: 'Rate', load_ramp: 'Peak rate' };

type Step = HostFaultRequest & { id: number; slot?: string };
type Stage = { id: number; steps: Step[] };
type HostProfile = { profile_id: string; name: string; architecture?: string | null; telemetry?: Partial<HostTelemetry> };
/** description and filing are optional: drafts saved before they existed still load. */
type Draft = { name: string; gap: number; stages: Stage[]; description?: string; filing?: Filing;
  /** only the builder's own blank stage: a Catalog load replaces it instead of adding after it */
  pristine?: boolean;
  /** the one Catalog entry this draft was filled from; a run sent from it is listed in that entry's run history */
  source?: string;
  /** the generated proposal this draft was loaded from; a run sent from it keeps answering that proposal's incident */
  proposal?: string };

let next = Date.now();
const newId = () => ++next;
const KEY = (profile: string) => `chaosgen.host-scenario.${profile}`;

function load(profile: string): Draft | null {
  try { return JSON.parse(sessionStorage.getItem(KEY(profile)) ?? 'null'); } catch { return null; }
}

const bodyOf = (draft: Draft): HostScenarioRequest => ({ name: draft.name.trim(), gap_seconds: draft.gap,
  stages: draft.stages.map(stage => ({ steps: stage.steps.map(({ unit, fault, dose, seconds }) => ({ unit, fault, dose, seconds })) })) });

/** Add one fault as a new chained stage of this profile's draft (the Catalog's Add to run) and open the builder on it. */
export function appendHostStage(profile: string, request: HostFaultRequest): void {
  const draft = load(profile) ?? { name: 'my-scenario', gap: 30, stages: [] };
  const next: Draft = { ...draft, stages: [...draft.stages, { id: newId(), steps: [{ id: newId(), ...request }] }] };
  try { sessionStorage.setItem(KEY(profile), JSON.stringify(next)); } catch { /* optional */ }
  openInBuilder(profile);
}

const OPEN = 'chaosgen.host-open';

/** Ask the Run builder to open on this host profile (it reads the request once). */
export function openInBuilder(profile: string): void {
  try { sessionStorage.setItem(OPEN, profile); } catch { /* optional */ }
}

/** Put a scenario (generated, or a Catalog batch with its description and filing) into this profile's builder draft
 *  and ask the Run builder to open on the profile. */
export function loadIntoBuilder(profile: string, request: HostScenarioRequest & { stages: { steps: { slot?: string }[] }[] },
  meta: { description?: string | null; filing?: Filing; source?: string; proposal?: string } = {}): void {
  const draft: Draft = { name: request.name, gap: request.gap_seconds, description: meta.description || '', filing: meta.filing,
    source: meta.source, proposal: meta.proposal,
    stages: request.stages.map(stage => ({ id: newId(), steps: stage.steps.map(step => ({ id: newId(), ...step })) })) };
  try { sessionStorage.setItem(KEY(profile), JSON.stringify(draft)); sessionStorage.setItem(OPEN, profile); } catch { /* optional */ }
}

/** Fill the Run builder with a generated scenario: a Kubernetes batch replaces the Kubernetes draft, a Bare Metal one the
 *  profile's draft. Check, Send to queue and Arm stay in the Run builder. */
export function loadGenerated(profileId: string, s: GeneratedScenario, proposal?: string): void {
  if (s.batch) { saveDraft({ ...draftFromBatch(s.batch), profile: pinOf(s.batch), proposal }); return; }
  loadIntoBuilder(profileId, s.request, { proposal });
}

/** Stages already in this profile's draft; an untouched draft counts as empty. */
export const hostStageCount = (profile: string) => { const draft = load(profile); return !draft || draft.pristine ? 0 : draft.stages.length; };

/** Add a Catalog entry's stages after this profile's draft (an untouched draft takes the entry whole), and ask the Run
 *  builder to open on the profile. Returns the new stages' numbers. */
export function appendToBuilder(profile: string, request: HostScenarioRequest & { stages: { steps: { slot?: string }[] }[] },
  meta: { description?: string | null; filing?: Filing; source?: string } = {}): { first: number; last: number } {
  const existing = load(profile);
  if (!existing || existing.pristine || !existing.stages.length) {
    loadIntoBuilder(profile, request, meta);
    return { first: 1, last: request.stages.length };
  }
  const added = freshSlots(existing.stages, request.stages as { steps: (HostFaultRequest & { slot?: string })[] }[]).map(stage =>
    ({ id: newId(), steps: stage.steps.map(step => ({ id: newId(), ...step })) }));
  const next: Draft = { ...existing, pristine: false, source: undefined, proposal: undefined, stages: [...existing.stages, ...added] };
  try { sessionStorage.setItem(KEY(profile), JSON.stringify(next)); } catch { /* optional */ }
  openInBuilder(profile);
  return { first: existing.stages.length + 1, last: existing.stages.length + request.stages.length };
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
    setDraft(d => ({ ...d, pristine: false, source: undefined, stages: [...d.stages, { id: newId(), steps: [{ id: newId(), ...incoming.request }] }] }));
    setDrafted(incoming.reason);
  }, [profileId]);
  // never overwrite a stage that arrived in the same render (the Analyze draft above)
  useEffect(() => { if (targets.length) setDraft(d => d.stages.length ? d : { ...d, pristine: true, stages: [{ id: newId(), steps: [blank()] }] }); },
    [targets.length]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { try { sessionStorage.setItem(KEY(profileId), JSON.stringify(draft)); } catch { /* optional */ } }, [draft, profileId]);

  const body = bodyOf(draft);
  const json = JSON.stringify(body);
  const [report, setReport] = useState<{ json: string; result: HostScenarioCheck } | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [moveError, setMoveError] = useState<string | null>(null);
  const current = report?.json === json && report.result.valid ? report.result : null;
  const check = useMutation({ mutationFn: () => api.checkHostScenario(profileId, body),
    onMutate: () => setMessage(null), onSuccess: result => setReport({ json, result }) });
  const send = useMutation({ mutationFn: () => api.queueHostScenario(profileId, body, current!.content_id!, draft.source, draft.proposal),
    onSuccess: row => {
      setMessage(`Queued ${row.plan.name}. Nothing was injected. Arm it from the Pending queue tab.`);
      client.invalidateQueries({ queryKey: ['host-faults'] });
    } });
  // a batch in the Catalog, beside the Kubernetes batches; checked again whenever it is used
  const [filingOpen, setFilingOpen] = useState(false);
  const filing = draft.filing || { ...noFiling(), architecture: profile?.architecture || 'unknown' };
  const saveTemplate = useMutation({ mutationFn: () => api.saveHostBatch(profileId, body, current!.content_id!, {
      description: draft.description?.trim() || undefined, architecture: filing.architecture, tags: filing.tags,
      hypothesis: filing.hypothesis.trim() || undefined, source_template: draft.source }),
    onSuccess: saved => {
      setFilingOpen(false);
      setMessage(`Saved ${saved.name} to the Catalog as a batch, DESCRIBED until a run of it gives an answer. Nothing was queued.`);
      client.invalidateQueries({ queryKey: ['batch-templates'] });
    } });

  const saveAsTemplate = useMutation({ mutationFn: () => api.saveHostTemplate(profileId, body, current!.content_id!, {
      description: draft.description?.trim() || undefined, architecture: filing.architecture, tags: filing.tags,
      hypothesis: filing.hypothesis.trim() || undefined }),
    onSuccess: saved => {
      setFilingOpen(false);
      setMessage(`Saved ${saved.name} to the Catalog as a template, without its units, DESCRIBED until a run of it gives an answer. Nothing was queued.`);
      client.invalidateQueries({ queryKey: ['templates'] });
    } });
  const sharing = (slot?: string) => slot ? draft.stages.flatMap(stage => stage.steps).filter(step => step.slot === slot).length : 1;
  /** a new unit for a step, keeping its fault when the unit allows it */
  const withUnit = (step: Step, name: string): Step => {
    const next = targets.find(u => u.name === name);
    const fault = next?.allowed_faults?.includes(step.fault) ? step.fault : (next?.allowed_faults?.[0] ?? step.fault) as HostFault;
    return { ...step, unit: name, fault, dose: fault === step.fault ? step.dose : DOSE[fault]?.start ?? 0 };
  };
  const setUnit = (s: number, i: number, name: string) => {
    const slot = draft.stages[s].steps[i].slot;
    edit(all => all.map((stage, si) => ({ ...stage, steps: stage.steps.map((step, ii) =>
      (si === s && ii === i) || (slot && step.slot === slot) ? withUnit(step, name) : step) })));
  };

  const edit = (update: (stages: Stage[]) => Stage[]) => { setDraft(d => ({ ...d, pristine: false, stages: update(d.stages) })); setMessage(null); };
  const [clearing, setClearing] = useState(false);
  const clearDraft = () => {
    setDraft({ name: 'my-scenario', gap: 30, pristine: true, stages: [{ id: newId(), steps: [blank()] }] });
    setReport(null); setFilingOpen(false); setClearing(false); setMessage('Cleared the draft. Nothing was queued or changed on a host.');
  };
  const setStep = (s: number, i: number, patch: Partial<Step>) => edit(all => all.map((stage, si) => si !== s ? stage
    : { ...stage, steps: stage.steps.map((step, ii) => ii === i ? { ...step, ...patch } : step) }));

  if (settings.isLoading) return <p className="text-zinc-500">Loading the profile…</p>;
  if (!targets.length) return <p className="text-amber-300" data-testid="host-fault-no-targets">
    This profile has no fault targets yet. Mark a unit as a target and allow faults in Settings, Connect.</p>;
  const error = [check.error, send.error, saveTemplate.error, saveAsTemplate.error].find(Boolean) as Error | undefined;
  const failures = report?.json === json ? report.result.checks.filter(c => c.status !== 'pass') : [];

  return <div className="space-y-3" data-testid="host-scenario-builder">
    <div className="grid md:grid-cols-3 gap-3">
      <label className="text-zinc-500">Name
        <input aria-label="Scenario name" className={field} value={draft.name} onChange={e => setDraft({ ...draft, pristine: false, name: e.target.value })} /></label>
      <label className="text-zinc-500">Description
        <input aria-label="Batch description" className={field} maxLength={300} value={draft.description || ''}
          onChange={e => setDraft({ ...draft, pristine: false, description: e.target.value })} /></label>
      <label className="text-zinc-500">Gap between stages (s)
        <input aria-label="Gap between stages" type="number" min={0} max={300} className={field} value={draft.gap}
          onChange={e => setDraft({ ...draft, pristine: false, gap: Number(e.target.value) })} /></label>
      <p className="text-zinc-500 md:col-span-3">Each stage waits for the system to recover before the gap. Faults in one stage run on different hosts.
        {protectedUnits.length > 0 && <> Protected, never targeted: {protectedUnits.map(u => u.name).join(', ')}.</>}</p>
    </div>
    {drafted && <p className="text-cyan-300" data-testid="host-fault-drafted">
      Added a stage drafted from Analyze evidence ({drafted}). Check the scenario before sending it to the queue.</p>}

    <StageEditor stages={draft.stages} edit={edit} maxParallel={maxParallel} newStep={blank} newStageId={newId}
      onError={setMoveError} renderFields={(step, s, i) => {
        const unit = targets.find(u => u.name === step.unit);
        const dose = DOSE[step.fault];
        const where = `Stage ${s + 1} step ${i + 1}`;
        return <>
          <label className="text-zinc-500 w-56">Unit<LinkedNote count={sharing(step.slot)} />
            <select aria-label={`${where} unit`} className={field} value={step.unit} onChange={e => setUnit(s, i, e.target.value)}>
              {!step.unit && <option value="">Choose a unit</option>}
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
        </>;
      }} />

    <CheckSendBar checking={check.isPending} canCheck={draft.stages.length > 0} onCheck={() => check.mutate()} canSend={!!current}
      sending={send.isPending} onSend={() => send.mutate()}
      sendTitle={current ? 'Counts as your approval. Arm is a separate step in the Pending queue tab.' : 'Check the scenario first; any edit needs a new Check.'}
      status={report && { valid: report.result.valid, text: report.result.valid
        ? `${report.result.checks.length} checks passed · ${report.result.content_id!.slice(0, 8)}${report.json !== json ? ' · edited since Check' : ''}`
        : `${report.result.checks.filter(c => c.status === 'fail').length} problem(s)` }}
      extra={<DraftExtras canSave={!!current && !saveTemplate.isPending} onSave={() => setFilingOpen(open => !open)}
        onClear={() => setClearing(true)} filesUnavailable={`Not available for ${ENVIRONMENTS.host.name} scenarios yet: JSON files hold Kubernetes batches.`} />} />
    {filingOpen && current && <FilingPanel filing={filing} onChange={f => setDraft({ ...draft, pristine: false, filing: f })}
      saving={saveTemplate.isPending || saveAsTemplate.isPending} onSave={() => saveTemplate.mutate()}
      onSaveTemplate={() => saveAsTemplate.mutate()} onCancel={() => setFilingOpen(false)} />}
    <ConfirmDialog open={clearing} title="Clear the Run draft" requireArm={false} confirmLabel="Clear"
      description="Stages, name, description and filing are emptied. Nothing queued or saved in the Catalog is changed." onCancel={() => setClearing(false)} onConfirm={clearDraft} />
    {draft.proposal && <p data-testid="draft-proposal" className="text-zinc-400">Loaded from proposal {draft.proposal.slice(0, 8)}: a run
      sent from here still answers that proposal's incident, and the Catalog records that it was edited.</p>}
    {error && <p role="alert" className="text-rose-400">{error.message}</p>}
    {message && <p role="status" className="text-emerald-300">{message}</p>}
    {moveError && <p role="alert" className="text-rose-400">{moveError}</p>}
    <CheckFindings findings={failures.map(c => ({ level: 'fail' as const, where: c.where, check: c.check, detail: c.detail }))} />
    {current?.plan && <PlanTable headers={['Stage', 'Starts', 'Unit', 'Host', 'Runs', 'Ends by']}
      rows={current.plan.stages.flatMap((stage, s) => stage.steps.map((p, i) => ({ key: p.run_id, cells: [
        `${s + 1}${stage.steps.length > 1 ? String.fromCharCode(97 + i) : ''}`,
        s === 0 ? 'at Arm' : `after stage ${s} recovers, +${current.plan!.gap_seconds}s`,
        p.unit, p.ssh.host, p.wrapper_argv.slice(3, -1).join(' '), p.expiry] })))}
      foot={current.estimated_seconds != null ? `About ${current.estimated_seconds}s of faults and gaps, plus each stage's recovery watch.` : null} />}
  </div>;
}
