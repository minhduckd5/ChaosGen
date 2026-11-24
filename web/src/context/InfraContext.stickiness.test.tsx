import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { InfraProvider, useInfraContext } from '../context/InfraContext';

vi.mock('../lib/api', () => ({
  api: {
    getSettings: vi.fn(),
    updateSettings: vi.fn(),
  },
}));

import { api } from '../lib/api';

function Probe() {
  const { activeTarget, setActiveTarget, connectedTargets } = useInfraContext();
  return (
    <div>
      <div data-testid="active-id">{activeTarget.id}</div>
      <select
        data-testid="probe-select"
        value={activeTarget.id}
        onChange={(e) => {
          const next = connectedTargets.find((t) => t.id === e.target.value);
          if (next) setActiveTarget(next);
        }}
      >
        {connectedTargets.map((t) => (
          <option key={t.id} value={t.id}>
            {t.label}
          </option>
        ))}
      </select>
    </div>
  );
}

const k8sSettings = {
  settings: {
    connect: {
      kubernetes: { kubeconfig: 'C:/kube/config', context: 'lab', default_namespace: 'default' },
    },
  },
};

describe('InfraContext selection stickiness (MS-D2 honesty)', () => {
  beforeEach(() => {
    sessionStorage.clear();
    vi.mocked(api.getSettings).mockResolvedValue(k8sSettings);
  });

  it('keeps connect-kubernetes across settings refetch / connectedTargets rebuild', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <InfraProvider>
          <Probe />
        </InfraProvider>
      </QueryClientProvider>
    );

    await waitFor(() => {
      expect(screen.getByTestId('probe-select').querySelectorAll('option').length).toBeGreaterThan(1);
    });

    fireEvent.change(screen.getByTestId('probe-select'), {
      target: { value: 'connect-kubernetes' },
    });
    expect(screen.getByTestId('active-id').textContent).toBe('connect-kubernetes');
    expect(sessionStorage.getItem('chaosgen.activeConnectedEnvId')).toBe('connect-kubernetes');

    // Simulate settings refetch producing a new object identity (same Connect fields)
    await act(async () => {
      await client.setQueryData(['settings'], {
        settings: {
          connect: {
            kubernetes: {
              kubeconfig: 'C:/kube/config',
              context: 'lab',
              default_namespace: 'default',
            },
          },
        },
      });
    });

    await waitFor(() => {
      expect(screen.getByTestId('active-id').textContent).toBe('connect-kubernetes');
    });
    // Still k8s after a second rebuild
    await act(async () => {
      await client.invalidateQueries({ queryKey: ['settings'] });
    });
    await waitFor(() => {
      expect(screen.getByTestId('active-id').textContent).toBe('connect-kubernetes');
    });
  });

  it('does not silently revert to All after operator select (controlled value stays)', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <InfraProvider>
          <Probe />
        </InfraProvider>
      </QueryClientProvider>
    );
    await waitFor(() => expect(screen.getByTestId('active-id')).toBeInTheDocument());
    fireEvent.change(await screen.findByTestId('probe-select'), {
      target: { value: 'connect-kubernetes' },
    });
    for (let i = 0; i < 3; i++) {
      await act(async () => {
        await client.setQueryData(['settings'], {
          settings: {
            connect: {
              kubernetes: { kubeconfig: 'C:/kube/config', context: 'lab', default_namespace: 'default' },
            },
          },
        });
      });
      expect(screen.getByTestId('active-id').textContent).toBe('connect-kubernetes');
      expect((screen.getByTestId('probe-select') as HTMLSelectElement).value).toBe(
        'connect-kubernetes'
      );
    }
  });

  it('selecting dashboard filter does not mutate active Connect profile / call updateSettings', async () => {
    // Honesty lock (MS-D1/D3a): filter is display-only; Active inject profile is Settings-only.
    const twoProfiles = {
      settings: {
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
              profile_id: 'hotel02bbbbbb',
              name: 'kube hotel',
              is_legacy_singleton: false,
              kubeconfig: 'C:/kube/hotel',
              context: 'hotel',
              default_namespace: 'hotels',
            },
          ],
          active_kubernetes_profile_id: 'boutiq01aaaa',
          kubernetes: {
            kubeconfig: 'C:/kube/boutique',
            context: 'boutique',
            default_namespace: 'default',
          },
        },
      },
    };
    vi.mocked(api.getSettings).mockResolvedValue(twoProfiles);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <InfraProvider>
          <Probe />
        </InfraProvider>
      </QueryClientProvider>
    );

    const hotelId = 'connect-kubernetes:hotel02bbbbbb';
    await waitFor(() => {
      expect(
        Array.from(screen.getByTestId('probe-select').querySelectorAll('option')).some(
          (o) => (o as HTMLOptionElement).value === hotelId
        )
      ).toBe(true);
    });

    fireEvent.change(screen.getByTestId('probe-select'), { target: { value: hotelId } });
    expect(screen.getByTestId('active-id').textContent).toBe(hotelId);
    expect(sessionStorage.getItem('chaosgen.activeConnectedEnvId')).toBe(hotelId);

    // Must not persist Active inject profile via settings PUT
    expect(api.updateSettings).not.toHaveBeenCalled();
    // Cached settings still name boutique as Active for inject/probe
    const cached = client.getQueryData(['settings']) as typeof twoProfiles;
    expect(cached.settings.connect.active_kubernetes_profile_id).toBe('boutiq01aaaa');
    expect(cached.settings.connect.kubernetes.kubeconfig).toBe('C:/kube/boutique');
  });
});
