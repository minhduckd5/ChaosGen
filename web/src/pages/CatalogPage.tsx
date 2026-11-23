import React, { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import {
  Layers,
  PlusCircle,
  CheckCircle2,
  Filter,
  Tag,
  RefreshCw,
} from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { api } from '../lib/api';
import { QueryFeedback } from '../components/QueryFeedback';
import { TargetSetup } from '../components/TargetSetup';
import type { BatchTemplate, CatalogOverride, CatalogScenario } from '../types';
import { ConfirmDialog } from '../components/ConfirmDialog';
import { appendToDraft, draftFromBatch, hasDraftContent, isBuilderFault, replaceDraft } from '../lib/runDraft';
import { listPrimaryConnectOptions, resolvePrimaryInfraId, type SettingsDoc } from '../lib/primaryConnect';

const PARAM_LABELS: Record<string, string> = {
  latency: 'Latency', jitter: 'Jitter', loss_percentage: 'Packet loss (%)',
  cpu_percent: 'CPU load (%)',
};
const FIELD = 'w-full bg-industrial-950 border border-industrial-800 px-2 py-1 rounded text-zinc-200 text-xs focus:outline-none focus:border-purple-500 mt-0.5';

export const CatalogRoute: React.FC = () => {
  const navigate = useNavigate();
  return <CatalogPage onAdded={() => navigate('/experiments?tab=run')} />;
};

/** Knowledge base and templates. It fills the Run builder; only Run checks and queues. */
export const CatalogPage: React.FC<{ onAdded?: () => void }> = ({ onAdded }) => {
  const queryClient = useQueryClient();
  const [selectedArch, setSelectedArch] = useState<string>('all');
  const [selectedFault, setSelectedFault] = useState<string>('all');
  const [sortBy, setSortBy] = useState<'name' | 'architecture' | 'fault_type'>('name');
  const [searchQuery, setSearchQuery] = useState('');

  // Target customization state
  const [targetOverrides, setTargetOverrides] = useState<Record<string, CatalogOverride>>({});

  const [feedback, setFeedback] = useState<string | null>(null);

  const catalogQuery = useQuery({
    queryKey: ['catalog'],
    queryFn: api.getCatalog,
  });

  const { data: catalogData, isLoading } = catalogQuery;

  const { data: settingsData } = useQuery({ queryKey: ['settings'], queryFn: api.getSettings });
  const settingsDoc = settingsData?.settings as SettingsDoc | undefined;
  const profiles = listPrimaryConnectOptions(settingsDoc).filter((p) => p.type === 'kubernetes');
  const activeProfile = resolvePrimaryInfraId(settingsDoc);
  const [chosenProfile, setChosenProfile] = useState('');
  const profile = chosenProfile || profiles.find((p) => p.id === activeProfile)?.id || profiles[0]?.id || '';
  const otherProfile = !!profile && profile !== activeProfile;

  // Cluster reads happen only when Refresh is clicked: no polling, no read on page load.
  const inventoryQuery = useQuery({
    queryKey: ['target-inventory', profile],
    queryFn: () => api.getTargetInventory(profile),
    enabled: false,
    retry: false,
  });
  const inventory = inventoryQuery.isError ? undefined : inventoryQuery.data;
  const scenarios = catalogData?.scenarios || [];

  const templatesQuery = useQuery({ queryKey: ['batch-templates'], queryFn: api.listBatchTemplates });
  const [replacing, setReplacing] = useState<BatchTemplate | null>(null);
  const [deleting, setDeleting] = useState<BatchTemplate | null>(null);
  const deleteTemplate = useMutation({
    mutationFn: (name: string) => api.deleteBatchTemplate(name),
    onSuccess: () => { setDeleting(null); queryClient.invalidateQueries({ queryKey: ['batch-templates'] }); },
    onError: (err: Error) => { setDeleting(null); setFeedback(`Delete failed: ${err.message}`); },
  });
  const loadTemplate = (template: BatchTemplate) => { replaceDraft(draftFromBatch(template.batch)); onAdded?.(); };

  /** Why a template cannot fill the builder, or null. */
  const notAddable = (sc: CatalogScenario): string | null =>
    sc.unavailable_reason ? sc.unavailable_reason
      : !isBuilderFault(sc.fault_type) ? `The Run builder has no ${sc.fault_type} fault yet.`
        : !sc.defaults?.duration ? 'A template with several faults cannot fill one step.' : null;

  function addToRun(sc: CatalogScenario, override: CatalogOverride) {
    const params = { ...(sc.defaults?.params || {}), ...Object.fromEntries(
      Object.entries(override.params || {}).filter(([, v]) => v !== '' && v !== undefined)) } as Record<string, unknown>;
    const text = (key: string) => (params[key] != null ? { [key]: String(params[key]) } : {});
    appendToDraft({
      target: override.target || '', namespace: override.namespace || inventory?.default_namespace || 'default',
      fault: sc.fault_type as never, duration: override.duration || sc.defaults?.duration || '30s',
      ...text('latency'), ...text('jitter'),
      ...(params.loss_percentage != null ? { loss: String(params.loss_percentage) } : {}),
      ...(params.cpu_percent != null ? { cpu: String(params.cpu_percent) } : {}),
    });
    onAdded?.();
  }

  const architectures = [
    'all',
    ...Array.from(new Set(scenarios.map((s) => s.architecture))).sort(),
  ];
  const faultTypes = [
    'all',
    ...Array.from(new Set(scenarios.map((s) => s.fault_type).filter(Boolean))).sort(),
  ];

  const filteredScenarios = scenarios
    .filter((s) => {
      const matchesArch = selectedArch === 'all' || s.architecture === selectedArch;
      const matchesFault = selectedFault === 'all' || s.fault_type === selectedFault;
      const matchesSearch =
        s.name.toLowerCase().includes(searchQuery.toLowerCase()) ||
        s.description.toLowerCase().includes(searchQuery.toLowerCase()) ||
        s.tags.some((t) => t.toLowerCase().includes(searchQuery.toLowerCase()));
      return matchesArch && matchesFault && matchesSearch;
    })
    .slice()
    .sort((a, b) => {
      const av = String(a[sortBy] || '');
      const bv = String(b[sortBy] || '');
      return av.localeCompare(bv);
    });

  const patchOverride = (name: string, change: CatalogOverride) =>
    setTargetOverrides((prev) => ({ ...prev, [name]: { ...prev[name], ...change } }));

  const changeProfile = (id: string) => {
    setChosenProfile(id);
    setTargetOverrides((prev) => Object.fromEntries(Object.entries(prev).map(
      ([name, value]) => [name, { ...value, target: undefined, namespace: undefined }])));
  };

  return (
    <div className="p-6 space-y-6 max-w-7xl mx-auto font-mono">
      {/* Top Header */}
      <div className="bg-industrial-900 border border-industrial-800 rounded-lg p-5 flex flex-col md:flex-row justify-between items-start md:items-center gap-4">
        <div>
          <div className="flex items-center gap-2">
            <Layers className="w-5 h-5 text-purple-400" />
            <h1 className="text-lg font-bold text-zinc-100 tracking-tight">
              Scenario catalog
            </h1>
          </div>
          <p className="text-xs text-zinc-400 mt-1 max-w-2xl">
            Scenario templates for manual review. A template is not proof of readiness or resilience.
            Customise target selectors and stage directly into the approval queue.
          </p>
        </div>

        {/* Filter controls */}
        <div className="flex flex-wrap items-center gap-3" data-testid="catalog-filters">
          <input
            type="text"
            placeholder="Search scenarios or tags..."
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            className="bg-industrial-950 border border-industrial-700 text-xs text-zinc-200 px-3 py-1.5 rounded focus:outline-none focus:border-purple-500 w-52"
          />

          <div className="flex flex-wrap items-center gap-1.5 text-xs text-zinc-400">
            <Filter className="w-3.5 h-3.5" />
            <select
              aria-label="Filter architecture"
              value={selectedArch}
              onChange={(e) => setSelectedArch(e.target.value)}
              className="bg-industrial-950 border border-industrial-700 text-zinc-200 px-2.5 py-1.5 rounded focus:outline-none focus:border-purple-500"
            >
              {architectures.map((arch) => (
                <option key={arch} value={arch}>
                  {arch === 'all' ? 'ALL ARCH' : arch.toUpperCase()}
                </option>
              ))}
            </select>
            <select
              aria-label="Filter fault type"
              value={selectedFault}
              onChange={(e) => setSelectedFault(e.target.value)}
              className="bg-industrial-950 border border-industrial-700 text-zinc-200 px-2.5 py-1.5 rounded focus:outline-none focus:border-purple-500"
            >
              {faultTypes.map((f) => (
                <option key={f} value={f}>
                  {f === 'all' ? 'ALL FAULTS' : f}
                </option>
              ))}
            </select>
            <select
              aria-label="Sort catalog"
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value as 'name' | 'architecture' | 'fault_type')}
              className="bg-industrial-950 border border-industrial-700 text-zinc-200 px-2.5 py-1.5 rounded focus:outline-none focus:border-purple-500"
            >
              <option value="name">Sort: name</option>
              <option value="architecture">Sort: architecture</option>
              <option value="fault_type">Sort: fault</option>
            </select>
          </div>
        </div>
      </div>

      {feedback && (
        <div className="p-3 bg-emerald-950/80 border border-emerald-700 text-emerald-300 rounded text-xs flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 text-emerald-400" />
          <span>{feedback}</span>
        </div>
      )}

      <div className="bg-industrial-900 border border-industrial-800 rounded-lg p-3 flex flex-wrap items-end gap-3 text-xs">
        <label className="text-zinc-500">Target profile
          <select value={profile} onChange={(e) => changeProfile(e.target.value)} className={FIELD}>
            {profiles.length === 0 && <option value="">No Kubernetes profile in Settings</option>}
            {profiles.map((p) => (
              <option key={p.id} value={p.id}>
                {p.profileName || p.label}{p.id === activeProfile ? ' (execution profile)' : ''}
              </option>
            ))}
          </select>
        </label>
        <button type="button" disabled={!profile || inventoryQuery.isFetching} onClick={() => void inventoryQuery.refetch()}
          className="flex items-center gap-1.5 px-3 py-1.5 border border-industrial-700 rounded text-zinc-200 disabled:opacity-40">
          <RefreshCw className="w-3.5 h-3.5" />
          {inventoryQuery.isFetching ? 'Loading targets...' : 'Refresh namespaces and services'}
        </button>
        <p role="status" className="text-zinc-400">
          {inventoryQuery.isError
            ? `Could not load targets: ${inventoryQuery.error.message}. Typed targets are not verified.`
            : inventory
              ? `${Object.values(inventory.namespaces).flat().length} services in ${Object.keys(inventory.namespaces).length} namespaces, updated ${new Date(inventoryQuery.dataUpdatedAt).toLocaleTimeString([], { hour12: false })}.${inventory.scope === 'namespace' ? ' This profile can only list its default namespace.' : ''}`
              : 'Click Refresh to choose targets from the cluster.'}
        </p>
        {otherProfile && <p className="w-full text-zinc-400">
          You are browsing a profile that is not the execution profile. The Run builder chooses the profile a batch runs on.
        </p>}
      </div>

      {(templatesQuery.data?.templates.length ?? 0) > 0 && (
        <section className="bg-industrial-900 border border-industrial-800 rounded-lg p-4 space-y-2 text-xs" data-testid="saved-batches">
          <h2 className="text-sm font-semibold text-zinc-200 uppercase tracking-wider">Saved batches</h2>
          {templatesQuery.data!.templates.map(t => (
            <div key={t.name} className="flex flex-wrap items-center gap-2 border-t border-industrial-800 pt-2">
              <span className="font-semibold text-zinc-100">{t.name}</span>
              <span className="text-zinc-500">{t.batch.stages.length} stage(s) · saved by {t.saved_by} · {t.saved_at}</span>
              <span className="w-full text-zinc-400">{t.batch.stages.map((stage, i) =>
                `${i + 1}: ${stage.steps.map(step => `${String(step.faults[0]?.fault_type)} on ${step.target.name}`).join(' + ')}`).join(' → ')}</span>
              <button type="button" className="px-2 py-1 rounded bg-purple-700 text-white"
                onClick={() => (hasDraftContent() ? setReplacing(t) : loadTemplate(t))}>Load into run</button>
              <button type="button" className="px-2 py-1 rounded border border-industrial-700 text-zinc-400" onClick={() => setDeleting(t)}>Delete</button>
            </div>
          ))}
        </section>
      )}
      <ConfirmDialog open={!!replacing} title="Replace the Run draft" requireArm={false} confirmLabel="Replace"
        description={`The Run builder already has a draft. Loading ${replacing?.name ?? ''} replaces it.`}
        onCancel={() => setReplacing(null)} onConfirm={() => { if (replacing) loadTemplate(replacing); setReplacing(null); }} />
      <ConfirmDialog open={!!deleting} mode="danger" title="Delete batch template" confirmLabel="Delete" requireArm
        armLabel={`I want to delete ${deleting?.name ?? ''}.`} description="The template is removed from the Catalog. Queued runs are not changed."
        confirmDisabled={deleteTemplate.isPending} onCancel={() => setDeleting(null)}
        onConfirm={() => deleting && deleteTemplate.mutate(deleting.name)} />

      {/* Scenario Grid */}
      <QueryFeedback label="Scenario catalog" query={catalogQuery} />
      {isLoading ? (
        <div className="p-12 text-center text-xs text-zinc-500">
          Loading scenario catalog...
        </div>
      ) : !catalogData ? null : filteredScenarios.length === 0 ? (
        <div className="p-12 text-center text-zinc-500 text-xs">
          No scenarios matching current filters.
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {filteredScenarios.map((sc) => {
            const override = targetOverrides[sc.name] || {};
            const namespace = override.namespace || inventory?.default_namespace || '';
            const services = inventory?.namespaces[namespace] || [];
            const selected = services.find((s) => s.name === override.target && !s.blocked);
            return (
              <div
                key={sc.name}
                className="bg-industrial-900 border border-industrial-800 rounded-lg p-4 flex flex-col justify-between hover:border-industrial-700 transition space-y-3"
              >
                <div>
                  <div className="flex items-start justify-between gap-2">
                    <h3 className="text-sm font-semibold text-zinc-100">{sc.name}</h3>
                    <span className="text-[10px] uppercase tracking-wider px-2 py-0.5 rounded bg-purple-950 text-purple-300 border border-purple-800 shrink-0">
                      {sc.architecture}
                    </span>
                  </div>

                  <p className="text-xs text-zinc-400 mt-2 leading-relaxed">
                    {sc.description}
                  </p>
                  {sc.unavailable_reason && <p className="mt-2 text-amber-300">{sc.unavailable_reason}</p>}

                  {/* Fault Badge */}
                  <div className="mt-3 flex items-center gap-1.5">
                    <span className="text-[10px] text-zinc-500">Fault:</span>
                    <span className="text-[11px] px-2 py-0.5 rounded bg-rose-950/60 text-rose-300 border border-rose-900 font-medium">
                      {sc.fault_type}
                    </span>
                  </div>

                  {/* Tags */}
                  {sc.tags && sc.tags.length > 0 && (
                    <div className="mt-2 flex flex-wrap gap-1">
                      {sc.tags.map((t) => (
                        <span
                          key={t}
                          className="inline-flex items-center gap-1 text-[10px] text-zinc-500 bg-industrial-950 px-1.5 py-0.5 rounded border border-industrial-800"
                        >
                          <Tag className="w-2.5 h-2.5" />
                          {t}
                        </span>
                      ))}
                    </div>
                  )}
                </div>

                {/* Target Override Inputs & Stage Button */}
                <div className="pt-3 border-t border-industrial-800 space-y-2 text-xs">
                  <div className="grid grid-cols-2 gap-2">
                    <div>
                      <label className="text-[10px] text-zinc-500">Namespace
                        {inventory ? (
                          <select value={inventory.namespaces[namespace] ? namespace : ''} className={FIELD}
                            onChange={(e) => patchOverride(sc.name, { namespace: e.target.value, target: '' })}>
                            <option value="" disabled>Choose a namespace</option>
                            {Object.keys(inventory.namespaces).map((ns) => <option key={ns} value={ns}>{ns}</option>)}
                          </select>
                        ) : (
                          <input type="text" placeholder="default" value={override.namespace || ''} className={FIELD}
                            onChange={(e) => patchOverride(sc.name, { namespace: e.target.value })} />
                        )}
                      </label>
                    </div>
                    <div>
                      <label className="text-[10px] text-zinc-500">Target Service
                        {inventory ? (
                          <select value={selected?.name || ''} className={FIELD}
                            onChange={(e) => patchOverride(sc.name, { namespace, target: e.target.value })}>
                            <option value="" disabled>Choose a service</option>
                            {services.map((s) => (
                              <option key={s.name} value={s.name} disabled={s.blocked}>
                                {s.name} ({s.blocked ? `${s.role || 'protected'}, not allowed` : s.role || 'no role yet'})
                              </option>
                            ))}
                          </select>
                        ) : (
                          <input type="text" placeholder="e.g. checkoutservice" value={override.target || ''} className={FIELD}
                            onChange={(e) => patchOverride(sc.name, { target: e.target.value })} />
                        )}
                      </label>
                    </div>
                  </div>
                  {selected && !otherProfile && (
                    <TargetSetup key={`${profile}|${namespace}/${selected.name}`} profile={profile} namespace={namespace} target={selected} />
                  )}

                  {sc.defaults && (
                    <details>
                      <summary className="cursor-pointer text-zinc-400">Configure script</summary>
                      <div className="grid grid-cols-2 gap-2 pt-2">
                        {(['name', 'description', 'duration'] as const).map((key) => sc.defaults?.[key] != null && (
                          <label key={key} className={`text-[10px] text-zinc-500 ${key === 'description' ? 'col-span-2' : ''}`}>
                            {{ name: 'Experiment name', description: 'Description', duration: 'Duration (up to 120s)' }[key]}
                            <input value={override[key] ?? sc.defaults[key] ?? ''} className={FIELD}
                              onChange={(e) => patchOverride(sc.name, { [key]: e.target.value })} />
                          </label>
                        ))}
                        {Object.entries(sc.defaults.params).map(([key, initial]) => (
                          <label key={key} className="text-[10px] text-zinc-500">{PARAM_LABELS[key] || key}
                            <input type={typeof initial === 'number' ? 'number' : 'text'} value={override.params?.[key] ?? initial} className={FIELD}
                              onChange={(e) => patchOverride(sc.name, { params: { ...override.params, [key]: e.target.value } })} />
                          </label>
                        ))}
                      </div>
                    </details>
                  )}

                  {notAddable(sc) && !sc.unavailable_reason && <p className="text-zinc-500">{notAddable(sc)}</p>}
                  <button
                    onClick={() => addToRun(sc, override)}
                    disabled={Boolean(notAddable(sc))}
                    className="disabled:opacity-40 w-full flex items-center justify-center gap-1.5 px-3 py-1.5 bg-purple-700 hover:bg-purple-600 text-white font-medium rounded transition"
                  >
                    <PlusCircle className="w-3.5 h-3.5" />
                    <span>Add to run</span>
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}

    </div>
  );
};
