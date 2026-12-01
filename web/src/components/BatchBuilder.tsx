import { useEffect, useMemo, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { ArrowDown, ArrowUp, BookmarkPlus, Download, GripVertical, Plus, ShieldCheck, Send, SplitSquareVertical, Upload, X } from 'lucide-react';
import { api } from '../lib/api';
import { applyPrimaryConnect, listPrimaryConnectOptions, resolvePrimaryInfraId } from '../lib/primaryConnect';
import { ConfirmDialog } from './ConfirmDialog';
import type { BatchCheckItem, BatchCheckReport } from '../types';
import { TargetSetup } from './TargetSetup';
import { HostScenarioBuilder, takeOpenRequest } from './HostScenarioBuilder';
import { peekHostDraft } from '../lib/hostFaults';
import { ARCHITECTURES, FAULTS, exportFile, hasDraftContent, loadDraft, newId, newStep, noFiling, parseImport, saveDraft, serverFault,
  type Draft, type Fault, type Filing, type Stage, type Step } from '../lib/runDraft';
import type { ToolsDetect } from '../types';

type Drag = { kind: 'stage'; stage: number } | { kind: 'step'; stage: number; step: number };

const field = 'mt-1 w-full rounded border border-industrial-700 bg-industrial-950 px-2 py-1 text-zinc-200';
const SETUP_FIXES = ['no verified workload role', 'no abort condition', 'success check cannot verify the target'];

/** Chaos Mesh kills once and never again on its own: the duration of a kill is how long ChaosGen watches. */
const isKill = (fault: Fault) => fault === 'process_kill' || fault === 'container_kill';

function faultBody(step: Step): Record<string, unknown> {
  const body: Record<string, unknown> = { fault_type: serverFault(step.fault), duration: step.duration.trim() };
  if (step.fault === 'network_latency') Object.assign(body, { latency: step.latency.trim(), jitter: step.jitter.trim() || undefined });
  if (step.fault === 'packet_loss') body.loss_percentage = Number(step.loss);
  if (step.fault === 'resource_exhaustion') body.cpu_percent = Number(step.cpu);
  if (step.fault === 'packet_corrupt') body.corrupt_percentage = Number(step.corrupt);
  if (step.fault === 'packet_duplicate') body.duplicate_percentage = Number(step.duplicate);
  if (step.fault === 'bandwidth_limit') body.rate = (step.rate || '').trim();
  if (step.fault === 'memory_stress') body.memory_bytes = (step.memory || '').trim();
  if (step.fault === 'network_partition') Object.assign(body, { partition_target: (step.partner || '').trim(), direction: step.direction || 'both' });
  if (step.fault === 'container_kill') body.container_names = (step.containers || '').split(',').map(n => n.trim()).filter(Boolean);
  if (isKill(step.fault) && (step.repeat || '').trim()) body.repeat_every = (step.repeat || '').trim();
  return body;
}

export function buildBatch(name: string, description: string, gap: number, stages: Stage[], profile?: string) {
  return {
    name: name.trim(),
    description: description.trim() || undefined,
    gap_seconds: gap,
    stages: stages.map((stage, s) => ({
      steps: stage.steps.map((step, i) => ({
        name: `${name.trim()}-s${s + 1}${stage.steps.length > 1 ? String.fromCharCode(97 + i) : ''}`.slice(0, 40),
        target: { type: 'service', name: step.target.trim(), namespace: step.namespace.trim() || 'default' },
        faults: [faultBody(step)],
        rollback: true,
        pinned_infra_id: profile || undefined,
      })),
    })),
  };
}

/** Tags as the server accepts them: lowercase words joined by dashes, no duplicates. */
export function tagList(text: string): string[] {
  const tags = text.split(',').map(t => t.trim().toLowerCase().replace(/[^a-z0-9-]+/g, '-').replace(/^-+|-+$/g, '')).filter(Boolean);
  return [...new Set(tags)].slice(0, 12);
}

function move<T>(items: T[], from: number, to: number): T[] {
  const copy = [...items];
  const [item] = copy.splice(from, 1);
  copy.splice(to, 0, item);
  return copy;
}

/** Build a batch, Check it like `terraform validate`, then send exactly what passed to the queue. */
export function BatchBuilder() {
  const queryClient = useQueryClient();
  const [initial] = useState(loadDraft); // the Catalog's Add to run writes into this draft
  const [name, setName] = useState(initial.name);
  const [description, setDescription] = useState(initial.description);
  const [gap, setGap] = useState(initial.gap);
  const [stages, setStages] = useState<Stage[]>(initial.stages);
  const [filing, setFiling] = useState<Filing>(initial.filing || noFiling());
  const [filingOpen, setFilingOpen] = useState(false);
  const [imported, setImported] = useState<Draft | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const [drag, setDrag] = useState<Drag | null>(null);
  const [report, setReport] = useState<BatchCheckReport | null>(null);
  const [checked, setChecked] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const { data: settingsData } = useQuery({ queryKey: ['settings'], queryFn: api.getSettings });
  const settingsDoc = (settingsData?.settings || {}) as Record<string, any>;
  const activeProfile = resolvePrimaryInfraId(settingsDoc) || '';
  const profileOptions = useMemo(() => listPrimaryConnectOptions(settingsDoc), [settingsData]);
  // a fault drafted on the Analyze page for a Bare Metal profile opens the builder on that profile
  const [chosenProfile, setChosenProfile] = useState(() => {
    const drafted = peekHostDraft();
    const generated = takeOpenRequest();
    return drafted ? `connect-host:${drafted.profile_id}` : generated ? `connect-host:${generated}` : initial.profile;
  });
  const profile = chosenProfile || activeProfile;
  // the form follows the profile's environment: Bare Metal faults go through the host's wrapper, not Chaos Mesh
  const hostProfile = profileOptions.find(o => o.id === profile)?.type === 'host' ? profile.replace(/^connect-host:/, '') : null;
  const notActive = !hostProfile && !!profile && profile !== activeProfile;
  const maxParallel = Number(settingsDoc.batch?.max_parallel_faults ?? 3); // Settings, Batches; Check enforces it
  const defaultGap = settingsDoc.batch?.default_gap_seconds;
  useEffect(() => { if (initial.pristine && typeof defaultGap === 'number') setGap(defaultGap); }, [initial, defaultGap]);
  const [confirmActive, setConfirmActive] = useState(false);
  const makeActive = useMutation({
    mutationFn: () => api.updateSettings(applyPrimaryConnect(settingsDoc, profile)),
    onSuccess: () => { setConfirmActive(false); queryClient.invalidateQueries({ queryKey: ['settings'] }); },
    onError: (err: Error) => { setConfirmActive(false); setError(err.message); },
  });
  // read-only cluster call, made only when the operator asks; TargetSetup updates this cache
  const [wantTargets, setWantTargets] = useState(false);
  const inventory = useQuery({ queryKey: ['target-inventory', profile], queryFn: () => api.getTargetInventory(profile),
    enabled: wantTargets && !!profile });
  const [setup, setSetup] = useState<string | null>(null);
  // filled by the Tools page; until tools are detected every fault stays offered and Check decides
  const tools = useQuery<ToolsDetect>({ queryKey: ['tools-detect'], queryFn: api.detectTools, enabled: false });
  const installed = tools.data?.reachable ? new Set(tools.data.chaos_mesh?.faults || []) : null;
  const targets = useMemo(() => Object.entries(inventory.data?.namespaces || {})
    .flatMap(([namespace, rows]) => rows.filter(row => !row.blocked).map(row => ({ namespace, ...row }))), [inventory.data]);

  useEffect(() => saveDraft({ name, description, gap, profile: chosenProfile, stages, filing,
    pristine: !!initial.pristine && stages === initial.stages && name === initial.name && description === initial.description && gap === initial.gap,
  }), [initial, name, description, gap, chosenProfile, stages, filing]);
  const batch = buildBatch(name, description, gap, stages, profile);
  const json = JSON.stringify(batch);
  const current = report?.valid && checked === json;

  const edit = (update: (stages: Stage[]) => Stage[]) => { setStages(update); setMessage(null); };
  const setStep = (s: number, i: number, patch: Partial<Step>) =>
    edit(all => all.map((stage, si) => si !== s ? stage : { ...stage, steps: stage.steps.map((step, ii) => ii === i ? { ...step, ...patch } : step) }));
  const removeStep = (s: number, i: number) =>
    edit(all => all.map((stage, si) => si !== s ? stage : { ...stage, steps: stage.steps.filter((_, ii) => ii !== i) })
      .filter(stage => stage.steps.length > 0));

  function drop(toStage: number, toStep?: number) {
    if (!drag) return;
    setDrag(null);
    if (drag.kind === 'stage') return edit(all => move(all, drag.stage, toStage));
    if (drag.stage !== toStage && stages[toStage].steps.length >= maxParallel) {
      setError(`A stage holds at most ${maxParallel} faults (Settings, Batches).`);
      return;
    }
    setError(null);
    edit(all => {
      const copy = all.map(stage => ({ ...stage, steps: [...stage.steps] }));
      const [step] = copy[drag.stage].steps.splice(drag.step, 1);
      copy[toStage].steps.splice(toStep ?? copy[toStage].steps.length, 0, step);
      return copy.filter(stage => stage.steps.length > 0);
    });
  }

  /** Take a step out of its stage into a new chained stage placed before stage ``at`` (stages.length: at the end). */
  function splitOut(from: { stage: number; step: number }, at: number) {
    setError(null);
    edit(all => {
      const copy = all.map(stage => ({ ...stage, steps: [...stage.steps] }));
      const [step] = copy[from.stage].steps.splice(from.step, 1);
      copy.splice(at, 0, { id: newId(), steps: [step] });
      return copy.filter(stage => stage.steps.length > 0);
    });
  }
  function dropAsStage(at: number) {
    if (drag?.kind !== 'step') return;
    setDrag(null);
    splitOut(drag, at);
  }
  const stepDrag = drag?.kind === 'step';
  const newStageZone = (at: number) => stepDrag && (
    <li key={`zone-${at}`} data-testid={`new-stage-zone-${at}`} aria-label={`Drop here for a new chained stage ${at + 1}`}
      className="rounded border border-dashed border-cyan-700 px-2 py-1 text-center text-[11px] text-cyan-300"
      onDragOver={e => e.preventDefault()} onDrop={e => { e.preventDefault(); e.stopPropagation(); dropAsStage(at); }}>
      Drop here: new chained stage
    </li>
  );

  const check = useMutation({
    mutationFn: () => api.checkBatch(batch),
    onMutate: () => { setError(null); setMessage(null); },
    onSuccess: result => { setReport(result); setChecked(json); },
    onError: (err: Error) => setError(err.message),
  });
  const send = useMutation({
    mutationFn: () => api.queueBatch(batch, report!.content_id!),
    onSuccess: result => {
      setMessage(`Queued ${result.names.length} step(s). Nothing was injected. Arm the batch from the Pending queue tab.`);
      queryClient.invalidateQueries({ queryKey: ['pending'] });
    },
    onError: (err: Error) => setError(err.message),
  });
  const saveTemplate = useMutation({
    mutationFn: () => api.saveBatchTemplate(batch, report!.content_id!, {
      architecture: filing.architecture, tags: filing.tags, hypothesis: filing.hypothesis.trim() || undefined }),
    onSuccess: result => {
      setFilingOpen(false);
      setMessage(`Saved ${result.name} to the Catalog. It is checked again whenever it is used.`);
      queryClient.invalidateQueries({ queryKey: ['batch-templates'] });
    },
    onError: (err: Error) => setError(err.message),
  });

  /** Replace the whole draft, as loading a Catalog template does; a new Check is needed after it. */
  function applyDraft(draft: Draft) {
    setName(draft.name); setDescription(draft.description); setGap(draft.gap); setChosenProfile(draft.profile || '');
    setStages(draft.stages); setFiling(draft.filing || noFiling());
    setReport(null); setChecked(null); setError(null);
    setMessage(`Imported ${draft.name}: ${draft.stages.length} stage(s). Check it before sending.`);
  }
  async function readImport(file: File) {
    try {
      const draft = parseImport(await file.text());
      if (hasDraftContent()) setImported(draft); else applyDraft(draft);
    } catch (err) {
      setError(`Import failed: ${(err as Error).message}`);
    }
  }
  function download() {
    const url = URL.createObjectURL(new Blob([exportFile(batch, filing)], { type: 'application/json' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = `${name.trim() || 'batch'}.chaosgen.json`;
    link.click();
    URL.revokeObjectURL(url);
    setMessage(`Exported ${link.download}. Edit it if you like and import it back here.`);
  }

  const failures = (report?.checks || []).filter(c => c.status !== 'pass');
  function fixable(c: BatchCheckItem): string | null {
    const where = /^stage (\d+) step (\d+)$/.exec(c.where);
    if (!where || !SETUP_FIXES.some(text => c.detail.includes(text))) return null;
    return report?.plan[Number(where[1]) - 1]?.steps[Number(where[2]) - 1]?.target ?? null;
  }
  const setupRow = setup && (() => {
    const [namespace, name] = setup.split('/');
    const row = inventory.data?.namespaces[namespace]?.find(t => t.name === name);
    return { namespace, name, row };
  })();
  return (
    <section className="bg-industrial-900 border border-industrial-800 rounded-lg p-4 space-y-4 text-xs" data-testid="batch-builder">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="font-semibold uppercase tracking-wider text-zinc-200">Create experiment batch</h2>
        <label className="text-[11px] text-zinc-500 flex items-center gap-2">
          Execution profile
          <select aria-label="Execution profile" className="rounded border border-industrial-700 bg-industrial-950 px-2 py-1 text-zinc-200"
            value={profile} onChange={e => { setChosenProfile(e.target.value); setMessage(null); }}>
            {profileOptions.length === 0 && <option value="">No Connect profile</option>}
            {profileOptions.map(o => <option key={o.id} value={o.id}>{o.type} · {o.profileName || o.label}{o.id === activeProfile ? ' (active)' : ''}</option>)}
          </select>
          {profileOptions.length === 0 && <Link className="underline" to="/settings">Add one in Settings</Link>}
        </label>
      </div>
      {notActive && (
        <div role="alert" className="flex flex-wrap items-center gap-2 rounded border border-amber-800 bg-amber-950/40 p-2 text-amber-200">
          This is not the active profile. Check and Arm refuse a batch pinned to another profile.
          <button type="button" className="ml-auto px-2 py-1 rounded border border-amber-700" disabled={makeActive.isPending}
            onClick={() => setConfirmActive(true)}>Make active</button>
        </div>
      )}
      {hostProfile && <>
        <p className="text-zinc-500" data-testid="host-builder-note">
          Bare Metal profile: faults run through each host's aio-fault script and end on the host's own timer. Units, faults and
          limits come from this profile in Settings, Connect.</p>
        <HostScenarioBuilder key={hostProfile} profileId={hostProfile} />
      </>}
      {!hostProfile && <>
      <ConfirmDialog open={confirmActive} title="Change the active execution profile"
        description={`Every run, Check and HALT will use ${profile} after this. Runs already queued for another profile will be refused until you switch back.`}
        confirmLabel="Make active" requireArm armLabel="I understand this changes the execution profile for every run."
        confirmDisabled={makeActive.isPending} onCancel={() => setConfirmActive(false)} onConfirm={() => makeActive.mutate()} />

      <div className="grid md:grid-cols-3 gap-3">
        <label className="text-zinc-500">Name
          <input aria-label="Batch name" className={field} value={name} onChange={e => { setName(e.target.value); setMessage(null); }} />
        </label>
        <label className="text-zinc-500">Description
          <input className={field} value={description} onChange={e => setDescription(e.target.value)} />
        </label>
        <label className="text-zinc-500">Gap between stages (s)
          <input type="number" min={0} max={300} className={field} value={gap} onChange={e => setGap(Number(e.target.value))} />
        </label>
      </div>

      <div className="flex items-center gap-2">
        <button type="button" className="px-2 py-1 rounded border border-industrial-700 text-zinc-300"
          disabled={!profile || inventory.isFetching} onClick={() => wantTargets ? inventory.refetch() : setWantTargets(true)}>
          {inventory.isFetching ? 'Loading targets…' : 'Load targets'}
        </button>
        {inventory.error && <span className="text-rose-400">{(inventory.error as Error).message}</span>}
        {inventory.data && <span className="text-zinc-500">{targets.length} target(s) available</span>}
        <datalist id="batch-targets">{targets.map(t => <option key={`${t.namespace}/${t.name}`} value={t.name}>{t.namespace}</option>)}</datalist>
      </div>

      <ol className="space-y-2" aria-label="Stages">
        {stages.map((stage, s) => [newStageZone(s), (
          <li key={stage.id} data-testid={`stage-${s + 1}`}
            className={`rounded border p-2 ${drag ? 'border-dashed border-cyan-800' : 'border-industrial-800'} bg-industrial-950/50`}
            onDragOver={e => e.preventDefault()} onDrop={e => { e.preventDefault(); drop(s); }}>
            <div className="flex items-center gap-2 text-zinc-400">
              <span draggable onDragStart={() => setDrag({ kind: 'stage', stage: s })} onDragEnd={() => setDrag(null)}
                className="cursor-grab" title="Drag to reorder stages"><GripVertical className="w-3.5 h-3.5" /></span>
              <span className="font-semibold text-zinc-200">Stage {s + 1}</span>
              <span>({stage.steps.length > 1 ? 'parallel' : 'chain'})</span>
              <span className="ml-auto flex gap-1">
                <button type="button" aria-label={`Move stage ${s + 1} up`} disabled={s === 0}
                  onClick={() => edit(all => move(all, s, s - 1))}><ArrowUp className="w-3.5 h-3.5" /></button>
                <button type="button" aria-label={`Move stage ${s + 1} down`} disabled={s === stages.length - 1}
                  onClick={() => edit(all => move(all, s, s + 1))}><ArrowDown className="w-3.5 h-3.5" /></button>
              </span>
            </div>
            {stage.steps.map((step, i) => (
              <div key={step.id} className="mt-2 flex flex-wrap gap-2 items-end"
                onDragOver={e => e.preventDefault()} onDrop={e => { e.preventDefault(); e.stopPropagation(); drop(s, i); }}>
                <span draggable onDragStart={e => { e.stopPropagation(); setDrag({ kind: 'step', stage: s, step: i }); }}
                  onDragEnd={() => setDrag(null)} className="cursor-grab text-zinc-500 pb-1.5" title="Drag to another stage, or between stages for a new chained one">
                  <GripVertical className="w-3.5 h-3.5" />
                </span>
                <label className="text-zinc-500 w-44">Target
                  <input aria-label={`Stage ${s + 1} step ${i + 1} target`} list="batch-targets" className={field}
                    value={step.target} onChange={e => {
                      const match = targets.find(t => t.name === e.target.value);
                      setStep(s, i, { target: e.target.value, ...(match ? { namespace: match.namespace } : {}) });
                    }} />
                </label>
                <label className="text-zinc-500 w-28">Namespace
                  <input className={field} value={step.namespace} onChange={e => setStep(s, i, { namespace: e.target.value })} />
                </label>
                <label className="text-zinc-500 w-40">Fault
                  <select aria-label={`Stage ${s + 1} step ${i + 1} fault`} className={field} value={step.fault}
                    onChange={e => setStep(s, i, { fault: e.target.value as Fault })}>
                    {FAULTS.map(([value, label]) => {
                      const missing = installed !== null && !installed.has(serverFault(value));
                      return <option key={value} value={value} disabled={missing}>{label}{missing ? ' (not installed)' : ''}</option>;
                    })}
                  </select>
                </label>
                <label className="text-zinc-500 w-24" title={isKill(step.fault)
                  ? 'A kill happens once. This is how long ChaosGen watches the target afterwards.' : undefined}>
                  {isKill(step.fault) ? 'Watch window' : 'Duration'}
                  <input aria-label={`Stage ${s + 1} step ${i + 1} duration`} className={field} value={step.duration}
                    onChange={e => setStep(s, i, { duration: e.target.value })} />
                </label>
                {isKill(step.fault) && (
                  <label className="text-zinc-500 w-24" title="Kill again every N seconds of the window. Empty: one kill at the start.">
                    Repeat every
                    <input aria-label={`Stage ${s + 1} step ${i + 1} repeat`} className={field} value={step.repeat || ''}
                      placeholder="once" onChange={e => setStep(s, i, { repeat: e.target.value })} />
                  </label>
                )}
                {step.fault === 'network_latency' && <>
                  <label className="text-zinc-500 w-24">Latency<input className={field} value={step.latency} onChange={e => setStep(s, i, { latency: e.target.value })} /></label>
                  <label className="text-zinc-500 w-20">Jitter<input className={field} value={step.jitter} onChange={e => setStep(s, i, { jitter: e.target.value })} /></label>
                </>}
                {step.fault === 'packet_loss' && <label className="text-zinc-500 w-20">Loss %
                  <input type="number" className={field} value={step.loss} onChange={e => setStep(s, i, { loss: e.target.value })} /></label>}
                {step.fault === 'resource_exhaustion' && <label className="text-zinc-500 w-20">CPU %
                  <input type="number" className={field} value={step.cpu} onChange={e => setStep(s, i, { cpu: e.target.value })} /></label>}
                {step.fault === 'packet_corrupt' && <label className="text-zinc-500 w-20">Corrupt %
                  <input type="number" className={field} value={step.corrupt} onChange={e => setStep(s, i, { corrupt: e.target.value })} /></label>}
                {step.fault === 'packet_duplicate' && <label className="text-zinc-500 w-20">Duplicate %
                  <input type="number" className={field} value={step.duplicate} onChange={e => setStep(s, i, { duplicate: e.target.value })} /></label>}
                {step.fault === 'bandwidth_limit' && <label className="text-zinc-500 w-24">Rate
                  <input aria-label={`Stage ${s + 1} step ${i + 1} rate`} className={field} value={step.rate} placeholder="1mbps"
                    onChange={e => setStep(s, i, { rate: e.target.value })} /></label>}
                {step.fault === 'memory_stress' && <label className="text-zinc-500 w-24">Memory
                  <input aria-label={`Stage ${s + 1} step ${i + 1} memory`} className={field} value={step.memory} placeholder="256Mi"
                    onChange={e => setStep(s, i, { memory: e.target.value })} /></label>}
                {step.fault === 'network_partition' && <>
                  <label className="text-zinc-500 w-44">Cut off from
                    <input aria-label={`Stage ${s + 1} step ${i + 1} partition target`} list="batch-targets" className={field}
                      value={step.partner} placeholder="another service" onChange={e => setStep(s, i, { partner: e.target.value })} /></label>
                  <label className="text-zinc-500 w-28">Direction
                    <select aria-label={`Stage ${s + 1} step ${i + 1} direction`} className={field} value={step.direction || 'both'}
                      onChange={e => setStep(s, i, { direction: e.target.value as Step['direction'] })}>
                      <option value="both">both ways</option><option value="to">to it</option><option value="from">from it</option>
                    </select></label>
                </>}
                {step.fault === 'container_kill' && (() => {
                  const known = targets.find(t => t.name === step.target.trim() && t.namespace === step.namespace.trim())?.containers;
                  return <label className="text-zinc-500 w-48">Containers
                    <input aria-label={`Stage ${s + 1} step ${i + 1} containers`} className={field} value={step.containers}
                      placeholder={known?.length ? known.join(', ') : 'server, sidecar'}
                      onChange={e => setStep(s, i, { containers: e.target.value })} />
                    {known && <span className="block text-[10px] text-zinc-600">has: {known.join(', ') || 'none listed'}</span>}
                  </label>;
                })()}
                {stage.steps.length > 1 && (
                  <button type="button" aria-label={`Make stage ${s + 1} step ${i + 1} its own chained stage`}
                    title="Take this fault out of the parallel stage, as the next chained stage"
                    className="ml-auto pb-1.5 text-zinc-500 hover:text-cyan-300" onClick={() => splitOut({ stage: s, step: i }, s + 1)}>
                    <SplitSquareVertical className="w-3.5 h-3.5" />
                  </button>
                )}
                <button type="button" aria-label={`Remove stage ${s + 1} step ${i + 1}`}
                  className={`${stage.steps.length > 1 ? '' : 'ml-auto '}pb-1.5 text-zinc-500 hover:text-rose-300`}
                  onClick={() => removeStep(s, i)}><X className="w-3.5 h-3.5" /></button>
              </div>
            ))}
            {stage.steps.length < maxParallel && (
              <button type="button" className="mt-2 inline-flex items-center gap-1 text-cyan-300"
                onClick={() => edit(all => all.map((st, si) => si === s ? { ...st, steps: [...st.steps, newStep({ namespace: st.steps[0]?.namespace })] } : st))}>
                <Plus className="w-3 h-3" /> Add parallel fault
              </button>
            )}
          </li>
        )])}
        {newStageZone(stages.length)}
      </ol>
      <button type="button" className="inline-flex items-center gap-1 text-cyan-300"
        onClick={() => edit(all => [...all, { id: newId(), steps: [newStep()] }])}>
        <Plus className="w-3 h-3" /> Add chained fault
      </button>

      <div className="flex flex-wrap items-center gap-2 border-t border-industrial-800 pt-3">
        <button type="button" className="inline-flex items-center gap-1 px-3 py-1.5 rounded border border-cyan-800 text-cyan-300 disabled:opacity-40"
          disabled={check.isPending} onClick={() => check.mutate()}>
          <ShieldCheck className="w-3.5 h-3.5" /> {check.isPending ? 'Checking…' : 'Check'}
        </button>
        <button type="button" className="inline-flex items-center gap-1 px-3 py-1.5 rounded bg-emerald-800 text-white disabled:opacity-40"
          disabled={!current || send.isPending} onClick={() => send.mutate()}
          title={current ? 'Counts as your script approval. Arm is a separate step.' : 'Check the batch first; any edit needs a new Check.'}>
          <Send className="w-3.5 h-3.5" /> Send to queue
        </button>
        <button type="button" className="inline-flex items-center gap-1 px-3 py-1.5 rounded border border-purple-800 text-purple-300 disabled:opacity-40"
          disabled={!current || saveTemplate.isPending} onClick={() => setFilingOpen(open => !open)}
          title={current ? 'Save this batch as a Catalog template. Nothing is queued.' : 'Only a batch that passed Check can be saved.'}>
          <BookmarkPlus className="w-3.5 h-3.5" /> Save to catalog
        </button>
        <span className="ml-auto flex gap-2">
          <button type="button" className="inline-flex items-center gap-1 px-2 py-1.5 rounded border border-industrial-700 text-zinc-300"
            onClick={download} title="Download this draft as JSON, with its Catalog filing">
            <Download className="w-3.5 h-3.5" /> Export JSON
          </button>
          <button type="button" className="inline-flex items-center gap-1 px-2 py-1.5 rounded border border-industrial-700 text-zinc-300"
            onClick={() => fileInput.current?.click()} title="Replace this draft with a JSON file: an export, a template or a batch">
            <Upload className="w-3.5 h-3.5" /> Import JSON
          </button>
          <input ref={fileInput} type="file" accept=".json,application/json" className="hidden" aria-label="Import draft file"
            onChange={e => { const file = e.target.files?.[0]; e.target.value = ''; if (file) void readImport(file); }} />
        </span>
        {report && <span role="status" className={report.valid ? 'text-emerald-400' : 'text-rose-400'}>
          {report.valid
            ? `${report.checks.filter(c => c.status === 'pass').length} checks passed · ${report.content_id!.slice(0, 8)}${checked !== json ? ' · edited since Check' : ''}`
            : `${report.checks.filter(c => c.status === 'fail').length} problem(s)`}
        </span>}
      </div>
      {filingOpen && current && (
        <div className="rounded border border-purple-900 p-3 grid md:grid-cols-3 gap-3" data-testid="catalog-filing">
          <label className="text-zinc-500">Architecture
            <select aria-label="Template architecture" className={field} value={filing.architecture}
              onChange={e => setFiling({ ...filing, architecture: e.target.value })}>
              {ARCHITECTURES.map(a => <option key={a} value={a}>{a.replace(/_/g, ' ')}</option>)}
            </select>
          </label>
          <label className="text-zinc-500 md:col-span-2">Tags (comma separated)
            <input aria-label="Template tags" className={field} placeholder="cpu, load, autoscaling"
              defaultValue={filing.tags.join(', ')} onBlur={e => setFiling({ ...filing, tags: tagList(e.target.value) })} />
          </label>
          <label className="text-zinc-500 md:col-span-3">Hypothesis: what should still hold while it runs
            <input aria-label="Template hypothesis" className={field} maxLength={300} value={filing.hypothesis}
              placeholder="checkout keeps answering and recovers within 60s" onChange={e => setFiling({ ...filing, hypothesis: e.target.value })} />
          </label>
          <div className="md:col-span-3 flex gap-2">
            <button type="button" className="px-3 py-1.5 rounded bg-purple-700 text-white disabled:opacity-40"
              disabled={saveTemplate.isPending} onClick={() => saveTemplate.mutate()}>Save template</button>
            <button type="button" className="px-3 py-1.5 rounded border border-industrial-700 text-zinc-400" onClick={() => setFilingOpen(false)}>Cancel</button>
            <span className="self-center text-zinc-500">A template with the same name is replaced. Nothing is queued.</span>
          </div>
        </div>
      )}
      <ConfirmDialog open={!!imported} title="Replace the Run draft" requireArm={false} confirmLabel="Replace"
        description={`The Run builder already has a draft. Importing ${imported?.name ?? ''} replaces it.`}
        onCancel={() => setImported(null)} onConfirm={() => { if (imported) applyDraft(imported); setImported(null); }} />
      {error && <p role="alert" className="text-rose-400">{error}</p>}
      {message && <p role="status" className="text-emerald-300">{message}</p>}

      {report && failures.length > 0 && (
        <ul aria-label="Check results" className="space-y-1">
          {failures.map((c, i) => {
            const target = fixable(c);
            return (
              <li key={i} className={c.status === 'fail' ? 'text-rose-300' : 'text-amber-300'}>
                <span className="font-semibold">{c.status === 'fail' ? 'FAIL' : 'WARN'}</span> {c.where} · {c.check}: {c.detail}
                {target && <button type="button" className="ml-2 underline text-cyan-300"
                  onClick={() => { setWantTargets(true); setSetup(target); }}>Set up {target}</button>}
              </li>
            );
          })}
        </ul>
      )}
      {setupRow && (
        <div className="rounded border border-cyan-900 p-3 space-y-2" data-testid="builder-target-setup">
          <div className="flex items-center gap-2 text-zinc-300">
            Set up {setupRow.namespace}/{setupRow.name}, then Check again.
            <button type="button" aria-label="Close setup" className="ml-auto text-zinc-500" onClick={() => setSetup(null)}><X className="w-3.5 h-3.5" /></button>
          </div>
          {inventory.isFetching ? <p className="text-zinc-500">Loading targets…</p>
            : setupRow.row ? <TargetSetup key={setup} profile={profile} namespace={setupRow.namespace} target={setupRow.row}
                open savedNote="Saved. Press Check again to use it." />
            : <p className="text-amber-300">This target is not in the profile's inventory. Check the name and namespace.</p>}
        </div>
      )}
      {report && report.plan.length > 0 && (
        <table className="w-full font-mono text-[11px]" aria-label="Plan">
          <thead><tr className="text-zinc-500 text-left"><th>Stage</th><th>Starts</th><th>Target</th><th>Fault</th><th>Kind</th><th>Duration</th></tr></thead>
          <tbody>{report.plan.flatMap(stage => stage.steps.map((step, i) => (
            <tr key={`${stage.stage}-${i}`} className="text-zinc-300">
              <td>{stage.stage}{stage.mode === 'parallel' ? String.fromCharCode(97 + i) : ''}</td>
              <td>+{stage.starts_at_seconds}s</td><td>{step.target}</td><td>{step.fault}</td>
              <td>{step.kind}{step.kill_plan && <span className="block text-zinc-500">{step.kill_plan}</span>}</td>
              <td>{step.duration_seconds != null ? `${step.duration_seconds}s` : '—'}</td>
            </tr>)))}
          </tbody>
          {report.estimated_seconds != null && <tfoot><tr><td colSpan={6} className="text-zinc-500">Total about {report.estimated_seconds}s</td></tr></tfoot>}
        </table>
      )}
      </>}
    </section>
  );
}
