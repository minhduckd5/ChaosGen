import { useState, type ReactNode } from 'react';
import { ArrowDown, ArrowUp, BookmarkPlus, Download, GripVertical, Plus, ShieldCheck, Send, SplitSquareVertical, Upload, X } from 'lucide-react';
import { ARCHITECTURES, tagList, type Filing } from '../lib/runDraft';

/** The Run builder's stage list for every environment: stages run one after another, the faults inside a stage together.
 *  An environment supplies only its step fields (renderFields) and a blank step (newStep). */
export type EditorStage<S extends { id: number }> = { id: number; steps: S[] };

type Drag = { kind: 'stage'; stage: number } | { kind: 'step'; stage: number; step: number };

function move<T>(items: T[], from: number, to: number): T[] {
  const copy = [...items];
  const [item] = copy.splice(from, 1);
  copy.splice(to, 0, item);
  return copy;
}

export function StageEditor<S extends { id: number }>({ stages, edit, maxParallel, newStep, newStageId, renderFields, onError }: {
  stages: EditorStage<S>[];
  edit: (update: (stages: EditorStage<S>[]) => EditorStage<S>[]) => void;
  maxParallel: number;
  /** A blank step for this stage (its first step's namespace, unit, …), or for a new stage when stage is undefined. */
  newStep: (stage?: EditorStage<S>) => S;
  newStageId: () => number;
  renderFields: (step: S, stage: number, index: number) => ReactNode;
  onError: (message: string | null) => void;
}) {
  const [drag, setDrag] = useState<Drag | null>(null);

  function drop(toStage: number, toStep?: number) {
    if (!drag) return;
    setDrag(null);
    if (drag.kind === 'stage') return edit(all => move(all, drag.stage, toStage));
    if (drag.stage !== toStage && stages[toStage].steps.length >= maxParallel) {
      onError(`A stage holds at most ${maxParallel} faults (Settings, Batches).`);
      return;
    }
    onError(null);
    edit(all => {
      const copy = all.map(stage => ({ ...stage, steps: [...stage.steps] }));
      const [step] = copy[drag.stage].steps.splice(drag.step, 1);
      copy[toStage].steps.splice(toStep ?? copy[toStage].steps.length, 0, step);
      return copy.filter(stage => stage.steps.length > 0);
    });
  }
  /** Take a step out of its stage into a new chained stage placed before stage ``at`` (stages.length: at the end). */
  function splitOut(from: { stage: number; step: number }, at: number) {
    onError(null);
    edit(all => {
      const copy = all.map(stage => ({ ...stage, steps: [...stage.steps] }));
      const [step] = copy[from.stage].steps.splice(from.step, 1);
      copy.splice(at, 0, { id: newStageId(), steps: [step] });
      return copy.filter(stage => stage.steps.length > 0);
    });
  }
  const removeStep = (s: number, i: number) =>
    edit(all => all.map((stage, si) => si !== s ? stage : { ...stage, steps: stage.steps.filter((_, ii) => ii !== i) })
      .filter(stage => stage.steps.length > 0));
  const stepDrag = drag?.kind === 'step';
  const newStageZone = (at: number) => stepDrag && (
    <li key={`zone-${at}`} data-testid={`new-stage-zone-${at}`} aria-label={`Drop here for a new chained stage ${at + 1}`}
      className="rounded border border-dashed border-cyan-700 px-2 py-1 text-center text-[11px] text-cyan-300"
      onDragOver={e => e.preventDefault()}
      onDrop={e => { e.preventDefault(); e.stopPropagation(); if (drag?.kind === 'step') { setDrag(null); splitOut(drag, at); } }}>
      Drop here: new chained stage
    </li>
  );

  return <>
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
              {renderFields(step, s, i)}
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
              onClick={() => edit(all => all.map((st, si) => si === s ? { ...st, steps: [...st.steps, newStep(st)] } : st))}>
              <Plus className="w-3 h-3" /> Add parallel fault
            </button>
          )}
        </li>
      )])}
      {newStageZone(stages.length)}
    </ol>
    <button type="button" className="inline-flex items-center gap-1 text-cyan-300"
      onClick={() => edit(all => [...all, { id: newStageId(), steps: [newStep()] }])}>
      <Plus className="w-3 h-3" /> Add chained fault
    </button>
  </>;
}

export type CheckFinding = { level: 'fail' | 'warn'; where: string; check: string; detail: string; extra?: ReactNode };

/** Check, then send exactly what passed: the same bar, results and plan table for every environment. */
export function CheckSendBar({ checking, canCheck = true, onCheck, canSend, sending, onSend, sendTitle, status, extra }: {
  checking: boolean; canCheck?: boolean; onCheck: () => void; canSend: boolean; sending: boolean; onSend: () => void;
  sendTitle: string; status?: { valid: boolean; text: string } | null; extra?: ReactNode;
}) {
  return <div className="flex flex-wrap items-center gap-2 border-t border-industrial-800 pt-3">
    <button type="button" className="inline-flex items-center gap-1 px-3 py-1.5 rounded border border-cyan-800 text-cyan-300 disabled:opacity-40"
      disabled={checking || !canCheck} onClick={onCheck}>
      <ShieldCheck className="w-3.5 h-3.5" /> {checking ? 'Checking…' : 'Check'}
    </button>
    <button type="button" className="inline-flex items-center gap-1 px-3 py-1.5 rounded bg-emerald-800 text-white disabled:opacity-40"
      disabled={!canSend || sending} onClick={onSend} title={sendTitle}>
      <Send className="w-3.5 h-3.5" /> Send to queue
    </button>
    {extra}
    {status && <span role="status" className={status.valid ? 'text-emerald-400' : 'text-rose-400'}>{status.text}</span>}
  </div>;
}

/** Save to catalog, Export and Import; an environment that cannot do them yet passes unavailable and keeps the buttons. */
export function DraftExtras({ unavailable, filesUnavailable = unavailable, canSave = false, onSave, onExport, onImport }: {
  unavailable?: string; filesUnavailable?: string; canSave?: boolean; onSave?: () => void; onExport?: () => void; onImport?: () => void;
}) {
  return <>
    <button type="button" className="inline-flex items-center gap-1 px-3 py-1.5 rounded border border-purple-800 text-purple-300 disabled:opacity-40"
      disabled={!!unavailable || !canSave} onClick={onSave}
      title={unavailable ?? (canSave ? 'Save this batch to the Catalog. Nothing is queued.' : 'Only a batch that passed Check can be saved.')}>
      <BookmarkPlus className="w-3.5 h-3.5" /> Save to catalog
    </button>
    <span className="ml-auto flex gap-2">
      <button type="button" className="inline-flex items-center gap-1 px-2 py-1.5 rounded border border-industrial-700 text-zinc-300 disabled:opacity-40"
        disabled={!!filesUnavailable} onClick={onExport} title={filesUnavailable ?? 'Download this draft as JSON, with its Catalog filing'}>
        <Download className="w-3.5 h-3.5" /> Export JSON
      </button>
      <button type="button" className="inline-flex items-center gap-1 px-2 py-1.5 rounded border border-industrial-700 text-zinc-300 disabled:opacity-40"
        disabled={!!filesUnavailable} onClick={onImport} title={filesUnavailable ?? 'Replace this draft with a JSON file: an export, a template or a batch'}>
        <Upload className="w-3.5 h-3.5" /> Import JSON
      </button>
    </span>
  </>;
}

export function CheckFindings({ findings }: { findings: CheckFinding[] }) {
  if (!findings.length) return null;
  return <ul aria-label="Check results" className="space-y-1">
    {findings.map((c, i) => <li key={i} className={c.level === 'fail' ? 'text-rose-300' : 'text-amber-300'}>
      <span className="font-semibold">{c.level === 'fail' ? 'FAIL' : 'WARN'}</span> {c.where} · {c.check}: {c.detail}{c.extra}
    </li>)}
  </ul>;
}

export function PlanTable({ headers, rows, foot }: { headers: string[]; rows: { key: string; cells: ReactNode[] }[]; foot?: string | null }) {
  if (!rows.length) return null;
  return <table className="w-full font-mono text-[11px]" aria-label="Plan">
    <thead><tr className="text-zinc-500 text-left">{headers.map(h => <th key={h}>{h}</th>)}</tr></thead>
    <tbody>{rows.map(row => <tr key={row.key} className="text-zinc-300">{row.cells.map((cell, i) => <td key={i}>{cell}</td>)}</tr>)}</tbody>
    {foot && <tfoot><tr><td colSpan={headers.length} className="text-zinc-500">{foot}</td></tr></tfoot>}
  </table>;
}

const FILING_FIELD = 'mt-1 w-full rounded border border-industrial-700 bg-industrial-950 px-2 py-1 text-zinc-200';

/** How a batch is filed in the Catalog (architecture, tags, hypothesis), for every environment. Nothing here changes what
 *  the batch injects; saving never queues it. */
export function FilingPanel({ filing, onChange, saving, onSave, onSaveTemplate, onCancel }: {
  filing: Filing; onChange: (filing: Filing) => void; saving: boolean; onSave: () => void;
  /** save the same configuration without its targets, as a Catalog template */
  onSaveTemplate?: () => void; onCancel: () => void;
}) {
  return <div className="rounded border border-purple-900 p-3 grid md:grid-cols-3 gap-3" data-testid="catalog-filing">
    <label className="text-zinc-500">Architecture
      <select aria-label="Template architecture" className={FILING_FIELD} value={filing.architecture}
        onChange={e => onChange({ ...filing, architecture: e.target.value })}>
        {ARCHITECTURES.map(a => <option key={a} value={a}>{a.replace(/_/g, ' ')}</option>)}
      </select>
    </label>
    <label className="text-zinc-500 md:col-span-2">Tags (comma separated)
      <input aria-label="Template tags" className={FILING_FIELD} placeholder="cpu, load, autoscaling"
        defaultValue={filing.tags.join(', ')} onBlur={e => onChange({ ...filing, tags: tagList(e.target.value) })} />
    </label>
    <label className="text-zinc-500 md:col-span-3">Hypothesis: what should still hold while it runs
      <input aria-label="Template hypothesis" className={FILING_FIELD} maxLength={300} value={filing.hypothesis}
        placeholder="checkout keeps answering and recovers within 60s" onChange={e => onChange({ ...filing, hypothesis: e.target.value })} />
    </label>
    <div className="md:col-span-3 flex gap-2">
      <button type="button" className="px-3 py-1.5 rounded bg-purple-700 text-white disabled:opacity-40"
        disabled={saving} onClick={onSave} title="With its targets, for this profile">Save batch</button>
      {onSaveTemplate && <button type="button" className="px-3 py-1.5 rounded border border-purple-700 text-purple-200 disabled:opacity-40"
        disabled={saving} onClick={onSaveTemplate} title="The same faults, doses and stages without targets; filled again when it is loaded">
        Save as template</button>}
      <button type="button" className="px-3 py-1.5 rounded border border-industrial-700 text-zinc-400" onClick={onCancel}>Cancel</button>
      <span className="self-center text-zinc-500">An entry with the same name is replaced. Nothing is queued.</span>
    </div>
  </div>;
}

/** A draft loaded from a template has steps that share a target slot: choose each slot's target once, for every step
 *  that uses it. Each step can still be edited on its own below. */
export function FillTargets({ slots, uses, render }: {
  slots: string[]; uses: (slot: string) => number; render: (slot: string) => ReactNode;
}) {
  if (!slots.length) return null;
  return <div className="rounded border border-cyan-900 p-3 space-y-2" data-testid="fill-targets">
    <p className="text-cyan-300">Fill targets: this draft came from a template, which keeps the faults and leaves the targets
      to you. Each choice fills every step that uses that target.</p>
    <div className="grid md:grid-cols-3 gap-3">
      {slots.map(slot => <label key={slot} className="text-zinc-500">Target {slot}
        <span className="text-zinc-600"> · {uses(slot)} step{uses(slot) === 1 ? '' : 's'}</span>{render(slot)}</label>)}
    </div>
  </div>;
}
