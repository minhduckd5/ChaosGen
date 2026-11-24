/**
 * MS-D1/D3a: Build connected-environment options from Settings Connect.
 * MS-D3a: named multi-instance profiles → distinct infra_id per profile.
 * Bare connect-<driver> aliases to is_legacy_singleton (filter-time only).
 */

export type InfraTargetType =
  | 'all'
  | 'kubernetes'
  | 'docker'
  | 'broker'
  | 'toxiproxy'
  | 'host';

export interface InfraTargetContext {
  id: string;
  type: InfraTargetType;
  label: string;
  endpoint: string;
  /** True when Connect fields for this driver/profile are present. */
  configured: boolean;
  /** MS-D3a: owns bare connect-<driver> alias for pre-D3a history. */
  isLegacySingleton?: boolean;
  /** MS-D3a: bare MS-D2 id for this driver (alias target). */
  bareInfraId?: string;
  profileName?: string;
}

export const ALL_CONNECTED: InfraTargetContext = {
  id: 'all',
  type: 'all',
  label: 'All connected environments',
  endpoint: '*',
  configured: true,
};

function nonEmpty(value: unknown): boolean {
  return typeof value === 'string' && value.trim().length > 0;
}

export function bareInfraId(driver: InfraTargetType): string | undefined {
  if (driver === 'all') return undefined;
  return `connect-${driver}`;
}

export function profileInfraId(driver: InfraTargetType, profileId: string): string {
  return `connect-${driver}:${profileId}`;
}

/** Filter match — All / exact / legacy bare alias (G2 display-only). */
export function matchesInfraFilter(
  itemInfraId: string | null | undefined,
  selected: Pick<InfraTargetContext, 'id' | 'isLegacySingleton' | 'bareInfraId'>
): boolean {
  if (selected.id === 'all') return true;
  const item = (itemInfraId || '').trim();
  if (item === selected.id) return true;
  if (selected.isLegacySingleton && selected.bareInfraId && item === selected.bareInfraId) {
    return true;
  }
  return false;
}

type ProfileRow = Record<string, any>;

function pushProfiles(
  list: InfraTargetContext[],
  driver: Exclude<InfraTargetType, 'all'>,
  profiles: ProfileRow[] | undefined,
  singleton: ProfileRow | undefined,
  inject?: ProfileRow
): void {
  const rows = Array.isArray(profiles) ? profiles : [];
  if (rows.length > 0) {
    for (const p of rows) {
      const pid = String(p.profile_id || '').trim();
      if (!pid) continue;
      const name = String(p.name || pid).trim();
      let configured = false;
      let label = name;
      let endpoint = '';
      if (driver === 'kubernetes') {
        configured =
          nonEmpty(p.kubeconfig) ||
          nonEmpty(p.context) ||
          nonEmpty(inject?.kubeconfig) ||
          nonEmpty(inject?.context);
        const ctx = p.context || inject?.context || '';
        const ns = p.default_namespace || inject?.default_namespace || 'default';
        endpoint = p.kubeconfig || inject?.kubeconfig || 'kubeconfig';
        label = `${name} · ${ctx ? `k8s://${ctx}/${ns}` : `k8s://(kubeconfig)/${ns}`}`;
      } else if (driver === 'docker') {
        configured = nonEmpty(p.host) || nonEmpty(p.compose_file);
        const host = p.host || '';
        const compose = p.compose_file || '';
        endpoint = host || compose;
        label = `${name} · ${host ? `docker://${host}` : `docker://compose:${compose}`}`;
      } else if (driver === 'broker') {
        configured = nonEmpty(p.bootstrap) || nonEmpty(p.admin_api_url);
        endpoint = p.bootstrap || p.admin_api_url || '';
        label = `${name} · broker://${p.type || 'messaging'}`;
      } else if (driver === 'toxiproxy') {
        configured = nonEmpty(p.api_url);
        endpoint = String(p.api_url || '');
        label = `${name} · toxiproxy://api`;
      } else if (driver === 'host') {
        configured = nonEmpty(p.hostname) || nonEmpty(p.host);
        const hostname = p.hostname || p.host || '';
        const envKind = p.environment || 'bare_metal';
        endpoint = hostname;
        label = `${name} · ${envKind}://${hostname}`;
      }
      if (!configured) continue;
      list.push({
        id: profileInfraId(driver, pid),
        type: driver,
        label,
        endpoint,
        configured: true,
        isLegacySingleton: Boolean(p.is_legacy_singleton),
        bareInfraId: bareInfraId(driver),
        profileName: name,
      });
    }
    return;
  }

  // Singleton fallback (unmigrated / empty profiles list)
  if (driver === 'kubernetes') {
    const kube =
      nonEmpty(singleton?.kubeconfig) ||
      nonEmpty(singleton?.context) ||
      nonEmpty(inject?.kubeconfig) ||
      nonEmpty(inject?.context);
    if (!kube) return;
    const ctx = singleton?.context || inject?.context || '';
    const ns = singleton?.default_namespace || inject?.default_namespace || 'default';
    const path = singleton?.kubeconfig || inject?.kubeconfig || '';
    list.push({
      id: 'connect-kubernetes',
      type: 'kubernetes',
      label: ctx ? `k8s://${ctx}/${ns}` : `k8s://(kubeconfig)/${ns}`,
      endpoint: path || 'kubeconfig',
      configured: true,
      isLegacySingleton: true,
      bareInfraId: 'connect-kubernetes',
    });
  } else if (driver === 'docker') {
    if (!nonEmpty(singleton?.host) && !nonEmpty(singleton?.compose_file)) return;
    const host = singleton?.host || '';
    const compose = singleton?.compose_file || '';
    list.push({
      id: 'connect-docker',
      type: 'docker',
      label: host ? `docker://${host}` : `docker://compose:${compose}`,
      endpoint: host || compose,
      configured: true,
      isLegacySingleton: true,
      bareInfraId: 'connect-docker',
    });
  } else if (driver === 'broker') {
    if (!nonEmpty(singleton?.bootstrap) && !nonEmpty(singleton?.admin_api_url)) return;
    list.push({
      id: 'connect-broker',
      type: 'broker',
      label: `broker://${singleton?.type || 'messaging'}`,
      endpoint: singleton?.bootstrap || singleton?.admin_api_url || '',
      configured: true,
      isLegacySingleton: true,
      bareInfraId: 'connect-broker',
    });
  } else if (driver === 'toxiproxy') {
    if (!nonEmpty(singleton?.api_url)) return;
    list.push({
      id: 'connect-toxiproxy',
      type: 'toxiproxy',
      label: 'toxiproxy://api',
      endpoint: String(singleton?.api_url || ''),
      configured: true,
      isLegacySingleton: true,
      bareInfraId: 'connect-toxiproxy',
    });
  } else if (driver === 'host') {
    if (!nonEmpty(singleton?.hostname) && !nonEmpty(singleton?.host)) return;
    const hostname = singleton?.hostname || singleton?.host || '';
    const envKind = singleton?.environment || 'bare_metal';
    list.push({
      id: 'connect-host',
      type: 'host',
      label: `${envKind}://${hostname}`,
      endpoint: hostname,
      configured: true,
      isLegacySingleton: true,
      bareInfraId: 'connect-host',
    });
  }
}

/** Human label for a pinned / active infra_id (MS-Q1). */
export function labelForInfraId(
  targets: InfraTargetContext[],
  infraId: string | null | undefined
): string {
  if (!infraId) return 'unpinned';
  const hit = targets.find((t) => t.id === infraId);
  return hit?.profileName || hit?.label || infraId;
}

/** Derive selectable envs from GET /v1/settings (profiles + singleton/inject fallback). */
export function buildConnectedEnvironments(
  settings: Record<string, any> | null | undefined
): InfraTargetContext[] {
  const connect = settings?.connect || {};
  const inject = settings?.inject || {};
  const list: InfraTargetContext[] = [ALL_CONNECTED];

  pushProfiles(list, 'kubernetes', connect.kubernetes_profiles, connect.kubernetes, inject);
  pushProfiles(list, 'docker', connect.docker_profiles, connect.docker);
  pushProfiles(list, 'broker', connect.broker_profiles, connect.broker);
  pushProfiles(list, 'toxiproxy', connect.toxiproxy_profiles, connect.toxiproxy);
  pushProfiles(list, 'host', connect.host_profiles, connect.host);

  return list;
}
