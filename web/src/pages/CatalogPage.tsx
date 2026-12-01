import React, { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import {
  Layers,
  PlusCircle,
  CheckCircle2,
  Filter,
  Tag,
  RefreshCw,
  Cpu as CpuIcon,
  Network as NetworkIcon,
  Skull,
  Timer,
} from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { api } from '../lib/api';
import { QueryFeedback } from '../components/QueryFeedback';
import { TargetSetup } from '../components/TargetSetup';
import type { BatchTemplate, CatalogOverride, CatalogScenario } from '../types';
import { ConfirmDialog } from '../components/ConfirmDialog';
import { appendToDraft, draftFromBatch, hasDraftContent, isBuilderFault, replaceDraft } from '../lib/runDraft';
import { listPrimaryConnectOptions, resolvePrimaryInfraId, type SettingsDoc } from '../lib/primaryConnect';
import { summarizeFault, type FaultFamily } from '../lib/faultSummary';
import { envOfInfraId } from '../lib/environments';
import { hostRequestFromTemplate } from '../lib/catalogHost';
import { appendHostStage } from '../components/HostScenarioBuilder';
import type { HostTelemetry } from '../components/ProfileTelemetryForm';
import { loadIntoBuilder } from '../components/HostScenarioBuilder';
import type { ScenarioTemplate } from '../lib/hostFaults';

const PARAM_LABELS: Record<string, string> = {
  latency: 'Latency', jitter: 'Jitter', loss_percentage: 'Packet loss (%)', cpu_percent: 'CPU load (%)',
  memory_bytes: 'Memory (e.g. 512Mi)', rate: 'Rate (e.g. 1mbps)', corrupt_percentage: 'Corrupted (%)',
  duplicate_percentage: 'Duplicated (%)',
};

/** One Catalog: single-fault templates, saved batches and multi-stage scenario templates (a single fault is a one-stage
 *  scenario), filtered and sorted together. */
type Item = { kind: 'scenario'; sc: CatalogScenario } | { kind: 'batch'; t: BatchTemplate } | { kind: 'template'; t: ScenarioTemplate };
const itemName = (item: Item) => (item.kind === 'scenario' ? item.sc.name : item.t.name);
const itemArch = (item: Item) => (item.kind === 'scenario' ? item.sc.architecture : item.t.architecture || 'unknown');
const itemFaults = (item: Item): string[] => item.kind === 'scenario' ? [item.sc.fault_type]
  : item.kind === 'template' ? [...new Set(item.t.scenario.stages.flatMap(stage => stage.steps.map(step => step.fault)))]
    : item.t.batch.stages.flatMap(stage => stage.steps.map(step => String(step.faults[0]?.fault_type ?? ''))).filter(Boolean);
const itemTags = (item: Item) => (item.kind === 'scenario' ? item.sc.tags : item.kind === 'batch' ? item.t.tags || [] : []);
const itemText = (item: Item) => (item.kind === 'scenario'
  ? [item.sc.name, item.sc.description, item.sc.hypothesis || '']
  : item.kind === 'template' ? [item.t.name, item.t.description || '']
    : [item.t.name, item.t.description || '', item.t.hypothesis || '']).join(' ').toLowerCase();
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
  const [selectedKind, setSelectedKind] = useState<'all' | 'scenario' | 'batch' | 'template'>('all');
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
  // every environment's profiles; a host profile's units and allowed faults come from its Connect settings
  const profiles = listPrimaryConnectOptions(settingsDoc).filter((p) => p.type === 'kubernetes' || p.type === 'host');
  const activeProfile = resolvePrimaryInfraId(settingsDoc);
  const [chosenProfile, setChosenProfile] = useState('');
  const profile = chosenProfile || profiles.find((p) => p.id === activeProfile)?.id || profiles[0]?.id || '';
  const otherProfile = !!profile && profile !== activeProfile;
  const env = envOfInfraId(profile);
  const hostId = env.kind === 'host' ? profile.replace(/^connect-host:/, '') : null;
  const hostTelemetry = hostId ? (settingsDoc as { connect?: { host_profiles?: { profile_id: string; telemetry?: Partial<HostTelemetry> }[] } } | undefined)
    ?.connect?.host_profiles?.find(p => p.profile_id === hostId)?.telemetry : undefined;
  const hostUnits = (hostTelemetry?.units ?? []).filter(u => u.role === 'target');

  // Cluster reads happen only when Refresh is clicked: no polling, no read on page load.
  const inventoryQuery = useQuery({
    queryKey: ['target-inventory', profile],
    queryFn: () => api.getTargetInventory(profile),
    enabled: false,
    retry: false,
  });
  /** The host request for a template on its chosen unit, or why it cannot fill one. */
  const hostTemplate = (sc: CatalogScenario, override: CatalogOverride) => hostRequestFromTemplate(builderFault(sc),
    { ...(sc.defaults?.params || {}), ...Object.fromEntries(Object.entries(override.params || {}).filter(([, v]) => v !== '' && v !== undefined)) },
    override.duration || sc.defaults?.duration || '30s', hostUnits.find(u => u.name === override.target), hostTelemetry?.max_fault_seconds);
  const inventory = inventoryQuery.isError ? undefined : inventoryQuery.data;
  const scenarios = catalogData?.scenarios || [];

  const templatesQuery = useQuery({ queryKey: ['batch-templates'], queryFn: api.listBatchTemplates });
  const scenarioTemplates = useQuery({ queryKey: ['scenario-templates'], queryFn: api.listScenarioTemplates, retry: false });
  const [deletingScenario, setDeletingScenario] = useState<ScenarioTemplate | null>(null);
  const deleteScenario = useMutation({
    mutationFn: (name: string) => api.deleteScenarioTemplate(name),
    onSuccess: () => { setDeletingScenario(null); queryClient.invalidateQueries({ queryKey: ['scenario-templates'] }); },
    onError: (err: Error) => { setDeletingScenario(null); setFeedback(`Delete failed: ${err.message}`); },
  });
  const [replacing, setReplacing] = useState<BatchTemplate | null>(null);
  const [deleting, setDeleting] = useState<BatchTemplate | null>(null);
  const deleteTemplate = useMutation({
    mutationFn: (name: string) => api.deleteBatchTemplate(name),
    onSuccess: () => { setDeleting(null); queryClient.invalidateQueries({ queryKey: ['batch-templates'] }); },
    onError: (err: Error) => { setDeleting(null); setFeedback(`Delete failed: ${err.message}`); },
  });
  const loadTemplate = (template: BatchTemplate) => {
    replaceDraft(draftFromBatch(template.batch, { architecture: template.architecture, tags: template.tags,
      hypothesis: template.hypothesis ?? undefined }));
    onAdded?.();
  };

  /** Why a template cannot fill the builder, or null. */
  const builderFault = (sc: CatalogScenario) => sc.defaults?.builder_fault || sc.fault_type;
  const notAddable = (sc: CatalogScenario, override: CatalogOverride = {}): string | null => {
    if (!hostId) return sc.unavailable_reason ? sc.unavailable_reason
      : !isBuilderFault(builderFault(sc)) ? `The Run builder has no ${sc.fault_type} fault yet.`
        : !sc.defaults?.duration ? 'A template with several faults cannot fill one step.' : null;
    if (!sc.defaults?.duration) return 'A template with several faults cannot fill one step.';
    const host = hostTemplate(sc, override);
    return 'reason' in host ? host.reason : null;
  };

  function addToRun(sc: CatalogScenario, override: CatalogOverride) {
    if (hostId) {
      const host = hostTemplate(sc, override);
      if ('request' in host) { appendHostStage(hostId, host.request); onAdded?.(); }
      return;
    }
    const params = { ...(sc.defaults?.params || {}), ...Object.fromEntries(
      Object.entries(override.params || {}).filter(([, v]) => v !== '' && v !== undefined)) } as Record<string, unknown>;
    const text = (key: string) => (params[key] != null ? { [key]: String(params[key]) } : {});
    appendToDraft({
      target: override.target || '', namespace: override.namespace || inventory?.default_namespace || 'default',
      fault: builderFault(sc) as never, duration: override.duration || sc.defaults?.duration || '30s',
      ...text('latency'), ...text('jitter'), ...text('rate'),
      ...(params.loss_percentage != null ? { loss: String(params.loss_percentage) } : {}),
      ...(params.cpu_percent != null ? { cpu: String(params.cpu_percent) } : {}),
      ...(params.memory_bytes != null ? { memory: String(params.memory_bytes) } : {}),
      ...(params.corrupt_percentage != null ? { corrupt: String(params.corrupt_percentage) } : {}),
      ...(params.duplicate_percentage != null ? { duplicate: String(params.duplicate_percentage) } : {}),
    });
    onAdded?.();
  }

  const items: Item[] = [...scenarios.map((sc): Item => ({ kind: 'scenario', sc })),
    ...(templatesQuery.data?.templates || []).map((t): Item => ({ kind: 'batch', t })),
    ...(scenarioTemplates.data?.templates || []).map((t): Item => ({ kind: 'template', t }))];
  const architectures = ['all', ...Array.from(new Set(items.map(itemArch))).sort()];
  const faultTypes = ['all', ...Array.from(new Set(items.flatMap(itemFaults))).sort()];
  const query = searchQuery.toLowerCase();
  const sortKey = (item: Item) => (sortBy === 'name' ? itemName(item) : sortBy === 'architecture' ? itemArch(item) : itemFaults(item)[0] || '');

  const filteredItems = items
    .filter((item) => (selectedKind === 'all' || item.kind === selectedKind)
      && (selectedArch === 'all' || itemArch(item) === selectedArch)
      && (selectedFault === 'all' || itemFaults(item).includes(selectedFault))
      && (!query || itemText(item).includes(query) || itemTags(item).some((t) => t.toLowerCase().includes(query))))
    .sort((a, b) => sortKey(a).localeCompare(sortKey(b)) || itemName(a).localeCompare(itemName(b)));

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
            Templates for the Run builder: single faults and saved batches. A template is not proof of readiness
            or resilience, and carries no profile or success check; Run checks it again every time.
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
            <select aria-label="Filter kind" value={selectedKind}
              onChange={(e) => setSelectedKind(e.target.value as 'all' | 'scenario' | 'batch' | 'template')}
              className="bg-industrial-950 border border-industrial-700 text-zinc-200 px-2.5 py-1.5 rounded focus:outline-none focus:border-purple-500">
              <option value="all">ALL TEMPLATES</option>
              <option value="scenario">SINGLE FAULT</option>
              <option value="batch">BATCHES</option>
              <option value="template">SCENARIO TEMPLATES</option>
            </select>
            <select
              aria-label="Filter architecture"
              value={selectedArch}
              onChange={(e) => setSelectedArch(e.target.value)}
              className="bg-industrial-950 border border-industrial-700 text-zinc-200 px-2.5 py-1.5 rounded focus:outline-none focus:border-purple-500"
            >
              {architectures.map((arch) => (
                <option key={arch} value={arch}>
                  {arch === 'all' ? 'ALL ARCH' : arch.replace(/_/g, ' ').toUpperCase()}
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
            {profiles.length === 0 && <option value="">No Connect profile in Settings</option>}
            {profiles.map((p) => (
              <option key={p.id} value={p.id}>
                {p.profileName || p.label} · {envOfInfraId(p.id).name}{p.id === activeProfile ? ' (execution profile)' : ''}
              </option>
            ))}
          </select>
        </label>
        <button type="button" disabled={!profile || !!hostId || inventoryQuery.isFetching} onClick={() => void inventoryQuery.refetch()}
          title={hostId ? `Not needed for ${env.name}: its units come from the profile in Settings > Connect.` : undefined}
          className="flex items-center gap-1.5 px-3 py-1.5 border border-industrial-700 rounded text-zinc-200 disabled:opacity-40">
          <RefreshCw className="w-3.5 h-3.5" />
          {inventoryQuery.isFetching ? 'Loading targets...' : 'Refresh namespaces and services'}
        </button>
        <p role="status" className="text-zinc-400">
          {hostId ? `${hostUnits.length} fault target unit(s) from this ${env.name} profile; templates fill its Run builder draft.`
            : inventoryQuery.isError
            ? `Could not load targets: ${inventoryQuery.error.message}. Typed targets are not verified.`
            : inventory
              ? `${Object.values(inventory.namespaces).flat().length} services in ${Object.keys(inventory.namespaces).length} namespaces, updated ${new Date(inventoryQuery.dataUpdatedAt).toLocaleTimeString([], { hour12: false })}.${inventory.scope === 'namespace' ? ' This profile can only list its default namespace.' : ''}`
              : 'Click Refresh to choose targets from the cluster.'}
        </p>
        {otherProfile && <p className="w-full text-zinc-400">
          You are browsing a profile that is not the execution profile. The Run builder chooses the profile a batch runs on.
        </p>}
      </div>

      <ConfirmDialog open={!!replacing} title="Replace the Run draft" requireArm={false} confirmLabel="Replace"
        description={`The Run builder already has a draft. Loading ${replacing?.name ?? ''} replaces it.`}
        onCancel={() => setReplacing(null)} onConfirm={() => { if (replacing) loadTemplate(replacing); setReplacing(null); }} />
      <ConfirmDialog open={!!deleting} mode="danger" title="Delete batch template" confirmLabel="Delete" requireArm
        armLabel={`I want to delete ${deleting?.name ?? ''}.`} description="The template is removed from the Catalog. Queued runs are not changed."
        confirmDisabled={deleteTemplate.isPending} onCancel={() => setDeleting(null)}
        onConfirm={() => deleting && deleteTemplate.mutate(deleting.name)} />

      <ConfirmDialog open={!!deletingScenario} mode="danger" title="Delete scenario template" confirmLabel="Delete" requireArm
        armLabel={`I want to delete ${deletingScenario?.name ?? ''}.`} description="The template is removed from the Catalog. Queued runs are not changed."
        confirmDisabled={deleteScenario.isPending} onCancel={() => setDeletingScenario(null)}
        onConfirm={() => deletingScenario && deleteScenario.mutate(deletingScenario.name)} />

      {/* Scenario Grid */}
      <QueryFeedback label="Scenario catalog" query={catalogQuery} />
      {isLoading ? (
        <div className="p-12 text-center text-xs text-zinc-500">
          Loading scenario catalog...
        </div>
      ) : !catalogData ? null : filteredItems.length === 0 ? (
        <div className="p-12 text-center text-zinc-500 text-xs">
          No templates match the current filters.
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {filteredItems.map((item) => {
            if (item.kind === 'template') return <ScenarioTemplateCard key={`template:${item.t.name}`} t={item.t}
              unavailable={hostId ? undefined : `Not available for ${env.name} yet: this template holds Bare Metal faults. Choose a Bare Metal profile.`}
              onLoad={() => { if (hostId) { loadIntoBuilder(hostId, item.t.scenario); onAdded?.(); } }}
              onDelete={() => setDeletingScenario(item.t)} />;
            if (item.kind === 'batch') return <BatchCard key={`batch:${item.t.name}`} t={item.t}
              unavailable={hostId ? `Not available for ${env.name} yet: saved batches hold Kubernetes faults.` : undefined}
              onLoad={() => (hasDraftContent() ? setReplacing(item.t) : loadTemplate(item.t))} onDelete={() => setDeleting(item.t)} />;
            const sc = item.sc;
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
                  {sc.hypothesis && <p className="text-xs text-zinc-300 mt-2"><span className="text-zinc-500">Expect: </span>{sc.hypothesis}</p>}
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
                  {hostId ? <div className="grid grid-cols-2 gap-2">
                    <div>
                      <label className="text-[10px] text-zinc-500">Host
                        <input readOnly className={FIELD} value={hostUnits.find(u => u.name === override.target)?.ssh_host || '—'} />
                      </label>
                    </div>
                    <div>
                      <label className="text-[10px] text-zinc-500">Unit
                        <select aria-label={`${sc.name} unit`} value={override.target || ''} className={FIELD}
                          onChange={(e) => patchOverride(sc.name, { target: e.target.value })}>
                          <option value="" disabled>Choose a unit</option>
                          {hostUnits.map((u) => <option key={u.name} value={u.name}>{u.name} ({u.service || 'no service'})</option>)}
                        </select>
                      </label>
                    </div>
                  </div> : <div className="grid grid-cols-2 gap-2">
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
                  </div>}
                  {!hostId && selected && !otherProfile && (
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

                  {notAddable(sc, override) && (hostId || !sc.unavailable_reason) && <p className="text-zinc-500">{notAddable(sc, override)}</p>}
                  <button
                    onClick={() => addToRun(sc, override)}
                    disabled={Boolean(notAddable(sc, override))}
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

const FAMILY: Record<FaultFamily, { icon: typeof Skull; chip: string; name: string }> = {
  process: { icon: Skull, chip: 'border-rose-800 bg-rose-950/40 text-rose-300', name: 'process' },
  resource: { icon: CpuIcon, chip: 'border-amber-800 bg-amber-950/40 text-amber-300', name: 'resource' },
  network: { icon: NetworkIcon, chip: 'border-cyan-800 bg-cyan-950/40 text-cyan-300', name: 'network' },
};

/** Stages top to bottom: chained stages run one after another, faults inside a stage run together. */
const StageTimeline: React.FC<{ stages: BatchTemplate['batch']['stages'] }> = ({ stages }) => (
  <ol className="mt-3 space-y-0" aria-label="Stages">
    {stages.map((stage, i) => (
      <li key={i} className="relative flex gap-3 pb-3 last:pb-0" data-testid={`template-stage-${i + 1}`}>
        {i < stages.length - 1 && <span aria-hidden className="absolute left-[9px] top-5 bottom-0 w-px bg-industrial-700" />}
        <span className="z-10 mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full border border-industrial-600 bg-industrial-950 text-[10px] font-semibold text-zinc-300">
          {i + 1}</span>
        <div className="min-w-0 flex-1">
          <p className="text-[10px] uppercase tracking-wider text-zinc-500">
            {i === 0 ? 'starts' : 'then'}{stage.steps.length > 1 ? ` · ${stage.steps.length} together` : ''}</p>
          <ul className="mt-1 space-y-1">
            {stage.steps.map((step, j) => {
              const fault = summarizeFault(step.faults[0]);
              const { icon: Icon, chip, name } = FAMILY[fault.family];
              return <li key={j} className={`flex flex-wrap items-center gap-x-2 gap-y-0.5 rounded border px-2 py-1 text-[11px] ${chip}`}
                title={`${name} fault`}>
                <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden />
                <span className="font-semibold">{fault.label}</span>
                {fault.dose && <span className="opacity-80">{fault.dose}</span>}
                <span className="text-zinc-400">on</span>
                <span className="rounded bg-industrial-950 px-1.5 text-zinc-200">{step.target.name}</span>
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

/** A multi-stage scenario template: its stages top to bottom; loading it fills the chosen profile's Run builder draft. */
const ScenarioTemplateCard: React.FC<{ t: ScenarioTemplate; unavailable?: string; onLoad: () => void; onDelete: () => void }> = ({ t, unavailable, onLoad, onDelete }) => (
  <div className="bg-industrial-900 border border-industrial-800 rounded-lg p-4 flex flex-col justify-between hover:border-industrial-700 transition space-y-3"
    data-testid={`scenario-template-${t.name}`}>
    <div>
      <div className="flex items-start justify-between gap-2">
        <h3 className="text-sm font-semibold text-zinc-100">{t.name}</h3>
        <span className="flex gap-1 shrink-0">
          <span className="text-[10px] uppercase tracking-wider px-2 py-0.5 rounded bg-emerald-950 text-emerald-300 border border-emerald-800">
            scenario · {t.scenario.stages.length} stage{t.scenario.stages.length === 1 ? '' : 's'}</span>
          <span className="text-[10px] uppercase tracking-wider px-2 py-0.5 rounded bg-purple-950 text-purple-300 border border-purple-800">
            {(t.architecture || 'unknown').replace(/_/g, ' ')}</span>
        </span>
      </div>
      {t.description && <p className="text-xs text-zinc-400 mt-2 leading-relaxed">{t.description}</p>}
      <ol className="mt-3 space-y-1 text-[11px]" aria-label="Stages">
        {t.scenario.stages.map((stage, i) => <li key={i} className="flex flex-wrap items-center gap-1" data-testid={`scenario-template-stage-${i + 1}`}>
          <span className="text-zinc-500">{i === 0 ? 'starts' : `then (+${t.scenario.gap_seconds}s)`}</span>
          {stage.steps.map((st, j) => <span key={j} className="rounded border border-industrial-700 px-1.5 text-zinc-200">
            {st.fault}{st.dose ? ` ${st.dose}` : ''} on {st.unit}, {st.seconds}s</span>)}
        </li>)}
      </ol>
      <p className="mt-2 text-[10px] text-zinc-600">saved by {t.saved_by} · {t.saved_at}{t.source_profile ? ` · from ${t.source_profile}` : ''}</p>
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

/** A saved batch in the Catalog grid: its stages, filing and who saved it. Loading replaces the Run draft. */
const BatchCard: React.FC<{ t: BatchTemplate; onLoad: () => void; onDelete: () => void; unavailable?: string }> = ({ t, onLoad, onDelete, unavailable }) => (
  <div className="bg-industrial-900 border border-industrial-800 rounded-lg p-4 flex flex-col justify-between hover:border-industrial-700 transition space-y-3"
    data-testid={`batch-template-${t.name}`}>
    <div>
      <div className="flex items-start justify-between gap-2">
        <h3 className="text-sm font-semibold text-zinc-100">{t.name}</h3>
        <span className="flex gap-1 shrink-0">
          <span className="text-[10px] uppercase tracking-wider px-2 py-0.5 rounded bg-cyan-950 text-cyan-300 border border-cyan-800">
            batch · {t.batch.stages.length} stage{t.batch.stages.length === 1 ? '' : 's'}
          </span>
          <span className="text-[10px] uppercase tracking-wider px-2 py-0.5 rounded bg-purple-950 text-purple-300 border border-purple-800">
            {(t.architecture || 'unknown').replace(/_/g, ' ')}
          </span>
        </span>
      </div>
      {t.description && <p className="text-xs text-zinc-400 mt-2 leading-relaxed">{t.description}</p>}
      {t.hypothesis && <p className="text-xs text-zinc-300 mt-2"><span className="text-zinc-500">Expect: </span>{t.hypothesis}</p>}
      <StageTimeline stages={t.batch.stages} />
      {(t.tags || []).length > 0 && (
        <div className="mt-2 flex flex-wrap gap-1">
          {t.tags!.map(tag => (
            <span key={tag} className="inline-flex items-center gap-1 text-[10px] text-zinc-500 bg-industrial-950 px-1.5 py-0.5 rounded border border-industrial-800">
              <Tag className="w-2.5 h-2.5" />{tag}
            </span>
          ))}
        </div>
      )}
      <p className="mt-2 text-[10px] text-zinc-600">saved by {t.saved_by} · {t.saved_at}</p>
    </div>
    <div className="pt-3 border-t border-industrial-800 flex gap-2 text-xs">
      <button type="button" className="flex-1 px-3 py-1.5 rounded bg-purple-700 hover:bg-purple-600 text-white font-medium disabled:opacity-40"
        onClick={onLoad} disabled={!!unavailable} title={unavailable}>Load into run</button>
      <button type="button" className="px-3 py-1.5 rounded border border-industrial-700 text-zinc-400" onClick={onDelete}>Delete</button>
    </div>
  </div>
);
