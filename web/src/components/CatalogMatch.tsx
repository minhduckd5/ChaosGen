import { Link } from 'react-router-dom';
import { BookCheck } from 'lucide-react';
import type { CatalogLookup, CatalogRef } from '../lib/hostFaults';
import { outcomeTextStatus, resilienceStatus } from '../lib/status';
import { StatusIndicator } from './StatusIndicator';

const RELATION: Record<NonNullable<CatalogRef['relation']>, string> = {
  covers_part: 'covers part of this incident, so it would test less than happened',
  has_extra_faults: 'adds a fault this incident did not have, so it would widen the blast radius',
  shares_signals: 'shares some of these signals',
  other_environment: 'has these signals on another environment',
  targets_on_another_profile: 'has these signals, but its targets are filled for another profile',
};

const entryLink = (r: CatalogRef) => <Link className="underline" to={`/catalog?q=${encodeURIComponent(r.name)}`}>{r.name}</Link>;
const result = (r: CatalogRef) => r.expectation_verdict && <span className="inline-flex items-center gap-1" title="The run that made it KNOWN">
  <StatusIndicator variant="compact" status={resilienceStatus(r.resilience)} />
  <StatusIndicator variant="compact" status={outcomeTextStatus(r.expectation_verdict)} /></span>;

/** Known or new, from the Catalog lookup before generation. Partly matching entries are listed, never joined or reused. */
export function CatalogMatch({ lookup, compact = false }: { lookup?: CatalogLookup; compact?: boolean }) {
  if (!lookup || !lookup.signals.length) return null;
  const known = lookup.state === 'known' && lookup.match;
  return <div className="space-y-1 text-xs" data-testid="catalog-match" data-state={lookup.state}>
    <p className="flex flex-wrap items-center gap-1.5">
      {known
        ? <span className="inline-flex items-center gap-1 rounded border border-industrial-600 bg-industrial-950 px-1.5 text-[10px] uppercase tracking-wider text-zinc-200"
            title="A KNOWN Catalog entry was judged on exactly these signals: it is reused instead of a new experiment.">
            <BookCheck className="h-3 w-3" aria-hidden />known</span>
        : <span className="rounded border border-dashed border-industrial-700 px-1.5 text-[10px] uppercase tracking-wider text-zinc-400"
            title="No KNOWN Catalog entry has exactly these signals.">new</span>}
      {known
        ? <span className="text-zinc-300">Available in knowledge base: {entryLink(lookup.match!)} {lookup.match!.kind}.
            {!compact && ' Open it in the Catalog to fill the Run builder; it runs at its tested dose.'}</span>
        : <span className="text-zinc-400">No KNOWN entry has exactly these signals.</span>}
      {known && result(lookup.match!)}
    </p>
    {!!lookup.others.length && <p className="text-zinc-400">Also KNOWN for these signals: {lookup.others.map((r, i) =>
      <span key={r.name}>{i ? ', ' : ''}{entryLink(r)}</span>)}.</p>}
    {!!lookup.described.length && <p className="text-zinc-400" data-testid="catalog-described">Saved, not yet run (DESCRIBED): {lookup.described.map((r, i) =>
      <span key={r.name}>{i ? ', ' : ''}{entryLink(r)}</span>)}. Use it instead of a new draft?</p>}
    {!compact && !!lookup.related.length && <ul className="text-zinc-400" data-testid="catalog-related">
      {lookup.related.map(r => <li key={r.name}>Related: {entryLink(r)} {r.relation ? RELATION[r.relation] : ''}.</li>)}</ul>}
  </div>;
}
