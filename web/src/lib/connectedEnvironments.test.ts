import { describe, expect, it } from 'vitest';
import {
  ALL_CONNECTED,
  buildConnectedEnvironments,
  matchesInfraFilter,
  profileInfraId,
} from './connectedEnvironments';

describe('buildConnectedEnvironments MS-D1/D3a', () => {
  it('always includes All and never invents cloud/faas', () => {
    const list = buildConnectedEnvironments({});
    expect(list[0]).toEqual(ALL_CONNECTED);
    expect(list.some((t) => t.label.includes('aws') || t.type === ('cloud' as never))).toBe(false);
    expect(list).toHaveLength(1);
  });

  it('adds kubernetes when kubeconfig saved (singleton fallback)', () => {
    const list = buildConnectedEnvironments({
      connect: { kubernetes: { kubeconfig: 'C:/kube/config', context: 'lab', default_namespace: 'ns' } },
    });
    expect(list.map((t) => t.id)).toContain('connect-kubernetes');
    expect(list.find((t) => t.id === 'connect-kubernetes')?.label).toBe('k8s://lab/ns');
  });

  it('lists two same-type named profiles with distinct infra_id', () => {
    const list = buildConnectedEnvironments({
      connect: {
        kubernetes_profiles: [
          {
            profile_id: 'boutiq01aaaa',
            name: 'kube boutique',
            is_legacy_singleton: true,
            kubeconfig: 'C:/kube/boutique',
            context: 'boutique',
            default_namespace: 'default',
          },
          {
            profile_id: 'hotel02bbbb',
            name: 'kube hotel',
            is_legacy_singleton: false,
            kubeconfig: 'C:/kube/hotel',
            context: 'hotel',
            default_namespace: 'hotels',
          },
        ],
      },
    });
    const ids = list.filter((t) => t.type === 'kubernetes').map((t) => t.id);
    expect(ids).toEqual([
      profileInfraId('kubernetes', 'boutiq01aaaa'),
      profileInfraId('kubernetes', 'hotel02bbbb'),
    ]);
    expect(ids[0]).not.toBe(ids[1]);
    expect(list.find((t) => t.id === ids[0])?.isLegacySingleton).toBe(true);
  });

  it('legacy bare alias matches only legacy profile (migration creep-lock)', () => {
    const legacy = {
      id: profileInfraId('kubernetes', 'boutiq01aaaa'),
      isLegacySingleton: true,
      bareInfraId: 'connect-kubernetes',
    };
    const peer = {
      id: profileInfraId('kubernetes', 'hotel02bbbb'),
      isLegacySingleton: false,
      bareInfraId: 'connect-kubernetes',
    };
    expect(matchesInfraFilter('connect-kubernetes', legacy)).toBe(true);
    expect(matchesInfraFilter('connect-kubernetes', peer)).toBe(false);
    expect(matchesInfraFilter('connect-kubernetes', { id: 'all' })).toBe(true);
    expect(matchesInfraFilter(legacy.id, legacy)).toBe(true);
    expect(matchesInfraFilter(legacy.id, peer)).toBe(false);
  });

  it('adds docker when host or compose present', () => {
    const list = buildConnectedEnvironments({
      connect: { docker: { host: 'unix:///var/run/docker.sock' } },
    });
    expect(list.some((t) => t.type === 'docker')).toBe(true);
  });

  it('falls back to inject.kubeconfig', () => {
    const list = buildConnectedEnvironments({
      inject: { kubeconfig: '~/.kube/config', context: 'prod' },
    });
    expect(list.some((t) => t.type === 'kubernetes')).toBe(true);
  });
});
