/**
 * Lab Honesty: primaryConnect unit tests
 */
import { describe, expect, it } from 'vitest';
import { applyPrimaryConnect, listPrimaryConnectOptions, resolvePrimaryInfraId } from './primaryConnect';

const settings = {
  hints: { architecture: 'microservices', environment: 'kubernetes' },
  connect: {
    kubernetes_profiles: [
      {
        profile_id: 'boutique',
        name: 'kube boutique',
        kubeconfig: 'C:/k/b',
        context: 'boutique',
        architecture: 'microservices',
      },
      {
        profile_id: 'hotel',
        name: 'kube hotel',
        kubeconfig: 'C:/k/h',
        context: 'hotel',
        architecture: 'modular_monolith',
      },
    ],
    active_kubernetes_profile_id: 'boutique',
    docker_profiles: [
      {
        profile_id: 'd1',
        name: 'compose local',
        host: 'unix:///var/run/docker.sock',
        architecture: 'monolith',
      },
    ],
    active_docker_profile_id: 'd1',
  },
};

describe('primaryConnect', () => {
  it('lists configured profiles for Primary Connect', () => {
    const opts = listPrimaryConnectOptions(settings);
    expect(opts.map((o) => o.id)).toEqual([
      'connect-kubernetes:boutique',
      'connect-kubernetes:hotel',
      'connect-docker:d1',
    ]);
  });

  it('applyPrimaryConnect derives environment and architecture', () => {
    const next = applyPrimaryConnect(settings, 'connect-docker:d1');
    expect(next.hints.environment).toBe('docker_compose');
    expect(next.hints.architecture).toBe('monolith');
    expect(next.connect.active_docker_profile_id).toBe('d1');
  });

  it('resolvePrimaryInfraId prefers kubernetes when env=kubernetes', () => {
    expect(resolvePrimaryInfraId(settings)).toBe('connect-kubernetes:boutique');
  });
});
