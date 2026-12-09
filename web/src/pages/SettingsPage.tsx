import React, { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  Bell,
  CheckCircle2,
  KeyRound,
  RotateCcw,
  Save,
  Settings as SettingsIcon,
  Shield,
  Trash2,
  Waypoints,
} from 'lucide-react';
import {
  api,
  getStoredGatewaySecret,
  getStoredOperator,
  setStoredGatewaySecret,
  setStoredOperator,
} from '../lib/api';
import { ConfirmDialog } from '../components/ConfirmDialog';
import { ThemePicker } from '../components/ThemePicker';
import { ProfileTelemetryForm } from '../components/ProfileTelemetryForm';
import { HostTunnelFields, JumpHostsField, MeshScopeFields, ProfileTelemetryFields, ProfileTunnelFields, SshBastionFields } from '../components/ProfileConnectFields';
import {
  applyPrimaryConnect,
  architectureFromPrimary,
  listPrimaryConnectOptions,
  resolvePrimaryInfraId,
} from '../lib/primaryConnect';
import { profileInfraId } from '../lib/connectedEnvironments';
import UI from '../generated/ui-constants.json';

type SettingsDoc = Record<string, any>;

const RAILS = [
  'session',
  'ai',
  'policy',
  'batches',
  'maintenance',
  'connect',
  'notifications',
] as const;

type RailId = (typeof RAILS)[number];

// [key, label, min, max, default, help]; the server validates the same bounds (BatchSettings)
const BATCH_FIELDS: [string, string, number, number, number, string][] = [
  ['max_parallel_faults', 'Faults per parallel stage', 1, 20, 3, 'Faults one stage may run at once, each on a different service'],
  ['max_stages', 'Stages per batch', 1, 50, 10, 'Stages run one after another, in Kubernetes batches and Bare Metal scenarios alike'],
  ['max_batch_seconds', 'Longest batch (seconds)', 60, 7200, 900, 'All stages plus the gaps between them'],
  ['default_gap_seconds', 'Default gap between stages (seconds)', 0, 300, 30, 'Used for a new batch; each batch can change it'],
  ['max_memory_mib', 'Largest memory stress (MiB)', 64, 65536, 4096, 'Memory stress beyond the pod limit kills the pod'],
  ['max_latency_ms', 'Largest network latency (ms)', 1, 60000, 5000, 'Latency plus jitter of one network latency fault'],
  ['max_loss_percent', 'Largest packet loss (%)', 1, 100, 50, 'Share of packets one packet loss fault may drop'],
  ['max_cpu_percent', 'Largest CPU stress (%)', 1, 100, 100, 'CPU load of the stress worker, percent of one core'],
];

// The server's architectures without serverless (no UCAL map; Settings Save would fail silently) and unknown.
const ARCHITECTURES = UI.architectures.filter((a) => a !== 'serverless' && a !== 'unknown');

const P0 = new Set(['microservices', 'modular_monolith']);

type ConnectDriverTab =
  | 'kubernetes'
  | 'docker'
  | 'broker'
  | 'toxiproxy'
  | 'bare_metal'
  | 'cloud_vm'
  | 'serverless';

function obsUrl(settings: SettingsDoc, tool: string): string {
  const obs = settings.hints?.observability;
  if (!Array.isArray(obs)) return '';
  const hit = obs.find((h) => String(h?.tool || '').toLowerCase() === tool);
  return hit?.url ? String(hit.url) : '';
}

function tierOf(arch: string): 'P0' | 'P1' {
  return P0.has(arch) ? 'P0' : 'P1';
}

function newProfileId(): string {
  return Math.random().toString(16).slice(2, 14).padEnd(12, '0');
}

type NamedConnectDriver = 'kubernetes' | 'docker' | 'broker' | 'toxiproxy' | 'host';

const DRIVER_SINGLETON_KEYS: Record<NamedConnectDriver, string[]> = {
  kubernetes: ['kubeconfig', 'context', 'default_namespace'],
  docker: ['host', 'compose_file', 'project_name'],
  broker: ['type', 'bootstrap', 'admin_api_url', 'schema_registry_url'],
  toxiproxy: ['api_url'],
  host: ['hostname', 'user', 'port', 'key_path', 'environment'],
};

const DRIVER_DEFAULT_NAME: Record<NamedConnectDriver, string> = {
  kubernetes: 'Default kubernetes',
  docker: 'Default docker',
  broker: 'Default broker',
  toxiproxy: 'Default toxiproxy',
  host: 'Default host',
};

function syncSingletonFromActive(
  connect: Record<string, any>,
  driver: NamedConnectDriver,
  active: Record<string, any>
): void {
  if (driver === 'kubernetes') {
    connect.kubernetes = {
      kubeconfig: active.kubeconfig || '',
      context: active.context || '',
      default_namespace: active.default_namespace || 'default',
    };
  } else if (driver === 'docker') {
    connect.docker = {
      host: active.host || '',
      compose_file: active.compose_file || '',
      project_name: active.project_name || '',
    };
  } else if (driver === 'broker') {
    connect.broker = {
      type: active.type || '',
      bootstrap: active.bootstrap || '',
      admin_api_url: active.admin_api_url || '',
      schema_registry_url: active.schema_registry_url || '',
    };
  } else if (driver === 'toxiproxy') {
    connect.toxiproxy = { api_url: active.api_url || '' };
  } else if (driver === 'host') {
    connect.host = {
      hostname: active.hostname || '',
      user: active.user || '',
      port: active.port ?? 22,
      key_path: active.key_path || '',
      environment: active.environment || 'bare_metal',
    };
  }
}

function blankProfileRow(driver: NamedConnectDriver, n: number, envKind?: string): Record<string, unknown> {
  const id = newProfileId();
  if (driver === 'kubernetes') {
    return {
      profile_id: id,
      name: `kube profile ${n}`,
      is_legacy_singleton: false,
      kubeconfig: '',
      context: '',
      default_namespace: 'default',
      architecture: 'microservices',
    };
  }
  if (driver === 'docker') {
    return {
      profile_id: id,
      name: `docker profile ${n}`,
      is_legacy_singleton: false,
      host: '',
      compose_file: '',
      project_name: '',
      architecture: 'microservices',
    };
  }
  if (driver === 'broker') {
    return {
      profile_id: id,
      name: `broker profile ${n}`,
      is_legacy_singleton: false,
      type: 'kafka',
      bootstrap: '',
      admin_api_url: '',
      schema_registry_url: '',
      architecture: 'event_driven',
    };
  }
  if (driver === 'toxiproxy') {
    return {
      profile_id: id,
      name: `toxiproxy profile ${n}`,
      is_legacy_singleton: false,
      api_url: '',
      architecture: 'client_server',
    };
  }
  return {
    profile_id: id,
    name: envKind === 'cloud_vm' ? `cloud vm ${n}` : `bare host ${n}`,
    is_legacy_singleton: false,
    hostname: '',
    user: '',
    port: 22,
    key_path: '',
    environment: envKind || 'bare_metal',
    architecture: 'microservices',
  };
}

/** MS-D3a: ensure *_profiles exists (migrate singleton client-side for form edit). */
function ensureDriverProfiles(
  settings: SettingsDoc,
  driver: NamedConnectDriver,
  singletonKeys?: string[],
  defaultName?: string
): SettingsDoc {
  const keys = singletonKeys || DRIVER_SINGLETON_KEYS[driver];
  const connect = { ...(settings.connect || {}) };
  const key = `${driver}_profiles`;
  const activeKey = `active_${driver}_profile_id`;
  // MODIFIED: explicit [] after Remove must not resurrect from singleton defaults
  const rawProfiles = connect[key];
  let profiles = Array.isArray(rawProfiles) ? [...rawProfiles] : [];
  if (!Array.isArray(rawProfiles)) {
    const sing = connect[driver] || {};
    const has = keys.some((k) => sing[k] !== undefined && sing[k] !== null && String(sing[k]).trim() !== '');
    if (has) {
      const id = newProfileId();
      const row: Record<string, unknown> = {
        profile_id: id,
        name:
          (driver === 'kubernetes' && sing.context) ||
          defaultName ||
          DRIVER_DEFAULT_NAME[driver],
        is_legacy_singleton: true,
      };
      for (const k of keys) {
        if (k === 'default_namespace') row[k] = sing[k] || 'default';
        else if (k === 'port') row[k] = sing[k] ?? 22;
        else if (k === 'environment') row[k] = sing[k] || 'bare_metal';
        else row[k] = sing[k] ?? '';
      }
      profiles = [row];
      connect[activeKey] = id;
    }
  }
  connect[key] = profiles;
  return { ...settings, connect };
}

function patchDriverProfile(
  settings: SettingsDoc,
  driver: NamedConnectDriver,
  profileId: string,
  patch: Record<string, unknown>
): SettingsDoc {
  let next = ensureDriverProfiles(settings, driver);
  const connect = { ...(next.connect || {}) };
  const key = `${driver}_profiles`;
  const profiles = (connect[key] || []).map((p: Record<string, unknown>) =>
    p.profile_id === profileId ? { ...p, ...patch } : p
  );
  connect[key] = profiles;
  const activeId = connect[`active_${driver}_profile_id`];
  const active = profiles.find((p: Record<string, unknown>) => p.profile_id === activeId) || profiles[0];
  if (active) {
    connect[`active_${driver}_profile_id`] = active.profile_id;
    syncSingletonFromActive(connect, driver, active);
  }
  return { ...next, connect };
}

function addDriverProfile(
  settings: SettingsDoc,
  driver: NamedConnectDriver,
  envKind?: string
): SettingsDoc {
  let next = ensureDriverProfiles(settings, driver);
  const connect = { ...(next.connect || {}) };
  const key = `${driver}_profiles`;
  const profiles = [...(connect[key] || [])];
  const row = blankProfileRow(driver, profiles.length + 1, envKind);
  profiles.push(row);
  if (profiles.length > 1) {
    const hasLegacy = profiles.some((p) => p.is_legacy_singleton);
    if (!hasLegacy) profiles[0].is_legacy_singleton = true;
    profiles[profiles.length - 1].is_legacy_singleton = false;
  } else {
    profiles[0].is_legacy_singleton = true;
  }
  connect[key] = profiles;
  if (!connect[`active_${driver}_profile_id`]) {
    connect[`active_${driver}_profile_id`] = row.profile_id;
  }
  return { ...next, connect };
}

function clearDriverSingleton(connect: Record<string, any>, driver: NamedConnectDriver): void {
  if (driver === 'kubernetes') {
    connect.kubernetes = { kubeconfig: '', context: '', default_namespace: 'default' };
  } else if (driver === 'docker') {
    connect.docker = { host: '', compose_file: '', project_name: '' };
  } else if (driver === 'broker') {
    connect.broker = { type: '', bootstrap: '', admin_api_url: '', schema_registry_url: '' };
  } else if (driver === 'toxiproxy') {
    connect.toxiproxy = { api_url: '' };
  } else if (driver === 'host') {
    connect.host = { hostname: '', user: '', port: 22, key_path: '', environment: 'bare_metal' };
  }
}

function removeDriverProfile(
  settings: SettingsDoc,
  driver: NamedConnectDriver,
  profileId: string
): SettingsDoc {
  const connect = { ...(settings.connect || {}) };
  const key = `${driver}_profiles`;
  let profiles = [...(connect[key] || [])].filter(
    (p: Record<string, unknown>) => p.profile_id !== profileId
  );
  if (profiles.length === 1) profiles[0] = { ...profiles[0], is_legacy_singleton: true };
  connect[key] = profiles;
  const activeKey = `active_${driver}_profile_id`;
  if (connect[activeKey] === profileId) {
    connect[activeKey] = profiles[0]?.profile_id || null;
  }
  // MODIFIED: allow removing last profile — clear singleton so ensure* does not resurrect it
  if (!profiles.length) {
    connect[activeKey] = null;
    clearDriverSingleton(connect, driver);
    return { ...settings, connect };
  }
  return patchDriverProfile(
    { ...settings, connect },
    driver,
    connect[activeKey] || profiles[0]?.profile_id || '',
    {}
  );
}

function setActiveDriverProfile(
  settings: SettingsDoc,
  driver: NamedConnectDriver,
  profileId: string
): SettingsDoc {
  const connect = { ...(settings.connect || {}) };
  connect[`active_${driver}_profile_id`] = profileId;
  const patched = patchDriverProfile({ ...settings, connect }, driver, profileId, {});
  return applyPrimaryConnect(patched, profileInfraId(driver, profileId));
}

/** Same coupling as chaosgen.config.connect_routing.sync_inject_from_connect. */
function mirrorInjectFromConnect(settings: SettingsDoc): SettingsDoc {
  const k = settings.connect?.kubernetes || {};
  if (!k.kubeconfig && !k.context && !k.default_namespace) return settings;
  const inject = { ...(settings.inject || {}) };
  if (k.kubeconfig) inject.kubeconfig = k.kubeconfig;
  if (k.context) inject.context = k.context;
  if (k.default_namespace) inject.default_namespace = k.default_namespace;
  if (k.kubeconfig || k.context) inject.enabled = true;
  return { ...settings, inject };
}

function ConnectField({
  label,
  value,
  onChange,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <label className="block text-zinc-400">
      {label}
      <input
        type="text"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="mt-1 w-full rounded border border-industrial-800 bg-industrial-950 px-3 py-1.5 text-zinc-200"
      />
    </label>
  );
}

export const SettingsPage: React.FC = () => {
  const queryClient = useQueryClient();
  const [rail, setRail] = useState<RailId>('session');
  const [formSettings, setFormSettings] = useState<SettingsDoc>({});
  // MODIFIED: keep invalid role edits local until Save validates the full map.
  const [targetRolesDraft, setTargetRolesDraft] = useState('{}');
  const [saveSuccess, setSaveSuccess] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [sweepResult, setSweepResult] = useState<string | null>(null);
  const [sweepDialogOpen, setSweepDialogOpen] = useState(false);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [operatorName, setOperatorName] = useState(getStoredOperator);
  const [gatewaySecret, setGatewaySecret] = useState(getStoredGatewaySecret);
  const [localCredsSaved, setLocalCredsSaved] = useState(false);
  const [connectProbe, setConnectProbe] = useState<string | null>(null);
  const [brokerUse, setBrokerUse] = useState<'bootstrap' | 'admin'>('bootstrap');
  const [connectDriverTab, setConnectDriverTab] = useState<ConnectDriverTab>('kubernetes');
  // --- START MODIFICATION ---
  // MS-LLM Settings UI: secrets drafts + AI probe
  const [ollamaUrlDraft, setOllamaUrlDraft] = useState('');
  const [openaiBaseDraft, setOpenaiBaseDraft] = useState('');
  const [openaiKeyDraft, setOpenaiKeyDraft] = useState('');
  const [anthropicKeyDraft, setAnthropicKeyDraft] = useState('');
  const [groqKeyDraft, setGroqKeyDraft] = useState('');
  const [secretsMsg, setSecretsMsg] = useState<string | null>(null);
  const [aiCheckMsg, setAiCheckMsg] = useState<string | null>(null);
  // --- END MODIFICATION ---

  const { data: settingsData, isLoading } = useQuery({
    queryKey: ['settings'],
    queryFn: api.getSettings,
  });

  // Server-side check of each saved Bare Metal telemetry block (ready, or what is still missing).
  const { data: systemsData } = useQuery({
    queryKey: ['system-profiles'],
    queryFn: api.listSystemProfiles,
    enabled: rail === 'connect',
    retry: false,
  });

  const { data: secretsData } = useQuery({
    queryKey: ['secrets'],
    queryFn: api.getSecrets,
    enabled: rail === 'ai',
  });

  useEffect(() => {
    if (settingsData?.settings) {
      setFormSettings(settingsData.settings);
      setTargetRolesDraft(JSON.stringify((settingsData.settings as SettingsDoc).safety?.target_roles || {}, null, 2));
    }
  }, [settingsData]);

  useEffect(() => {
    if (!secretsData?.secrets) return;
    const byKey = Object.fromEntries(secretsData.secrets.map((s) => [s.key, s]));
    setOllamaUrlDraft(byKey.OLLAMA_URL?.value || '');
    setOpenaiBaseDraft(byKey.OPENAI_BASE_URL?.value || '');
    setOpenaiKeyDraft('');
    setAnthropicKeyDraft('');
    setGroqKeyDraft('');
  }, [secretsData]);

  const updateMutation = useMutation({
    mutationFn: (updated: Record<string, unknown>) => api.updateSettings(updated),
    onSuccess: () => {
      setSaveSuccess(true);
      setSaveError(null);
      queryClient.invalidateQueries({ queryKey: ['settings'] });
      queryClient.invalidateQueries({ queryKey: ['system-profiles'] });
      setTimeout(() => setSaveSuccess(false), 4000);
    },
    onError: (err: Error) => setSaveError(err.message || 'Failed to save settings'),
  });

  const secretsMutation = useMutation({
    mutationFn: (body: Record<string, string>) => api.putSecrets(body),
    onSuccess: () => {
      setSecretsMsg('Secrets saved.');
      queryClient.invalidateQueries({ queryKey: ['secrets'] });
      setTimeout(() => setSecretsMsg(null), 4000);
    },
    onError: (err: Error) => setSecretsMsg(err.message || 'Failed to save secrets'),
  });

  const aiCheckMutation = useMutation({
    mutationFn: () => api.checkAi(),
    onSuccess: (res) => {
      setAiCheckMsg(
        `${res.ok ? 'ok' : 'fail'} provider=${res.provider}` +
          (res.model ? ` model=${res.model}` : '') +
          (res.base_url ? ` base_url=${res.base_url}` : '') +
          ` — ${res.message}`
      );
    },
    onError: (err: Error) => setAiCheckMsg(err.message || 'AI check failed'),
  });

  const probeMutation = useMutation({
    mutationFn: async (req: {
      driver: NamedConnectDriver;
      profileId: string;
      use?: 'bootstrap' | 'admin';
    }) => {
      // Activate + Save then probe — form draft becomes the saved target (no URL override).
      const next = mirrorInjectFromConnect(
        setActiveDriverProfile(formSettings, req.driver, req.profileId)
      );
      setFormSettings(next);
      await api.updateSettings(next);
      if (req.driver === 'kubernetes') return api.testConnectKubernetes();
      if (req.driver === 'docker') return api.testConnectDocker();
      if (req.driver === 'broker') return api.testConnectBroker(req.use || brokerUse);
      if (req.driver === 'toxiproxy') return api.testConnectToxiproxy();
      return api.testConnectHost({ profile_id: req.profileId });
    },
    onSuccess: (res) => setConnectProbe(`${res.ok ? 'ok' : 'fail'} ${res.target}: ${res.message}`),
    onError: (err: Error) => setConnectProbe(err.message || 'probe failed'),
  });

  const sweepMutation = useMutation({
    mutationFn: () => api.sweepOrphans(3600),
    onSuccess: (res) => {
      setSweepDialogOpen(false);
      setSweepResult(`Successfully swept ${res.removed_count} orphaned resource(s).`);
      queryClient.invalidateQueries({ queryKey: ['audit'] });
      setTimeout(() => setSweepResult(null), 5000);
    },
    onError: (err: Error) => {
      alert(`Orphan sweep failed: ${err.message}`);
    },
  });

  const handleSave = (e: React.FormEvent) => {
    e.preventDefault();
    // MODIFIED: reject malformed or unscoped role mappings before persisting.
    let roles: Record<string, string>;
    try {
      const parsed: unknown = JSON.parse(targetRolesDraft);
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
        throw new Error('Target roles must be a JSON object.');
      }
      roles = parsed as Record<string, string>;
      for (const [key, role] of Object.entries(roles)) {
        if (!key.trim() || !['application', 'experiment_subject', 'traffic_source', 'observability', 'infrastructure'].includes(role)) {
          throw new Error(`Invalid target role entry: ${key}`);
        }
      }
    } catch (error) {
      setSaveError(error instanceof Error ? error.message : 'Invalid target roles JSON');
      return;
    }
    const next = mirrorInjectFromConnect({
      ...formSettings,
      safety: { ...formSettings.safety, target_roles: roles },
    });
    setFormSettings(next);
    updateMutation.mutate(next);
  };

  const handleSaveLocalCreds = () => {
    setStoredOperator(operatorName);
    setStoredGatewaySecret(gatewaySecret);
    setLocalCredsSaved(true);
    setTimeout(() => setLocalCredsSaved(false), 3000);
  };

  const primaryOptions = listPrimaryConnectOptions(formSettings);
  const primaryInfraId = resolvePrimaryInfraId(formSettings);
  const archFromProfile = architectureFromPrimary(formSettings) || 'microservices';
  const prom = obsUrl(formSettings, 'prometheus');
  const loki = obsUrl(formSettings, 'loki');

  return (
    <div className="mx-auto max-w-6xl space-y-4 p-6 text-xs">
      <div className="rounded-lg border border-industrial-800 bg-industrial-900 p-5">
        <div className="flex items-center gap-2">
          <SettingsIcon className="h-5 w-5 text-zinc-300" />
          <h1 className="text-lg font-bold tracking-tight text-zinc-100">
            Configuration &amp; governance settings
          </h1>
        </div>
        <p className="mt-1 max-w-2xl text-xs text-zinc-400">
          Lab console settings. One Save writes the full document via PUT /v1/settings. Session
          credentials are not server settings.
        </p>
      </div>

      {saveSuccess && (
        <div className="flex items-center gap-2 rounded border border-survived-border bg-survived-muted p-3 text-survived">
          <CheckCircle2 className="h-4 w-4" />
          <span>Configuration saved and orchestrator reloaded successfully.</span>
        </div>
      )}
      {saveError && (
        <div className="flex items-center gap-2 rounded border border-collapsed-border bg-collapsed-muted p-3 text-collapsed">
          <AlertTriangle className="h-4 w-4" />
          <span>{saveError}</span>
        </div>
      )}
      {sweepResult && (
        <div className="flex items-center gap-2 rounded border border-blue-700 bg-blue-950/80 p-3 text-blue-300">
          <CheckCircle2 className="h-4 w-4" />
          <span>{sweepResult}</span>
        </div>
      )}
      {localCredsSaved && (
        <div className="flex items-center gap-2 rounded border border-survived-border bg-survived-muted p-3 text-survived">
          <CheckCircle2 className="h-4 w-4" />
          <span>Browser credentials saved (operator → localStorage; gateway secret → sessionStorage).</span>
        </div>
      )}

      <div className="grid gap-4 md:grid-cols-[200px_1fr]">
        <nav className="space-y-1 rounded-lg border border-industrial-800 bg-industrial-900 p-2" aria-label="Settings sections">
          {RAILS.map((id) => (
            <button
              key={id}
              type="button"
              onClick={() => setRail(id)}
              className={`w-full rounded px-3 py-2 text-left text-[11px] uppercase tracking-wider ${
                rail === id ? 'bg-industrial-800 text-zinc-100' : 'text-zinc-500 hover:bg-industrial-850 hover:text-zinc-300'
              }`}
            >
              {id}
            </button>
          ))}
        </nav>

        <div className="space-y-4">
          {rail === 'session' && (
            <section className="space-y-4 rounded-lg border border-industrial-800 bg-industrial-900 p-5">
              <h2 className="flex items-center gap-2 border-b border-industrial-800 pb-2 text-section text-zinc-100">
                <KeyRound aria-hidden="true" className="h-4 w-4 text-zinc-500" />
                Session — browser only
              </h2>
              <p className="text-[11px] text-zinc-500">
                These values are not written by Save configuration and are not returned by GET /v1/settings.
                Operator name stays in localStorage. Gateway secret stays in sessionStorage and clears when the tab closes.
              </p>
              <ThemePicker />
              <div className="grid gap-4 md:grid-cols-2">
                <label className="block text-zinc-400">
                  Operator Name (X-Operator-Name)
                  <input
                    type="text"
                    value={operatorName}
                    onChange={(e) => setOperatorName(e.target.value)}
                    data-testid="operator-name-input"
                    className="mt-1 w-full rounded border border-industrial-800 bg-industrial-950 px-3 py-1.5 text-zinc-200"
                    placeholder="Operator name"
                  />
                </label>
                <label className="block text-zinc-400">
                  Gateway Secret (X-Gateway-Secret)
                  <input
                    type="password"
                    value={gatewaySecret}
                    onChange={(e) => setGatewaySecret(e.target.value)}
                    autoComplete="off"
                    className="mt-1 w-full rounded border border-industrial-800 bg-industrial-950 px-3 py-1.5 text-zinc-200"
                    placeholder="optional unless server enforces"
                  />
                </label>
              </div>
              <div className="flex justify-end">
                <button
                  type="button"
                  onClick={handleSaveLocalCreds}
                  className="rounded border border-industrial-700 bg-industrial-850 px-4 py-2 text-zinc-200"
                >
                  Save Browser Credentials
                </button>
              </div>
            </section>
          )}

          {isLoading ? (
            <div className="p-12 text-center text-zinc-500">Loading settings...</div>
          ) : (
            <form onSubmit={handleSave} className="space-y-4">
              {rail === 'ai' && (
                <div className="space-y-4" data-testid="settings-ai-rail">
                  <section className="space-y-4 rounded-lg border border-industrial-800 bg-industrial-900 p-5">
                    <h2 className="border-b border-industrial-800 pb-2 text-section text-zinc-100">
                      Local Ollama
                    </h2>
                    <p className="text-[11px] text-zinc-500">
                      URL persists via PUT /v1/secrets (OLLAMA_URL), not settings.yaml.
                    </p>
                    <label className="block text-zinc-400">
                      Ollama URL
                      <input
                        value={ollamaUrlDraft}
                        onChange={(e) => setOllamaUrlDraft(e.target.value)}
                        placeholder="http://localhost:11434"
                        className="mt-1 w-full rounded border border-industrial-800 bg-industrial-950 px-3 py-1.5 text-zinc-200"
                      />
                    </label>
                  </section>

                  <section className="space-y-4 rounded-lg border border-industrial-800 bg-industrial-900 p-5">
                    <h2 className="border-b border-industrial-800 pb-2 text-section text-zinc-100">
                      Cloud LLM Providers
                    </h2>
                    <p className="text-[11px] text-zinc-500">
                      Keys show as set/unset from the secrets file. Leave blank to keep the
                      existing key; paste a new value to replace.
                    </p>
                    <label className="block text-zinc-400">
                      OpenAI API Key
                      <input
                        type="password"
                        autoComplete="off"
                        value={openaiKeyDraft}
                        onChange={(e) => setOpenaiKeyDraft(e.target.value)}
                        placeholder={
                          secretsData?.secrets?.find((s) => s.key === 'OPENAI_API_KEY')?.is_set
                            ? '•••••••• (set — paste to replace)'
                            : 'Not set'
                        }
                        className="mt-1 w-full rounded border border-industrial-800 bg-industrial-950 px-3 py-1.5 text-zinc-200"
                      />
                    </label>
                    <label className="block text-zinc-400">
                      OpenAI Base URL
                      <input
                        value={openaiBaseDraft}
                        onChange={(e) => setOpenaiBaseDraft(e.target.value)}
                        placeholder="https://api.openai.com/v1 (optional)"
                        className="mt-1 w-full rounded border border-industrial-800 bg-industrial-950 px-3 py-1.5 text-zinc-200"
                      />
                    </label>
                    <label className="block text-zinc-400">
                      Anthropic API Key
                      <input
                        type="password"
                        autoComplete="off"
                        value={anthropicKeyDraft}
                        onChange={(e) => setAnthropicKeyDraft(e.target.value)}
                        placeholder={
                          secretsData?.secrets?.find((s) => s.key === 'ANTHROPIC_API_KEY')?.is_set
                            ? '•••••••• (set — paste to replace)'
                            : 'Not set'
                        }
                        className="mt-1 w-full rounded border border-industrial-800 bg-industrial-950 px-3 py-1.5 text-zinc-200"
                      />
                    </label>
                    <label className="block text-zinc-400">
                      Groq API Key
                      <input
                        type="password"
                        autoComplete="off"
                        value={groqKeyDraft}
                        onChange={(e) => setGroqKeyDraft(e.target.value)}
                        placeholder={
                          secretsData?.secrets?.find((s) => s.key === 'GROQ_API_KEY')?.is_set
                            ? '•••••••• (set — paste to replace)'
                            : 'Not set'
                        }
                        className="mt-1 w-full rounded border border-industrial-800 bg-industrial-950 px-3 py-1.5 text-zinc-200"
                      />
                    </label>
                    <button
                      type="button"
                      disabled={secretsMutation.isPending}
                      onClick={() => {
                        const body: Record<string, string> = {
                          OLLAMA_URL: ollamaUrlDraft,
                          OPENAI_BASE_URL: openaiBaseDraft,
                          OPENAI_API_KEY: openaiKeyDraft,
                          ANTHROPIC_API_KEY: anthropicKeyDraft,
                          GROQ_API_KEY: groqKeyDraft,
                        };
                        secretsMutation.mutate(body);
                      }}
                      className="rounded border border-cyan-800 px-3 py-1.5 text-cyan-300"
                    >
                      Save secrets
                    </button>
                    {secretsMsg && <p className="text-[11px] text-zinc-400">{secretsMsg}</p>}
                  </section>

                  <section className="space-y-4 rounded-lg border border-industrial-800 bg-industrial-900 p-5">
                    <h2 className="border-b border-industrial-800 pb-2 text-section text-zinc-100">
                      Active AI Advisor
                    </h2>
                    <p className="text-[11px] text-zinc-500">
                      Provider and model persist on Save configuration (PUT /v1/settings). Changing
                      provider does not auto-overwrite the model field.
                    </p>
                    <div className="grid gap-4 md:grid-cols-2">
                      <label className="block text-zinc-400">
                        LLM Provider
                        <select
                          value={
                            ['ollama', 'openai', 'anthropic', 'groq'].includes(
                              String(formSettings.llm_provider || '')
                            )
                              ? formSettings.llm_provider
                              : formSettings.llm_provider === 'claude'
                                ? 'anthropic'
                                : 'ollama'
                          }
                          onChange={(e) =>
                            setFormSettings({ ...formSettings, llm_provider: e.target.value })
                          }
                          className="mt-1 w-full rounded border border-industrial-800 bg-industrial-950 px-3 py-1.5 text-zinc-200"
                        >
                          <option value="ollama">Ollama (Local)</option>
                          <option value="openai">OpenAI</option>
                          <option value="anthropic">Anthropic</option>
                          <option value="groq">Groq</option>
                        </select>
                      </label>
                      <label className="block text-zinc-400">
                        Model Slug / Identifier
                        <input
                          value={formSettings.llm_model || ''}
                          onChange={(e) =>
                            setFormSettings({ ...formSettings, llm_model: e.target.value })
                          }
                          placeholder={
                            ({
                              ollama: 'e.g. llama3.2:3b',
                              openai: 'e.g. gpt-4o',
                              anthropic: 'e.g. claude-haiku-4-5',
                              groq: 'e.g. llama3-8b-8192',
                            } as Record<string, string>)[
                              String(formSettings.llm_provider || 'ollama') === 'claude'
                                ? 'anthropic'
                                : String(formSettings.llm_provider || 'ollama')
                            ] || 'model id'
                          }
                          className="mt-1 w-full rounded border border-industrial-800 bg-industrial-950 px-3 py-1.5 text-zinc-200"
                        />
                      </label>
                    </div>
                    <button
                      type="button"
                      disabled={aiCheckMutation.isPending}
                      onClick={() => aiCheckMutation.mutate()}
                      className="rounded border border-cyan-800 px-3 py-1.5 text-cyan-300"
                    >
                      Test connection
                    </button>
                    {aiCheckMsg && (
                      <p className="text-[11px] text-zinc-400" data-testid="ai-check-result">
                        {aiCheckMsg}
                      </p>
                    )}
                    <label className="flex items-center gap-2 text-zinc-400">
                      <input
                        type="checkbox"
                        checked={showAdvanced}
                        onChange={(e) => setShowAdvanced(e.target.checked)}
                      />
                      Show advanced settings (developer mode)
                    </label>
                    {showAdvanced && (
                      <label className="flex items-center gap-2 text-zinc-300">
                        <input
                          type="checkbox"
                          checked={Boolean(formSettings.developer_mode)}
                          onChange={(e) =>
                            setFormSettings({ ...formSettings, developer_mode: e.target.checked })
                          }
                        />
                        Enable advanced tuning & verbose debug logs
                      </label>
                    )}
                  </section>
                </div>
              )}

              {rail === 'policy' && (
                <section className="space-y-4 rounded-lg border border-industrial-800 bg-industrial-900 p-5">
                  <h2 className="flex items-center gap-2 border-b border-industrial-800 pb-2 text-section text-zinc-100">
                    <Shield aria-hidden="true" className="h-4 w-4 text-zinc-500" />
                    Safety Policy & Blast Radius Limits
                  </h2>
                  <label className="block text-zinc-400">
                    Default Operator Name (Audit Actor)
                    <input
                      value={formSettings.operator_name || ''}
                      onChange={(e) => setFormSettings({ ...formSettings, operator_name: e.target.value })}
                      className="mt-1 w-full rounded border border-industrial-800 bg-industrial-950 px-3 py-1.5 text-zinc-200"
                      placeholder="e.g. lead-sre"
                    />
                  </label>
                  <div className="grid gap-4 md:grid-cols-2">
                    <label className="block text-zinc-400">
                      Max Services Per Suite
                      <input
                        type="number"
                        min={1}
                        max={10}
                        value={formSettings.safety?.max_services_per_suite || 3}
                        onChange={(e) =>
                          setFormSettings({
                            ...formSettings,
                            safety: {
                              ...formSettings.safety,
                              max_services_per_suite: Number(e.target.value),
                            },
                          })
                        }
                        className="mt-1 w-full rounded border border-industrial-800 bg-industrial-950 px-3 py-1.5 text-zinc-200"
                      />
                    </label>
                    <label className="block text-zinc-400">
                      Max Affected Nodes
                      <input
                        type="number"
                        min={1}
                        max={20}
                        value={formSettings.safety?.max_affected_nodes || 3}
                        onChange={(e) =>
                          setFormSettings({
                            ...formSettings,
                            safety: {
                              ...formSettings.safety,
                              max_affected_nodes: Number(e.target.value),
                            },
                          })
                        }
                        className="mt-1 w-full rounded border border-industrial-800 bg-industrial-950 px-3 py-1.5 text-zinc-200"
                      />
                    </label>
                  </div>
                  <label className="block text-zinc-400">
                    Inject backend
                    <select
                      aria-label="Inject backend"
                      value={formSettings.inject?.chaos_backend || 'chaosmesh'}
                      onChange={(e) =>
                        setFormSettings({ ...formSettings, inject: { ...formSettings.inject, chaos_backend: e.target.value } })
                      }
                      className="mt-1 w-full rounded border border-industrial-800 bg-industrial-950 px-3 py-1.5 text-zinc-200"
                    >
                      <option value="chaosmesh">Chaos Mesh (every fault)</option>
                      <option value="delete_pod">Delete pod (pod kill only; no pod failure or container kill)</option>
                    </select>
                    <span className="mt-1 block text-xs text-zinc-500">
                      How pod kill runs. Delete pod removes the pod with the Kubernetes API and needs no Chaos Mesh; faults that only Chaos Mesh can do are then refused at Check.
                    </span>
                  </label>
                  <label className="block text-zinc-400">
                    Workload roles for chaos targets
                    <textarea
                      value={targetRolesDraft}
                      onChange={(event) => setTargetRolesDraft(event.target.value)}
                      rows={5}
                      spellCheck={false}
                      className="mt-1 w-full rounded border border-industrial-800 bg-industrial-950 px-3 py-2 font-mono text-xs text-zinc-200"
                      aria-label="Workload roles for chaos targets"
                    />
                    <span className="mt-1 block text-xs text-zinc-500">
                      Use JSON keys like {primaryInfraId && primaryInfraId !== 'all' ? primaryInfraId : 'connect-kubernetes:profile-id'}|default/cartservice. Application and explicit experiment_subject roles can enter live chaos approval.
                    </span>
                  </label>
                </section>
              )}

              {rail === 'batches' && (
                <section className="space-y-4 rounded-lg border border-industrial-800 bg-industrial-900 p-5" data-testid="batch-settings">
                  <h2 className="border-b border-industrial-800 pb-2 text-section text-zinc-100">
                    Batch limits
                  </h2>
                  <p className="text-xs text-zinc-500">
                    Check refuses a batch over these limits. Raising them widens the blast radius of one batch.
                  </p>
                  <div className="grid gap-4 md:grid-cols-2">
                    {BATCH_FIELDS.map(([key, label, min, max, fallback, help]) => (
                      <label key={key} className="block text-zinc-400">
                        {label}
                        <input
                          type="number"
                          min={min}
                          max={max}
                          aria-label={label}
                          value={formSettings.batch?.[key] ?? fallback}
                          onChange={(e) =>
                            setFormSettings({ ...formSettings, batch: { ...formSettings.batch, [key]: Number(e.target.value) } })
                          }
                          className="mt-1 w-full rounded border border-industrial-800 bg-industrial-950 px-3 py-1.5 text-zinc-200"
                        />
                        <span className="mt-1 block text-xs text-zinc-500">{help} ({min} to {max})</span>
                      </label>
                    ))}
                    <div className="block text-zinc-400">
                      Longest step
                      <div className="mt-1 rounded border border-industrial-800 bg-industrial-950 px-3 py-1.5 text-zinc-500">120 s</div>
                      <span className="mt-1 block text-xs text-zinc-500">Fixed: the orchestrator waits at most this long before it verifies and cleans up.</span>
                    </div>
                  </div>
                </section>
              )}

              {rail === 'maintenance' && (
                <section className="space-y-4 rounded-lg border border-industrial-800 bg-industrial-900 p-5">
                  <h2 className="border-b border-industrial-800 pb-2 text-section text-zinc-100">
                    Maintenance & Resource Garbage Collection
                  </h2>
                  <div className="flex items-center justify-between rounded border border-industrial-800 bg-industrial-950 p-3.5">
                    <div>
                      <div className="font-semibold text-zinc-200">Sweep Orphaned Chaos Resources</div>
                      <div className="mt-0.5 text-[11px] text-zinc-500">
                        Existing POST /v1/orphan-sweep. Not part of Save configuration.
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => setSweepDialogOpen(true)}
                      disabled={sweepMutation.isPending}
                      className="flex items-center gap-1.5 rounded border border-industrial-700 bg-industrial-850 px-3.5 py-1.5 text-zinc-300"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      Trigger Sweep
                    </button>
                  </div>
                </section>
              )}

              {rail === 'connect' && (
                <section className="space-y-4 rounded-lg border border-industrial-800 bg-industrial-900 p-5" data-testid="connect-forms">
                  <h2 className="flex items-center gap-2 border-b border-industrial-800 pb-2 text-section text-zinc-100">
                    <Waypoints className="h-4 w-4" />
                    Connect
                  </h2>
                  <p className="text-[11px] text-zinc-500">
                    MS-D3a: save multiple named profiles of the same driver (e.g. kube boutique +
                    kube hotel). The saved execution profile controls injection. Dashboard lists each profile
                    for the view filter only — G2=A serial FSM unchanged. Test uses last saved
                    selected driver profile.
                  </p>
                  <div className="space-y-2 rounded border border-industrial-800 bg-industrial-950 p-3" data-testid="lab-primary-connect">
                    <label className="block text-zinc-400">
                      Execution profile
                      <select
                        aria-label="Execution profile"
                        value={primaryInfraId || ''}
                        onChange={(e) => setFormSettings(applyPrimaryConnect(formSettings, e.target.value))}
                        className="mt-1 w-full rounded border border-industrial-800 bg-industrial-950 px-3 py-1.5 text-zinc-200"
                      >
                        {primaryOptions.length === 0 ? (
                          <option value="">No configured profile yet: add one below</option>
                        ) : (
                          primaryOptions.map((o) => (
                            <option key={o.id} value={o.id}>
                              {o.type} · {o.profileName || o.label}
                            </option>
                          ))
                        )}
                      </select>
                    </label>
                    <p className="text-[11px] text-zinc-400" data-testid="lab-ai-posture">
                      The saved execution profile is the injection target and its telemetry URLs are the default
                      Prometheus / Loki. Architecture:{' '}
                      <span className="text-zinc-200">{archFromProfile.replace(/_/g, ' ')}</span>
                      {' · '}
                      <span className={tierOf(archFromProfile) === 'P0' ? 'text-zinc-200' : 'text-recovered'}>
                        {tierOf(archFromProfile) === 'P0' ? 'P0 Live' : 'P1 Dry-run'}
                      </span>
                    </p>
                  </div>
                  {connectProbe && <p className="text-zinc-300" data-testid="connect-probe-result">{connectProbe}</p>}
                  <p className="text-[11px] text-zinc-500">
                    Per-profile <span className="text-zinc-400">Test</span> activates that profile, Saves,
                    then probes the saved target (no arbitrary URL override).
                  </p>

                  <div className="flex flex-wrap gap-1" data-testid="connect-env-matrix-tabs">
                    {(
                      [
                        ['kubernetes', 'Kubernetes'],
                        ['docker', 'Docker Compose'],
                        ['bare_metal', 'Bare Metal'],
                        ['cloud_vm', 'Cloud VM'],
                        ['broker', 'Broker'],
                        ['toxiproxy', 'Toxiproxy'],
                        ['serverless', 'Serverless'],
                      ] as [ConnectDriverTab, string][]
                    ).map(([id, label]) => (
                      <button
                        key={id}
                        type="button"
                        data-testid={`connect-tab-${id}`}
                        onClick={() => setConnectDriverTab(id)}
                        className={
                          connectDriverTab === id
                            ? 'rounded border border-cyan-600 bg-cyan-950/50 px-2 py-1 text-cyan-200'
                            : 'rounded border border-industrial-700 px-2 py-1 text-zinc-400'
                        }
                      >
                        {label}
                      </button>
                    ))}
                  </div>

                  {connectDriverTab === 'kubernetes' && (
                  <div className="space-y-3 rounded border border-industrial-800 bg-industrial-950 p-3" data-testid="kubernetes-profiles">
                    <div className="flex items-center justify-between gap-2">
                      <div className="font-semibold text-zinc-200">Kubernetes profiles</div>
                      <button
                        type="button"
                        className="rounded border border-cyan-800 px-2 py-1 text-[11px] text-cyan-300"
                        onClick={() => setFormSettings(addDriverProfile(formSettings, 'kubernetes'))}
                      >
                        Add profile
                      </button>
                    </div>
                    {(ensureDriverProfiles(formSettings, 'kubernetes', ['kubeconfig', 'context', 'default_namespace'], 'Default kubernetes')
                      .connect?.kubernetes_profiles || []).map((p: Record<string, any>) => (
                      <div key={p.profile_id} className="space-y-2 rounded border border-industrial-800 p-2" data-testid={`k8s-profile-${p.profile_id}`}>
                        <div className="flex flex-wrap items-center gap-2">
                          <ConnectField
                            label="Profile name"
                            value={String(p.name || '')}
                            onChange={(v) =>
                              setFormSettings(patchDriverProfile(formSettings, 'kubernetes', p.profile_id, { name: v }))
                            }
                          />
                          <label className="block text-zinc-400">
                            Architecture
                            <select
                              aria-label={`Architecture ${p.profile_id}`}
                              value={String(p.architecture || formSettings.hints?.architecture || 'microservices')}
                              onChange={(e) =>
                                setFormSettings(
                                  patchDriverProfile(formSettings, 'kubernetes', p.profile_id, {
                                    architecture: e.target.value,
                                  })
                                )
                              }
                              className="mt-1 w-full min-w-[10rem] rounded border border-industrial-800 bg-industrial-950 px-2 py-1.5 text-zinc-200"
                            >
                              {ARCHITECTURES.map((a) => (
                                <option key={a} value={a}>
                                  {a.replace(/_/g, ' ')}
                                </option>
                              ))}
                            </select>
                          </label>
                          <label className="flex items-center gap-1 text-[11px] text-zinc-400">
                            <input
                              type="radio"
                              name="active-k8s-profile"
                              checked={formSettings.connect?.active_kubernetes_profile_id === p.profile_id}
                              onChange={() => setFormSettings(setActiveDriverProfile(formSettings, 'kubernetes', p.profile_id))}
                            />
                            Driver profile for execution/probes
                          </label>
                          {p.is_legacy_singleton ? (
                            <span className="text-[10px] text-zinc-400">legacy singleton (bare-id alias)</span>
                          ) : null}
                          <button
                            type="button"
                            className="rounded border border-industrial-700 px-2 py-0.5 text-[11px] text-cyan-300"
                            disabled={probeMutation.isPending}
                            onClick={() =>
                              probeMutation.mutate({ driver: 'kubernetes', profileId: String(p.profile_id) })
                            }
                          >
                            Test
                          </button>
                          <button
                            type="button"
                            className="text-[11px] text-collapsed"
                            onClick={() => setFormSettings(removeDriverProfile(formSettings, 'kubernetes', p.profile_id))}
                          >
                            Remove
                          </button>
                        </div>
                        {/* MODIFIED: clearer labels — context ≠ namespace (not redundant) */}
                        <ConnectField
                          label="Kubeconfig path"
                          value={String(p.kubeconfig || '')}
                          onChange={(v) =>
                            setFormSettings(patchDriverProfile(formSettings, 'kubernetes', p.profile_id, { kubeconfig: v }))
                          }
                        />
                        <ConnectField
                          label="Kubeconfig context (kubectl config get-contexts)"
                          value={String(p.context || '')}
                          onChange={(v) =>
                            setFormSettings(patchDriverProfile(formSettings, 'kubernetes', p.profile_id, { context: v }))
                          }
                        />
                        <ConnectField
                          label="Default namespace (inject / probe scope)"
                          value={String(p.default_namespace || 'default')}
                          onChange={(v) =>
                            setFormSettings(
                              patchDriverProfile(formSettings, 'kubernetes', p.profile_id, { default_namespace: v })
                            )
                          }
                        />
                        <ProfileTelemetryFields
                          profileId={String(p.profile_id)}
                          profile={p}
                          fallback={{ prometheus: prom, loki }}
                          onPatch={(patch) => setFormSettings(patchDriverProfile(formSettings, 'kubernetes', p.profile_id, patch))}
                        />
                        <ProfileTelemetryForm
                          profileId={String(p.profile_id)}
                          driver="kubernetes"
                          value={p.telemetry}
                          status={systemsData?.systems.find((row) => row.id === p.profile_id)}
                          onChange={(telemetry) =>
                            setFormSettings(patchDriverProfile(formSettings, 'kubernetes', p.profile_id, { telemetry }))
                          }
                        />
                        <ProfileTunnelFields
                          profileId={String(p.profile_id)}
                          tunnel={p.tunnel}
                          onChange={(tunnel) =>
                            setFormSettings(patchDriverProfile(formSettings, 'kubernetes', p.profile_id, { tunnel }))
                          }
                        />
                        <MeshScopeFields
                          profileId={String(p.profile_id)}
                          mesh={p.mesh}
                          onChange={(mesh) =>
                            setFormSettings(patchDriverProfile(formSettings, 'kubernetes', p.profile_id, { mesh }))
                          }
                        />
                        <SshBastionFields
                          profileId={String(p.profile_id)}
                          bastion={p.ssh_bastion}
                          onChange={(ssh_bastion) =>
                            setFormSettings(patchDriverProfile(formSettings, 'kubernetes', p.profile_id, { ssh_bastion }))
                          }
                        />
                      </div>
                    ))}
</div>
                  )}

                  {connectDriverTab === 'docker' && (
                  <div className="space-y-3 rounded border border-industrial-800 bg-industrial-950 p-3" data-testid="docker-profiles">
                    <div className="flex items-center justify-between gap-2">
                      <div className="font-semibold text-zinc-200">Docker / Compose profiles</div>
                      <button
                        type="button"
                        className="rounded border border-cyan-800 px-2 py-1 text-[11px] text-cyan-300"
                        onClick={() => setFormSettings(addDriverProfile(formSettings, 'docker'))}
                      >
                        Add profile
                      </button>
                    </div>
                    <p className="text-[11px] text-zinc-500">
                      Network probe uses active connect.docker.host. Saved compose_file is a local existence check.
                    </p>
                    {(ensureDriverProfiles(formSettings, 'docker', ['host', 'compose_file', 'project_name'], 'Default docker')
                      .connect?.docker_profiles || []).map((p: Record<string, any>) => (
                      <div key={p.profile_id} className="space-y-2 rounded border border-industrial-800 p-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <ConnectField
                            label="Profile name"
                            value={String(p.name || '')}
                            onChange={(v) =>
                              setFormSettings(patchDriverProfile(formSettings, 'docker', p.profile_id, { name: v }))
                            }
                          />
                          <label className="block text-zinc-400">
                            Architecture
                            <select
                              aria-label={`Docker architecture ${p.profile_id}`}
                              value={String(p.architecture || formSettings.hints?.architecture || 'microservices')}
                              onChange={(e) =>
                                setFormSettings(
                                  patchDriverProfile(formSettings, 'docker', p.profile_id, {
                                    architecture: e.target.value,
                                  })
                                )
                              }
                              className="mt-1 w-full min-w-[10rem] rounded border border-industrial-800 bg-industrial-950 px-2 py-1.5 text-zinc-200"
                            >
                              {ARCHITECTURES.map((a) => (
                                <option key={a} value={a}>
                                  {a.replace(/_/g, ' ')}
                                </option>
                              ))}
                            </select>
                          </label>
                          <label className="flex items-center gap-1 text-[11px] text-zinc-400">
                            <input
                              type="radio"
                              name="active-docker-profile"
                              checked={formSettings.connect?.active_docker_profile_id === p.profile_id}
                              onChange={() => setFormSettings(setActiveDriverProfile(formSettings, 'docker', p.profile_id))}
                            />
                            Driver profile for execution/probes
                          </label>
                          <button
                            type="button"
                            className="rounded border border-industrial-700 px-2 py-0.5 text-[11px] text-cyan-300"
                            disabled={probeMutation.isPending}
                            onClick={() =>
                              probeMutation.mutate({ driver: 'docker', profileId: String(p.profile_id) })
                            }
                          >
                            Test
                          </button>
                          <button
                            type="button"
                            className="text-[11px] text-collapsed"
                            onClick={() => setFormSettings(removeDriverProfile(formSettings, 'docker', p.profile_id))}
                          >
                            Remove
                          </button>
                        </div>
                        <ConnectField
                          label="Docker host"
                          value={String(p.host || '')}
                          onChange={(v) =>
                            setFormSettings(patchDriverProfile(formSettings, 'docker', p.profile_id, { host: v }))
                          }
                        />
                        <ConnectField
                          label="Compose file"
                          value={String(p.compose_file || '')}
                          onChange={(v) =>
                            setFormSettings(patchDriverProfile(formSettings, 'docker', p.profile_id, { compose_file: v }))
                          }
                        />
                        <ConnectField
                          label="Project name"
                          value={String(p.project_name || '')}
                          onChange={(v) =>
                            setFormSettings(patchDriverProfile(formSettings, 'docker', p.profile_id, { project_name: v }))
                          }
                        />
                        <ProfileTelemetryFields
                          profileId={String(p.profile_id)}
                          profile={p}
                          fallback={{ prometheus: prom, loki }}
                          onPatch={(patch) => setFormSettings(patchDriverProfile(formSettings, 'docker', p.profile_id, patch))}
                        />
                      </div>
                    ))}
</div>
                  )}

                  {connectDriverTab === 'broker' && (
                  <div className="space-y-3 rounded border border-industrial-800 bg-industrial-950 p-3" data-testid="broker-profiles">
                    <div className="flex items-center justify-between gap-2">
                      <div className="font-semibold text-zinc-200">Broker profiles</div>
                      <button
                        type="button"
                        className="rounded border border-cyan-800 px-2 py-1 text-[11px] text-cyan-300"
                        onClick={() => setFormSettings(addDriverProfile(formSettings, 'broker'))}
                      >
                        Add profile
                      </button>
                    </div>
                    {(ensureDriverProfiles(formSettings, 'broker').connect?.broker_profiles || []).map(
                      (p: Record<string, any>) => (
                        <div
                          key={p.profile_id}
                          className="space-y-2 rounded border border-industrial-800 p-2"
                          data-testid={`broker-profile-${p.profile_id}`}
                        >
                          <div className="flex flex-wrap items-center gap-2">
                            <ConnectField
                              label="Profile name"
                              value={String(p.name || '')}
                              onChange={(v) =>
                                setFormSettings(patchDriverProfile(formSettings, 'broker', p.profile_id, { name: v }))
                              }
                            />
                            <label className="block text-zinc-400">
                              Architecture
                              <select
                                aria-label={`Broker architecture ${p.profile_id}`}
                                value={String(p.architecture || 'event_driven')}
                                onChange={(e) =>
                                  setFormSettings(
                                    patchDriverProfile(formSettings, 'broker', p.profile_id, {
                                      architecture: e.target.value,
                                    })
                                  )
                                }
                                className="mt-1 w-full min-w-[10rem] rounded border border-industrial-800 bg-industrial-950 px-2 py-1.5 text-zinc-200"
                              >
                                {ARCHITECTURES.map((a) => (
                                  <option key={a} value={a}>
                                    {a.replace(/_/g, ' ')}
                                  </option>
                                ))}
                              </select>
                            </label>
                            <label className="flex items-center gap-1 text-[11px] text-zinc-400">
                              <input
                                type="radio"
                                name="active-broker-profile"
                                checked={formSettings.connect?.active_broker_profile_id === p.profile_id}
                                onChange={() =>
                                  setFormSettings(setActiveDriverProfile(formSettings, 'broker', p.profile_id))
                                }
                              />
                              Driver profile for execution/probes
                            </label>
                            <button
                              type="button"
                              className="rounded border border-industrial-700 px-2 py-0.5 text-[11px] text-cyan-300"
                              disabled={probeMutation.isPending}
                              onClick={() =>
                                probeMutation.mutate({
                                  driver: 'broker',
                                  profileId: String(p.profile_id),
                                  use: brokerUse,
                                })
                              }
                            >
                              Test
                            </button>
                            <button
                              type="button"
                              className="text-[11px] text-collapsed"
                              onClick={() =>
                                setFormSettings(removeDriverProfile(formSettings, 'broker', p.profile_id))
                              }
                            >
                              Remove
                            </button>
                          </div>
                          <label className="block text-zinc-400">
                            Type
                            <select
                              value={String(p.type || '')}
                              onChange={(e) =>
                                setFormSettings(
                                  patchDriverProfile(formSettings, 'broker', p.profile_id, { type: e.target.value })
                                )
                              }
                              className="mt-1 w-full rounded border border-industrial-800 bg-industrial-950 px-3 py-1.5 text-zinc-200"
                            >
                              <option value="">unset</option>
                              <option value="kafka">kafka</option>
                              <option value="redpanda">redpanda</option>
                              <option value="rabbitmq">rabbitmq</option>
                              <option value="nats">nats</option>
                            </select>
                          </label>
                          <ConnectField
                            label="Bootstrap"
                            value={String(p.bootstrap || '')}
                            onChange={(v) =>
                              setFormSettings(
                                patchDriverProfile(formSettings, 'broker', p.profile_id, { bootstrap: v })
                              )
                            }
                          />
                          <ConnectField
                            label="Admin API URL"
                            value={String(p.admin_api_url || '')}
                            onChange={(v) =>
                              setFormSettings(
                                patchDriverProfile(formSettings, 'broker', p.profile_id, { admin_api_url: v })
                              )
                            }
                          />
                          <ConnectField
                            label="Schema registry URL"
                            value={String(p.schema_registry_url || '')}
                            onChange={(v) =>
                              setFormSettings(
                                patchDriverProfile(formSettings, 'broker', p.profile_id, {
                                  schema_registry_url: v,
                                })
                              )
                            }
                          />
                        <ProfileTelemetryFields
                          profileId={String(p.profile_id)}
                          profile={p}
                          fallback={{ prometheus: prom, loki }}
                          onPatch={(patch) => setFormSettings(patchDriverProfile(formSettings, 'broker', p.profile_id, patch))}
                        />
                        </div>
                      )
                    )}
                    {(ensureDriverProfiles(formSettings, 'broker').connect?.broker_profiles || []).length === 0 && (
                      <p className="text-[11px] text-zinc-500">No broker profiles — click Add profile.</p>
                    )}
                    <label className="block text-zinc-400">
                      Probe saved field
                      <select
                        value={brokerUse}
                        onChange={(e) => setBrokerUse(e.target.value as 'bootstrap' | 'admin')}
                        className="mt-1 w-full rounded border border-industrial-800 bg-industrial-950 px-3 py-1.5 text-zinc-200"
                      >
                        <option value="bootstrap">bootstrap</option>
                        <option value="admin">admin</option>
                      </select>
                    </label>
</div>
                  )}

                  {connectDriverTab === 'toxiproxy' && (
                  <div className="space-y-3 rounded border border-industrial-800 bg-industrial-950 p-3" data-testid="toxiproxy-profiles">
                    <div className="flex items-center justify-between gap-2">
                      <div className="font-semibold text-zinc-200">Toxiproxy profiles</div>
                      <button
                        type="button"
                        className="rounded border border-cyan-800 px-2 py-1 text-[11px] text-cyan-300"
                        onClick={() => setFormSettings(addDriverProfile(formSettings, 'toxiproxy'))}
                      >
                        Add profile
                      </button>
                    </div>
                    {(ensureDriverProfiles(formSettings, 'toxiproxy').connect?.toxiproxy_profiles || []).map(
                      (p: Record<string, any>) => (
                        <div key={p.profile_id} className="space-y-2 rounded border border-industrial-800 p-2">
                          <div className="flex flex-wrap items-center gap-2">
                            <ConnectField
                              label="Profile name"
                              value={String(p.name || '')}
                              onChange={(v) =>
                                setFormSettings(
                                  patchDriverProfile(formSettings, 'toxiproxy', p.profile_id, { name: v })
                                )
                              }
                            />
                            <label className="flex items-center gap-1 text-[11px] text-zinc-400">
                              <input
                                type="radio"
                                name="active-toxiproxy-profile"
                                checked={formSettings.connect?.active_toxiproxy_profile_id === p.profile_id}
                                onChange={() =>
                                  setFormSettings(setActiveDriverProfile(formSettings, 'toxiproxy', p.profile_id))
                                }
                              />
                              Driver profile for execution/probes
                            </label>
                            <button
                              type="button"
                              className="rounded border border-industrial-700 px-2 py-0.5 text-[11px] text-cyan-300"
                              disabled={probeMutation.isPending}
                              onClick={() =>
                                probeMutation.mutate({ driver: 'toxiproxy', profileId: String(p.profile_id) })
                              }
                            >
                              Test
                            </button>
                            <button
                              type="button"
                              className="text-[11px] text-collapsed"
                              onClick={() =>
                                setFormSettings(removeDriverProfile(formSettings, 'toxiproxy', p.profile_id))
                              }
                            >
                              Remove
                            </button>
                          </div>
                          <ConnectField
                            label="API URL"
                            value={String(p.api_url || '')}
                            onChange={(v) =>
                              setFormSettings(
                                patchDriverProfile(formSettings, 'toxiproxy', p.profile_id, { api_url: v })
                              )
                            }
                          />
                        <ProfileTelemetryFields
                          profileId={String(p.profile_id)}
                          profile={p}
                          fallback={{ prometheus: prom, loki }}
                          onPatch={(patch) => setFormSettings(patchDriverProfile(formSettings, 'toxiproxy', p.profile_id, patch))}
                        />
                        </div>
                      )
                    )}
                    {(ensureDriverProfiles(formSettings, 'toxiproxy').connect?.toxiproxy_profiles || []).length ===
                      0 && <p className="text-[11px] text-zinc-500">No toxiproxy profiles — click Add profile.</p>}
</div>
                  )}

                  {(connectDriverTab === 'bare_metal' || connectDriverTab === 'cloud_vm') && (
                    <div
                      className="space-y-3 rounded border border-industrial-800 bg-industrial-950 p-3"
                      data-testid="host-profiles"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="font-semibold text-zinc-200">
                          {connectDriverTab === 'bare_metal' ? 'Bare Metal' : 'Cloud VM'} profiles (SSH)
                        </div>
                        <button
                          type="button"
                          className="rounded border border-cyan-800 px-2 py-1 text-[11px] text-cyan-300"
                          data-testid="host-add-profile"
                          onClick={() =>
                            setFormSettings(addDriverProfile(formSettings, 'host', connectDriverTab))
                          }
                        >
                          Add profile
                        </button>
                      </div>
                      <p className="text-[11px] text-zinc-500">
                        Target Host for SSH chaos (MS-SSH). Live mutation needs Proxmox evidence; Save stores fields.
                      </p>
                      {(
                        ensureDriverProfiles(formSettings, 'host').connect?.host_profiles || []
                      )
                        .filter(
                          (p: Record<string, any>) =>
                            String(p.environment || 'bare_metal') === connectDriverTab
                        )
                        .map((p: Record<string, any>) => (
                          <div
                            key={p.profile_id}
                            className="space-y-2 rounded border border-industrial-800 p-2"
                            data-testid={`host-profile-${p.profile_id}`}
                          >
                            <div className="flex flex-wrap items-center gap-2">
                              <ConnectField
                                label="Profile name"
                                value={String(p.name || '')}
                                onChange={(v) =>
                                  setFormSettings(
                                    patchDriverProfile(formSettings, 'host', p.profile_id, { name: v })
                                  )
                                }
                              />
                              <label className="block text-zinc-400">
                                Architecture
                                <select
                                  aria-label={`Host architecture ${p.profile_id}`}
                                  value={String(p.architecture || 'microservices')}
                                  onChange={(e) =>
                                    setFormSettings(
                                      patchDriverProfile(formSettings, 'host', p.profile_id, {
                                        architecture: e.target.value,
                                      })
                                    )
                                  }
                                  className="mt-1 w-full min-w-[10rem] rounded border border-industrial-800 bg-industrial-950 px-2 py-1.5 text-zinc-200"
                                >
                                  {ARCHITECTURES.map((a) => (
                                    <option key={a} value={a}>
                                      {a.replace(/_/g, ' ')}
                                    </option>
                                  ))}
                                </select>
                              </label>
                              <label className="flex items-center gap-1 text-[11px] text-zinc-400">
                                <input
                                  type="radio"
                                  name="active-host-profile"
                                  checked={formSettings.connect?.active_host_profile_id === p.profile_id}
                                  onChange={() =>
                                    setFormSettings(setActiveDriverProfile(formSettings, 'host', p.profile_id))
                                  }
                                />
                                Driver profile for execution/probes
                              </label>
                              <button
                                type="button"
                                className="rounded border border-industrial-700 px-2 py-0.5 text-[11px] text-cyan-300"
                                disabled={probeMutation.isPending}
                                onClick={() =>
                                  probeMutation.mutate({ driver: 'host', profileId: String(p.profile_id) })
                                }
                              >
                                Test
                              </button>
                              <button
                                type="button"
                                className="text-[11px] text-collapsed"
                                onClick={() =>
                                  setFormSettings(removeDriverProfile(formSettings, 'host', p.profile_id))
                                }
                              >
                                Remove
                              </button>
                            </div>
                            <ConnectField
                              label="Hostname"
                              value={String(p.hostname || '')}
                              onChange={(v) =>
                                setFormSettings(
                                  patchDriverProfile(formSettings, 'host', p.profile_id, {
                                    hostname: v,
                                    environment: connectDriverTab,
                                  })
                                )
                              }
                            />
                            <ConnectField
                              label="SSH user"
                              value={String(p.user || '')}
                              onChange={(v) =>
                                setFormSettings(
                                  patchDriverProfile(formSettings, 'host', p.profile_id, { user: v })
                                )
                              }
                            />
                            <ConnectField
                              label="Key path"
                              value={String(p.key_path || '')}
                              onChange={(v) =>
                                setFormSettings(
                                  patchDriverProfile(formSettings, 'host', p.profile_id, { key_path: v })
                                )
                              }
                            />
                            <JumpHostsField
                              profileId={String(p.profile_id)}
                              value={p.jump_hosts}
                              onChange={(jump_hosts) =>
                                setFormSettings(patchDriverProfile(formSettings, 'host', p.profile_id, { jump_hosts }))
                              }
                            />
                            <ProfileTelemetryFields
                              profileId={String(p.profile_id)}
                              profile={p}
                              fallback={{ prometheus: prom, loki }}
                              onPatch={(patch) => setFormSettings(patchDriverProfile(formSettings, 'host', p.profile_id, patch))}
                            />
                            <ProfileTelemetryForm
                              profileId={String(p.profile_id)}
                              value={p.telemetry}
                              status={systemsData?.systems.find((row) => row.id === p.profile_id)}
                              onChange={(telemetry) =>
                                setFormSettings(
                                  patchDriverProfile(formSettings, 'host', p.profile_id, { telemetry })
                                )
                              }
                            />
                            <HostTunnelFields
                              profileId={String(p.profile_id)}
                              tunnel={p.tunnel}
                              onChange={(tunnel) =>
                                setFormSettings(patchDriverProfile(formSettings, 'host', p.profile_id, { tunnel }))
                              }
                            />
                          </div>
                        ))}
                      {(
                        ensureDriverProfiles(formSettings, 'host').connect?.host_profiles || []
                      ).filter(
                        (p: Record<string, any>) =>
                          String(p.environment || 'bare_metal') === connectDriverTab
                      ).length === 0 && (
                        <p className="text-[11px] text-zinc-500">
                          No {connectDriverTab === 'bare_metal' ? 'bare metal' : 'cloud VM'} profiles — click Add
                          profile.
                        </p>
                      )}
                    </div>
                  )}

                  {connectDriverTab === 'serverless' && (
                    <div
                      className="space-y-2 rounded border border-industrial-800 bg-industrial-950 p-4 text-zinc-300"
                      data-testid="connect-serverless-coming-soon"
                    >
                      <div className="font-semibold uppercase tracking-wider">Serverless — Coming soon</div>
                      <p className="text-[11px] text-zinc-400">
                        MS-G4: no UCAL execution map. Settings Save rejects effective serverless environment.
                        Use Kubernetes / Docker / Host profiles for demo inject.
                      </p>
                    </div>
                  )}
                </section>
              )}

              {rail === 'notifications' && (
                <section className="space-y-2 rounded-lg border border-industrial-800 bg-industrial-900 p-5" data-testid="notifications-placeholder">
                  <h2 className="flex items-center gap-2 border-b border-industrial-800 pb-2 text-section text-zinc-100">
                    <Bell className="h-4 w-4" />
                    Notifications
                  </h2>
                  <p className="text-zinc-500">Coming soon</p>
                  <button type="button" disabled className="cursor-not-allowed rounded border border-industrial-800 px-3 py-1.5 text-zinc-600">
                    Coming soon
                  </button>
                </section>
              )}

              {rail !== 'session' && rail !== 'notifications' && (
                <div className="flex justify-end">
                  <button
                    type="submit"
                    disabled={updateMutation.isPending}
                    className="flex items-center gap-2 rounded bg-cyan-600 px-5 py-2.5 font-bold text-white"
                  >
                    {updateMutation.isPending ? <RotateCcw className="h-4 w-4 animate-spin" /> : <Save className="h-4 w-4" />}
                    SAVE CONFIGURATION
                  </button>
                </div>
              )}
            </form>
          )}
        </div>
      </div>

      <ConfirmDialog
        open={sweepDialogOpen}
        mode="danger"
        title="Orphan Resource Sweep"
        description="Remove expired tracked chaos resources and emit an audit event."
        confirmLabel="RUN SWEEP"
        requireArm
        armLabel="I confirm orphan sweep is intentional for this environment."
        confirmDisabled={sweepMutation.isPending}
        onCancel={() => setSweepDialogOpen(false)}
        onConfirm={() => sweepMutation.mutate()}
      />
    </div>
  );
};
