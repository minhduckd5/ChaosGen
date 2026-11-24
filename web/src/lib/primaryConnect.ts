/**
 * Lab Honesty: Primary Connect = inject/pin SOT.
 * Option value = profile infra_id (connect-<driver>:<profile_id>).
 */

import {
  buildConnectedEnvironments,
  profileInfraId,
  type InfraTargetContext,
  type InfraTargetType,
} from './connectedEnvironments';

export type SettingsDoc = Record<string, any>;

const DRIVER_ENV: Record<string, string> = {
  kubernetes: 'kubernetes',
  docker: 'docker_compose',
  broker: 'docker_compose',
  toxiproxy: 'docker_compose',
  host: 'bare_metal',
};

export function parseProfileInfraId(
  infraId: string
): { driver: Exclude<InfraTargetType, 'all'>; profileId: string } | null {
  const m = /^connect-([a-z]+):(.+)$/.exec((infraId || '').trim());
  if (!m) return null;
  const driver = m[1] as Exclude<InfraTargetType, 'all'>;
  if (!['kubernetes', 'docker', 'broker', 'toxiproxy', 'host'].includes(driver)) {
    return null;
  }
  return { driver, profileId: m[2] };
}

/** Configured profiles only (no "All"). */
export function listPrimaryConnectOptions(settings: SettingsDoc | null | undefined): InfraTargetContext[] {
  return buildConnectedEnvironments(settings).filter((t) => t.id !== 'all' && t.configured);
}

export function resolvePrimaryInfraId(settings: SettingsDoc | null | undefined): string | null {
  const connect = settings?.connect || {};
  const env = String(settings?.hints?.environment || '');
  const order =
    env === 'docker_compose'
      ? (['docker', 'kubernetes', 'broker', 'toxiproxy', 'host'] as const)
      : env === 'bare_metal' || env === 'cloud_vm'
        ? (['host', 'kubernetes', 'docker', 'broker', 'toxiproxy'] as const)
        : (['kubernetes', 'docker', 'broker', 'toxiproxy', 'host'] as const);

  for (const driver of order) {
    const profiles = connect[`${driver}_profiles`];
    const activeId = connect[`active_${driver}_profile_id`];
    if (Array.isArray(profiles) && profiles.length > 0) {
      const active =
        profiles.find((p: any) => p.profile_id === activeId) || profiles[0];
      if (active?.profile_id) {
        const opts = listPrimaryConnectOptions(settings);
        const id = profileInfraId(driver as Exclude<InfraTargetType, 'all'>, String(active.profile_id));
        if (opts.some((o) => o.id === id)) return id;
      }
    }
  }
  const opts = listPrimaryConnectOptions(settings);
  return opts[0]?.id ?? null;
}

/** Set Active for one driver + derive hints.environment (+ architecture from profile when present). */
export function applyPrimaryConnect(
  settings: SettingsDoc,
  infraId: string
): SettingsDoc {
  const parsed = parseProfileInfraId(infraId);
  if (!parsed) return settings;
  const { driver, profileId } = parsed;
  const connect = { ...(settings.connect || {}) };
  const profilesKey = `${driver}_profiles`;
  const profiles = Array.isArray(connect[profilesKey]) ? [...connect[profilesKey]] : [];
  const active = profiles.find((p: any) => p.profile_id === profileId);
  if (!active) return settings;

  connect[`active_${driver}_profile_id`] = profileId;

  if (driver === 'kubernetes') {
    connect.kubernetes = {
      ...(connect.kubernetes || {}),
      kubeconfig: active.kubeconfig || '',
      context: active.context || '',
      default_namespace: active.default_namespace || 'default',
    };
  } else if (driver === 'docker') {
    connect.docker = {
      ...(connect.docker || {}),
      host: active.host || '',
      compose_file: active.compose_file || '',
      project_name: active.project_name || '',
    };
  } else if (driver === 'host') {
    connect.host = {
      ...(connect.host || {}),
      hostname: active.hostname || active.host || '',
      user: active.user || '',
      port: active.port ?? 22,
      key_path: active.key_path || '',
      environment: active.environment || 'bare_metal',
    };
  }

  const hints = { ...(settings.hints || {}) };
  const env =
    driver === 'host'
      ? String(active.environment || 'bare_metal')
      : DRIVER_ENV[driver] || 'kubernetes';
  hints.environment = env;
  if (active.architecture) {
    hints.architecture = active.architecture;
  }

  let inject = settings.inject || {};
  if (driver === 'kubernetes') {
    inject = { ...inject };
    if (active.kubeconfig) inject.kubeconfig = active.kubeconfig;
    if (active.context) inject.context = active.context;
    if (active.default_namespace) inject.default_namespace = active.default_namespace;
    if (active.kubeconfig || active.context) inject.enabled = true;
  }

  return { ...settings, connect, hints, inject };
}

export function architectureFromPrimary(settings: SettingsDoc | null | undefined): string | null {
  const id = resolvePrimaryInfraId(settings);
  if (!id) return settings?.hints?.architecture ? String(settings.hints.architecture) : null;
  const parsed = parseProfileInfraId(id);
  if (!parsed) return null;
  const profiles = settings?.connect?.[`${parsed.driver}_profiles`] || [];
  const row = profiles.find((p: any) => p.profile_id === parsed.profileId);
  return row?.architecture ? String(row.architecture) : settings?.hints?.architecture
    ? String(settings.hints.architecture)
    : null;
}
