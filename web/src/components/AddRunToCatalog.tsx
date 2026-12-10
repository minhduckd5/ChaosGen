import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { BookCheck, BookmarkPlus } from 'lucide-react';
import { api } from '../lib/api';

/** Only a run that gave an answer can make a Catalog entry KNOWN (chaosgen/evaluation/catalog_knowledge.py). */
export const ANSWERED = ['PASS', 'FAIL', 'PARTIAL'];
export const isAnswered = (outcome: string | null | undefined) => ANSWERED.includes(String(outcome ?? '').toUpperCase());

/** Where the checks and users disagree, the residual risk must be written (catalog_knowledge.needs_reason). */
export function reasonNeeded(outcome: string | null | undefined, resilience: string | null | undefined): string | null {
  const o = String(outcome ?? '').toUpperCase();
  if (o === 'PARTIAL') return 'some checks failed';
  if (o === 'PASS' && (resilience === 'recovered' || resilience === 'collapsed')) return `every check passed, but users were affected (${resilience})`;
  return null;
}

const FIELD = 'w-full bg-industrial-950 border border-industrial-800 px-2 py-1 rounded text-zinc-200 text-xs focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-500 mt-0.5';
const BUTTON = 'flex items-center gap-1.5 px-3 py-1.5 border border-industrial-700 rounded text-zinc-300 focus-visible:ring-2 focus-visible:ring-cyan-500';

/** On a finished run that gave an answer, the operator confirms what it means for the Catalog:
 *  - Mark KNOWN: the entry the run was filled from (sourceEntry), and a batch's source template, become KNOWN.
 *  - Add to Catalog: the experiment as approved becomes a new KNOWN template.
 *  When the Catalog already holds this experiment (a twin, e.g. a DESCRIBED entry saved from an earlier proposal), Mark
 *  KNOWN is offered on that entry instead, and a separate entry needs an explicit tick.
 *  Both keep the signature, both verdict axes and the origin. A run with no answer gets the reason instead. */
export function AddRunToCatalog({ environment, runId, outcome, defaultName, sourceEntry, resilience }:
  { environment: 'kubernetes' | 'host'; runId: string; outcome: string | null | undefined; defaultName: string;
    sourceEntry?: string | null; resilience?: string | null }) {
  const client = useQueryClient();
  const [mode, setMode] = useState<'mark' | 'add' | null>(null);
  const [name, setName] = useState(defaultName);
  const [risk, setRisk] = useState('');
  const [separate, setSeparate] = useState(false);
  const twinsQuery = useQuery({ queryKey: ['catalog-twins', environment, runId], enabled: isAnswered(outcome),
    queryFn: () => api.catalogTwins(environment, runId) });
  const twins = twinsQuery.data?.twins ?? [];
  const twinTarget = twins.find(t => t.state === 'DESCRIBED')?.name;
  const target = sourceEntry ?? twinTarget;
  const refresh = () => ['templates', 'batch-templates', 'catalog-runs'].forEach(key => client.invalidateQueries({ queryKey: [key] }));
  const add = useMutation({
    mutationFn: () => api.addRunToCatalog({ environment, run_id: runId, name: name.trim() || undefined,
      residual_risk: risk.trim() || undefined, ...(twins.length ? { separate: true } : {}) }),
    onSuccess: () => { setMode(null); refresh(); },
  });
  const mark = useMutation({
    mutationFn: () => api.markRunKnown({ environment, run_id: runId, residual_risk: risk.trim() || undefined,
      ...(target && target !== sourceEntry ? { name: target } : {}) }),
    onSuccess: () => { setMode(null); refresh(); },
  });
  if (!isAnswered(outcome)) {
    return <p className="text-xs text-zinc-500" data-testid="add-run-to-catalog-refused">
      This run ended {String(outcome ?? 'without an outcome').toUpperCase()}: it gave no answer, so it cannot make a Catalog
      entry KNOWN. Repeat it first.</p>;
  }
  if (mark.isSuccess) {
    return <p role="status" className="text-xs text-survived" data-testid="mark-known-done">
      {mark.data.marked.join(' and ')} {mark.data.marked.length > 1 ? 'are' : 'is'} KNOWN now, with this run's result, and
      available in the knowledge base. Later runs are listed in the run history.</p>;
  }
  if (add.isSuccess) {
    return <p role="status" className="text-xs text-survived" data-testid="add-run-to-catalog-done">
      Added {add.data.name} to the Catalog as KNOWN, with this run's result. Later runs filled from it are listed there.</p>;
  }
  const busy = add.isPending || mark.isPending;
  const required = reasonNeeded(outcome, resilience);
  const missing = !!required && !risk.trim();
  const unconfirmed = mode === 'add' && twins.length > 0 && !separate;
  const failed = (mode === 'mark' ? mark.error : add.error) as Error | null;
  return <div className="text-xs space-y-2" data-testid="add-run-to-catalog">
    {twins.length > 0 && <p className="text-zinc-300" data-testid="catalog-twins">
      The Catalog already holds this experiment as {twins.map((t, i) => <span key={t.name}>{i > 0 && ', '}
        <span className="font-semibold">{t.name}</span> ({t.state})</span>)}.
      {twinTarget && !sourceEntry && <> Mark it KNOWN with this run rather than adding a duplicate.</>}</p>}
    {!mode && <div className="flex flex-wrap gap-2">
      {target && <button type="button" onClick={() => setMode('mark')} className={BUTTON}
        title={`Confirm that this answered run makes ${target} KNOWN in the knowledge base`}>
        <BookCheck className="w-3.5 h-3.5" /> Mark {target} KNOWN</button>}
      <button type="button" onClick={() => setMode('add')} className={BUTTON}
        title="Save this experiment to the Catalog as a new KNOWN template, with the anomalies it answers, both verdict axes and who approved it">
        <BookmarkPlus className="w-3.5 h-3.5" /> Add to Catalog</button>
    </div>}
    {mode && <div className="rounded border border-industrial-800 p-3 space-y-2 max-w-md">
      {mode === 'mark'
        ? <p className="text-zinc-300">{target === sourceEntry
            ? <>This run was filled from <span className="font-semibold">{target}</span>.</>
            : <>This run holds the same experiment as <span className="font-semibold">{target}</span> (its targets may differ).</>}
          {' '}Marking it KNOWN records this run's result on that entry; a batch's source template becomes KNOWN with it.</p>
        : <label className="block text-zinc-500">Name in the Catalog
          <input aria-label="Catalog name" value={name} maxLength={60} onChange={e => setName(e.target.value)} className={FIELD} /></label>}
      <label className="block text-zinc-500">{required
          ? <>Residual risk (required): {required}. Write what you accept, and why.</>
          : <>Residual risk (optional): what this run leaves open</>}
        <textarea aria-label="Residual risk" aria-required={!!required} value={risk} maxLength={500} rows={2}
          onChange={e => setRisk(e.target.value)} className={FIELD} /></label>
      {mode === 'add' && twins.length > 0 && <label className="flex items-start gap-2 text-zinc-300">
        <input type="checkbox" checked={separate} onChange={e => setSeparate(e.target.checked)}
          className="mt-0.5 focus-visible:ring-2 focus-visible:ring-cyan-500" />
        Save it as a separate entry anyway: the Catalog will hold this experiment twice.</label>}
      <p className="text-zinc-500">Known describes the experiment, not the system: a later run that collapses stays listed in its history.</p>
      {failed && <p role="alert" className="text-collapsed">{failed.message}</p>}
      <div className="flex gap-2">
        <button type="button" disabled={busy || missing || unconfirmed}
          title={missing ? 'Write the residual risk first' : unconfirmed ? 'Tick "separate entry" first, or mark the existing entry KNOWN' : undefined} onClick={() => (mode === 'mark' ? mark : add).mutate()}
          className="px-3 py-1.5 rounded bg-cyan-700 hover:bg-cyan-600 text-white disabled:opacity-60 focus-visible:ring-2 focus-visible:ring-cyan-500">
          {mode === 'mark' ? 'Mark KNOWN' : 'Add'}</button>
        <button type="button" onClick={() => setMode(null)}
          className="px-3 py-1.5 border border-industrial-700 rounded text-zinc-300 focus-visible:ring-2 focus-visible:ring-cyan-500">Cancel</button>
      </div>
    </div>}
  </div>;
}
