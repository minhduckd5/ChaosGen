import React, { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { CheckCircle2, Cpu as CpuIcon, X as XIcon, Filter, Layers, Network as NetworkIcon, RotateCcw, Skull, Tag, Timer } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { api } from '../lib/api';
import { QueryFeedback } from '../components/QueryFeedback';
import { ConfirmDialog } from '../components/ConfirmDialog';
import type { CatalogBatch, CatalogTemplate } from '../types';
import { appendDraft, draftFromBatch, draftStageCount, type Draft } from '../lib/runDraft';
import { listPrimaryConnectOptions, resolvePrimaryInfraId, type SettingsDoc } from '../lib/primaryConnect';
import { summarizeFault, summarizeHostFault, type FaultFamily, type FaultSummary } from '../lib/faultSummary';
import { envOfInfraId } from '../lib/environments';
import { appendToBuilder, hostStageCount } from '../components/HostScenarioBuilder';
import type { HostTelemetry } from '../components/ProfileTelemetryForm';
import { hostRequestFromCatalogTemplate, kubernetesDraftFromTemplate } from '../lib/templates';

/** The Catalog has two kinds: a template keeps the whole fault configuration without its targets, a batch is the same
 *  with every target filled for one profile. Both are filtered, sorted and shown alike. */
type Item = { kind: 'template'; t: CatalogTemplate } | { kind: 'batch'; t: CatalogBatch };
type Kind = 'all' | Item['kind'];

const itemFaults = (item: Item): string[] => [...new Set(item.kind === 'template'
  ? item.t.stages.flatMap(stage => stage.steps.flatMap(step => step.faults ? step.faults.map(f => String(f.fault_type ?? '')) : [String(step.fault ?? '')]))
  : item.t.environment === 'host' ? item.t.batch.stages.flatMap(stage => stage.steps.map(step => step.fault))
    : item.t.batch.stages.flatMap(stage => stage.steps.map(step => String(step.faults[0]?.fault_type ?? ''))))].filter(Boolean);
const itemText = (item: Item) => [item.t.name, item.t.description || '', item.t.hypothesis || ''].join(' ').toLowerCase();
const itemArch = (item: Item) => item.t.architecture || 'unknown';
const SELECT = 'bg-industrial-950 border border-industrial-700 text-zinc-200 px-2.5 py-1.5 rounded focus:outline-none focus:border-purple-500';
const FIELD = 'w-full bg-industrial-950 border border-industrial-800 px-2 py-1 rounded text-zinc-200 text-xs focus:outline-none focus:border-purple-500 mt-0.5';

export const CatalogRoute: React.FC = () => {
  const navigate = useNavigate();
  return <CatalogPage onOpenRun={() => navigate('/experiments?tab=run')} />;
};

/** Templates and batches. Each Load into run adds the entry's stages after the Run draft's, where targets are chosen;
 *  the page stays here so several entries can be added. Only Run checks and queues. */
export const CatalogPage: React.FC<{ onOpenRun?: () => void }> = ({ onOpenRun }) => {
  const queryClient = useQueryClient();
  const [selectedKind, setSelectedKind] = useState<Kind>('all');
  const [selectedArch, setSelectedArch] = useState('all');
  const [selectedFault, setSelectedFault] = useState('all');
  const [sortBy, setSortBy] = useState<'name' | 'architecture' | 'fault_type'>('name');
  const [searchQuery, setSearchQuery] = useState('');
  const [feedback, setFeedback] = useState<string | null>(null);

  const templatesQuery = useQuery({ queryKey: ['templates'], queryFn: api.listTemplates });
  const batchesQuery = useQuery({ queryKey: ['batch-templates'], queryFn: api.listBatchTemplates });

  const { data: settingsData } = useQuery({ queryKey: ['settings'], queryFn: api.getSettings });
  const settingsDoc = settingsData?.settings as SettingsDoc | undefined;
  const profiles = listPrimaryConnectOptions(settingsDoc).filter((p) => p.type === 'kubernetes' || p.type === 'host');
  const activeProfile = resolvePrimaryInfraId(settingsDoc);
  const [chosenProfile, setChosenProfile] = useState('');
  const profile = chosenProfile || profiles.find((p) => p.id === activeProfile)?.id || profiles[0]?.id || '';
  const env = envOfInfraId(profile);
  const hostId = env.kind === 'host' ? profile.replace(/^connect-host:/, '') : null;
  const hostTelemetry = hostId ? (settingsDoc as { connect?: { host_profiles?: { profile_id: string; telemetry?: Partial<HostTelemetry> }[] } } | undefined)
    ?.connect?.host_profiles?.find(p => p.profile_id === hostId)?.telemetry : undefined;

  const [added, setAdded] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<Item | null>(null);
  const remove = useMutation({
    mutationFn: (item: Item) => item.kind === 'template' ? api.deleteTemplate(item.t.name) : api.deleteBatchTemplate(item.t.name),
    onSuccess: (_, item) => {
      setDeleting(null);
      setFeedback(`Deleted ${item.t.name} from the Catalog. Queued runs are not changed.`);
      queryClient.invalidateQueries({ queryKey: [item.kind === 'template' ? 'templates' : 'batch-templates'] });
    },
    onError: (err: Error) => { setDeleting(null); setFeedback(`Delete failed: ${err.message}`); },
  });
  const restore = useMutation({
    mutationFn: api.restoreBuiltinTemplates,
    onSuccess: ({ restored }) => {
      setFeedback(restored.length ? `Restored ${restored.length} built-in template(s).` : 'Every built-in template is already in the Catalog.');
      queryClient.invalidateQueries({ queryKey: ['templates'] });
    },
    onError: (err: Error) => setFeedback(`Restore failed: ${err.message}`),
  });

  const profileName = profiles.find(p => p.id === profile)?.profileName || profiles.find(p => p.id === profile)?.label || 'this profile';
  // Settings, Batches: one stage limit for every environment; Check enforces it again
  const maxStages = Number((settingsDoc as { batch?: { max_stages?: number } } | undefined)?.batch?.max_stages ?? 10);
  const tooLong = (count: number) => {
    const have = hostId ? hostStageCount(hostId) : draftStageCount();
    return have + count > maxStages
      ? `The Run draft has ${have} stage(s); adding ${count} makes ${have + count}, over the limit of ${maxStages}. Clear the draft or remove stages first.`
      : null;
  };
  const say = (name: string, at: { first: number; last: number }) => {
    setFeedback(null);
    setAdded(`Added ${name} to the Run builder of ${profileName} as ${at.first === at.last ? `stage ${at.first}` : `stages ${at.first}–${at.last}`}.`);
  };
  /** Add when it fits; otherwise say why, without changing the draft. */
  const addKubernetes = (name: string, draft: Draft) => () => {
    const why = tooLong(draft.stages.length);
    if (why) { setAdded(null); setFeedback(why); return; }
    say(name, appendDraft(draft));
  };
  const addHost = (name: string, ...args: Parameters<typeof appendToBuilder> extends [string, ...infer R] ? R : never) => () => {
    const why = tooLong(args[0].stages.length);
    if (why) { setAdded(null); setFeedback(why); return; }
    say(name, appendToBuilder(hostId!, ...args));
  };

  /** What Load into run does for this item on the chosen profile, or why it cannot. */
  const loader = (item: Item): { load: () => void } | { reason: string } => {
    if (item.kind === 'batch') {
      const b = item.t;
      if (b.environment === 'host') return hostId ? { load: addHost(b.name, b.batch, { description: b.description,
        filing: { architecture: b.architecture || 'unknown', tags: b.tags || [], hypothesis: b.hypothesis || '' } }) }
        : { reason: `Not available for ${env.name} yet: this batch holds Bare Metal faults. Choose a Bare Metal profile.` };
      return hostId ? { reason: `Not available for ${env.name} yet: this batch holds Kubernetes faults.` }
        : { load: addKubernetes(b.name, draftFromBatch(b.batch, { architecture: b.architecture, tags: b.tags, hypothesis: b.hypothesis ?? undefined })) };
    }
    if (!profile) return { reason: 'Add a Connect profile in Settings first.' };
    if (hostId) {
      const host = hostRequestFromCatalogTemplate(item.t, hostTelemetry?.max_fault_seconds);
      return 'reason' in host ? host : { load: addHost(item.t.name, host.request, host) };
    }
    const kube = kubernetesDraftFromTemplate(item.t);
    return 'reason' in kube ? kube : { load: addKubernetes(item.t.name, kube.draft) };
  };

  const items: Item[] = [...(templatesQuery.data?.templates || []).map((t): Item => ({ kind: 'template', t })),
    ...(batchesQuery.data?.templates || []).map((t): Item => ({ kind: 'batch', t }))];
  const architectures = ['all', ...Array.from(new Set(items.map(itemArch))).sort()];
  const faultTypes = ['all', ...Array.from(new Set(items.flatMap(itemFaults))).sort()];
  const query = searchQuery.toLowerCase();
  const sortKey = (item: Item) => (sortBy === 'name' ? item.t.name : sortBy === 'architecture' ? itemArch(item) : itemFaults(item)[0] || '');
  const filtered = items
    .filter((item) => (selectedKind === 'all' || item.kind === selectedKind)
      && (selectedArch === 'all' || itemArch(item) === selectedArch)
      && (selectedFault === 'all' || itemFaults(item).includes(selectedFault))
      && (!query || itemText(item).includes(query) || (item.t.tags || []).some((t) => t.toLowerCase().includes(query))))
    .sort((a, b) => sortKey(a).localeCompare(sortKey(b)) || a.t.name.localeCompare(b.t.name));

  return (
    <div className="p-6 space-y-6 max-w-7xl mx-auto font-mono">
      <div className="bg-industrial-900 border border-industrial-800 rounded-lg p-5 flex flex-col md:flex-row justify-between items-start md:items-center gap-4">
        <div>
          <div className="flex items-center gap-2">
            <Layers className="w-5 h-5 text-purple-400" />
            <h1 className="text-lg font-bold text-zinc-100 tracking-tight">Scenario catalog</h1>
          </div>
          <p className="text-xs text-zinc-400 mt-1 max-w-2xl">
            Templates keep a fault configuration (faults, doses, durations, stages) without targets; batches are the same
            with every target filled for one profile. Neither is proof of resilience: the Run builder fills the targets,
            checks and queues.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3" data-testid="catalog-filters">
          <input type="text" placeholder="Search scenarios or tags..." value={searchQuery} onChange={(e) => setSearchQuery(e.target.value)}
            className="bg-industrial-950 border border-industrial-700 text-xs text-zinc-200 px-3 py-1.5 rounded focus:outline-none focus:border-purple-500 w-52" />
          <div className="flex flex-wrap items-center gap-1.5 text-xs text-zinc-400">
            <Filter className="w-3.5 h-3.5" />
            <select aria-label="Filter kind" value={selectedKind} onChange={(e) => setSelectedKind(e.target.value as Kind)} className={SELECT}>
              <option value="all">ALL</option>
              <option value="template">TEMPLATES</option>
              <option value="batch">BATCHES</option>
            </select>
            <select aria-label="Filter architecture" value={selectedArch} onChange={(e) => setSelectedArch(e.target.value)} className={SELECT}>
              {architectures.map((arch) => <option key={arch} value={arch}>{arch === 'all' ? 'ALL ARCH' : arch.replace(/_/g, ' ').toUpperCase()}</option>)}
            </select>
            <select aria-label="Filter fault type" value={selectedFault} onChange={(e) => setSelectedFault(e.target.value)} className={SELECT}>
              {faultTypes.map((f) => <option key={f} value={f}>{f === 'all' ? 'ALL FAULTS' : f}</option>)}
            </select>
            <select aria-label="Sort catalog" value={sortBy} onChange={(e) => setSortBy(e.target.value as 'name' | 'architecture' | 'fault_type')} className={SELECT}>
              <option value="name">Sort: name</option>
              <option value="architecture">Sort: architecture</option>
              <option value="fault_type">Sort: fault</option>
            </select>
          </div>
        </div>
      </div>

      {feedback && (
        <div role="status" className="p-3 bg-emerald-950/80 border border-emerald-700 text-emerald-300 rounded text-xs flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 text-emerald-400" /><span>{feedback}</span>
        </div>
      )}

      <div className="bg-industrial-900 border border-industrial-800 rounded-lg p-3 flex flex-wrap items-end gap-3 text-xs">
        <label className="text-zinc-500">Load into the Run builder of
          <select aria-label="Target profile" value={profile} onChange={(e) => setChosenProfile(e.target.value)} className={FIELD}>
            {profiles.length === 0 && <option value="">No Connect profile in Settings</option>}
            {profiles.map((p) => <option key={p.id} value={p.id}>
              {p.profileName || p.label} · {envOfInfraId(p.id).name}{p.id === activeProfile ? ' (execution profile)' : ''}</option>)}
          </select>
        </label>
        <p className="text-zinc-400 self-center">Each load adds its stages after the Run draft's; targets are chosen there.</p>
        <button type="button" onClick={() => restore.mutate()} disabled={restore.isPending}
          title="Add back any built-in template that was deleted; saved templates are not touched"
          className="ml-auto flex items-center gap-1.5 px-3 py-1.5 border border-industrial-700 rounded text-zinc-300 disabled:opacity-40">
          <RotateCcw className="w-3.5 h-3.5" /> Restore built-in templates</button>
      </div>

      {added && <div role="status" data-testid="added-notice"
        className="fixed bottom-4 right-4 z-40 max-w-md p-3 bg-emerald-950 border border-emerald-700 text-emerald-300 rounded shadow-lg text-xs flex items-start gap-2">
        <CheckCircle2 className="w-4 h-4 mt-0.5 shrink-0 text-emerald-400" />
        <span>{added} Targets are chosen there; nothing is checked or queued yet.
          {onOpenRun && <button type="button" className="ml-2 underline font-semibold text-emerald-400" onClick={onOpenRun}>Open the Run builder</button>}</span>
        <button type="button" aria-label="Dismiss" className="ml-auto text-emerald-400" onClick={() => setAdded(null)}><XIcon className="w-3.5 h-3.5" /></button>
      </div>}
      <ConfirmDialog open={!!deleting} mode="danger" title={`Delete ${deleting?.kind ?? ''}`} confirmLabel="Delete" requireArm
        armLabel={`I want to delete ${deleting?.t.name ?? ''}.`}
        description={deleting?.kind === 'template' && deleting.t.source === 'builtin'
          ? 'The built-in template is removed from the Catalog. Restore built-in templates brings it back.'
          : 'It is removed from the Catalog. Queued runs are not changed.'}
        confirmDisabled={remove.isPending} onCancel={() => setDeleting(null)} onConfirm={() => deleting && remove.mutate(deleting)} />

      <QueryFeedback label="Templates" query={templatesQuery} />
      <QueryFeedback label="Batches" query={batchesQuery} />
      {templatesQuery.isLoading || batchesQuery.isLoading ? (
        <div className="p-12 text-center text-xs text-zinc-500">Loading the catalog...</div>
      ) : filtered.length === 0 ? (
        <div className="p-12 text-center text-zinc-500 text-xs">Nothing matches the current filters.</div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {filtered.map((item) => {
            const action = loader(item);
            return <CatalogCard key={`${item.kind}:${item.t.name}`} item={item}
              unavailable={'reason' in action ? action.reason : undefined}
              onLoad={() => { if ('load' in action) action.load(); }} onDelete={() => setDeleting(item)} />;
          })}
        </div>
      )}
    </div>
  );
};

const FAMILY: Record<FaultFamily, { icon: typeof Skull; chip: string; name: string }> = {
  process: { icon: Skull, chip: 'border-rose-800 bg-rose-950/40 text-rose-300', name: 'process' },
  resource: { icon: CpuIcon, chip: 'border-amber-800 bg-amber-950/40 text-amber-300', name: 'resource' },
  network: { icon: NetworkIcon, chip: 'border-cyan-800 bg-cyan-950/40 text-cyan-300', name: 'network' },
};

/** One fault on one target (a batch) or on a target slot (a template), the same shape for every environment. */
type TimelineStage = { steps: { target: string; slot: boolean; fault: FaultSummary }[] };

const timelineOf = (item: Item): TimelineStage[] => {
  if (item.kind === 'template') return item.t.stages.map(stage => ({ steps: stage.steps.flatMap(step => step.faults
    ? step.faults.map(fault => ({ target: `target ${step.slot}`, slot: true, fault: summarizeFault(fault) }))
    : [{ target: `target ${step.slot}`, slot: true, fault: summarizeHostFault({ fault: step.fault!, dose: step.dose ?? 0, seconds: step.seconds ?? 0 }) }]) }));
  const t = item.t;
  return t.environment === 'host'
    ? t.batch.stages.map(stage => ({ steps: stage.steps.map(step => ({ target: step.unit, slot: false, fault: summarizeHostFault(step) })) }))
    : t.batch.stages.map(stage => ({ steps: stage.steps.map(step => ({ target: step.target.name, slot: false, fault: summarizeFault(step.faults[0]) })) }));
};

/** Stages top to bottom: chained stages run one after another, faults inside a stage run together. */
const StageTimeline: React.FC<{ stages: TimelineStage[]; gap?: number }> = ({ stages, gap }) => (
  <ol className="mt-3 space-y-0" aria-label="Stages">
    {stages.map((stage, i) => (
      <li key={i} className="relative flex gap-3 pb-3 last:pb-0" data-testid={`template-stage-${i + 1}`}>
        {i < stages.length - 1 && <span aria-hidden className="absolute left-[9px] top-5 bottom-0 w-px bg-industrial-700" />}
        <span className="z-10 mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full border border-industrial-600 bg-industrial-950 text-[10px] font-semibold text-zinc-300">
          {i + 1}</span>
        <div className="min-w-0 flex-1">
          <p className="text-[10px] uppercase tracking-wider text-zinc-500">
            {i === 0 ? 'starts' : `then${gap ? ` (+${gap}s)` : ''}`}{stage.steps.length > 1 ? ` · ${stage.steps.length} together` : ''}</p>
          <ul className="mt-1 space-y-1">
            {stage.steps.map(({ target, slot, fault }, j) => {
              const { icon: Icon, chip, name } = FAMILY[fault.family];
              return <li key={j} className={`flex flex-wrap items-center gap-x-2 gap-y-0.5 rounded border px-2 py-1 text-[11px] ${chip}`}
                title={`${name} fault`}>
                <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden />
                <span className="font-semibold">{fault.label}</span>
                {fault.dose && <span className="opacity-80">{fault.dose}</span>}
                <span className="text-zinc-400">on</span>
                <span className={`rounded px-1.5 ${slot ? 'border border-dashed border-zinc-600 text-zinc-400' : 'bg-industrial-950 text-zinc-200'}`}>{target}</span>
                {fault.duration && <span className="ml-auto inline-flex items-center gap-0.5 text-zinc-400">
                  <Timer className="h-3 w-3" aria-hidden />{fault.duration}</span>}
              </li>;
            })}
          </ul>
        </div>
      </li>
    ))}
  </ol>
);

const BADGE = 'text-[10px] uppercase tracking-wider px-2 py-0.5 rounded border';
const SOURCE: Record<CatalogTemplate['source'], string> = { builtin: 'built-in', saved: 'saved', promoted: 'promoted from a run' };

/** A template or a batch in the Catalog grid: its stages, filing and where it came from. Read-only: targets are chosen
 *  in the Run builder after Load into run. */
const CatalogCard: React.FC<{ item: Item; unavailable?: string; onLoad: () => void; onDelete: () => void }> = ({ item, unavailable, onLoad, onDelete }) => {
  const t = item.t;
  const stages = timelineOf(item);
  const count = item.kind === 'template' ? item.t.stages.length : item.t.batch.stages.length;
  const gap = item.kind === 'template' ? item.t.gap_seconds : item.t.batch.gap_seconds;
  const environment = t.environment === 'host' ? 'bare metal' : 'kubernetes';
  const origin = item.kind === 'template'
    ? `${SOURCE[item.t.source]}${item.t.saved_by ? ` · saved by ${item.t.saved_by}` : ''}`
    : `saved by ${item.t.saved_by}${item.t.environment === 'host' && item.t.source_profile ? ` · from ${item.t.source_profile}` : ''}`;
  return (
    <div className="bg-industrial-900 border border-industrial-800 rounded-lg p-4 flex flex-col justify-between hover:border-industrial-700 transition space-y-3"
      data-testid={`${item.kind}-card-${t.name}`}>
      <div>
        <h3 className="text-sm font-semibold text-zinc-100 break-words">{t.name}</h3>
        <div className="mt-1.5 flex flex-wrap gap-1">
          <span className={`${BADGE} ${item.kind === 'template' ? 'bg-emerald-950 text-emerald-300 border-emerald-800' : 'bg-cyan-950 text-cyan-300 border-cyan-800'}`}>
            {item.kind}{count ? ` · ${count} stage${count === 1 ? '' : 's'}` : ''}</span>
          <span className={`${BADGE} bg-industrial-950 text-zinc-300 border-industrial-700`}>{environment}</span>
          <span className={`${BADGE} bg-purple-950 text-purple-300 border-purple-800`}>{(t.architecture || 'unknown').replace(/_/g, ' ')}</span>
        </div>
        {t.description && <p className="text-xs text-zinc-400 mt-2 leading-relaxed">{t.description}</p>}
        {t.hypothesis && <p className="text-xs text-zinc-300 mt-2"><span className="text-zinc-500">Expect: </span>{t.hypothesis}</p>}
        {stages.length > 0 && <StageTimeline stages={stages} gap={gap} />}
        {(t.tags || []).length > 0 && (
          <div className="mt-2 flex flex-wrap gap-1">
            {t.tags!.map(tag => <span key={tag} className="inline-flex items-center gap-1 text-[10px] text-zinc-500 bg-industrial-950 px-1.5 py-0.5 rounded border border-industrial-800">
              <Tag className="w-2.5 h-2.5" />{tag}</span>)}
          </div>
        )}
        <p className="mt-2 text-[10px] text-zinc-600">{origin}{t.saved_at ? ` · ${t.saved_at}` : ''}</p>
      </div>
      <div className="pt-3 border-t border-industrial-800 space-y-2 text-xs">
        {unavailable && <p className="text-zinc-500">{unavailable}</p>}
        <div className="flex gap-2">
          <button type="button" className="flex-1 px-3 py-1.5 rounded bg-purple-700 hover:bg-purple-600 text-white font-medium disabled:opacity-40"
            onClick={onLoad} disabled={!!unavailable} title={unavailable}>Load into run</button>
          <button type="button" className="px-3 py-1.5 rounded border border-industrial-700 text-zinc-400" onClick={onDelete}>Delete</button>
        </div>
      </div>
    </div>
  );
};
