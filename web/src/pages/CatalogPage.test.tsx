import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { CatalogPage } from './CatalogPage';

vi.mock('../lib/api', () => ({
  api: {
    getCatalog: vi.fn(),
    queueCatalog: vi.fn(),
    getSettings: vi.fn(),
    getTargetInventory: vi.fn(),
  },
}));

import { api } from '../lib/api';

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <CatalogPage />
    </QueryClientProvider>
  );
}

describe('CatalogPage filter/sort', () => {
  beforeEach(() => {
    vi.mocked(api.getSettings).mockResolvedValue({ settings: {} } as any);
    vi.mocked(api.getCatalog).mockResolvedValue({
      count: 2,
      scenarios: [
        {
          name: 'zeta-kill',
          description: 'z',
          architecture: 'microservices',
          fault_type: 'process_kill',
          tags: ['k8s'],
          source: 'builtin',
        },
        {
          name: 'alpha-latency',
          description: 'a',
          architecture: 'monolith',
          fault_type: 'network_latency',
          tags: ['docker'],
          source: 'builtin',
        },
      ],
    });
  });

  it('filters by fault and sorts by name', async () => {
    const user = userEvent.setup();
    renderPage();
    expect(await screen.findByText('zeta-kill')).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText(/Filter fault type/i), 'network_latency');
    expect(screen.queryByText('zeta-kill')).toBeNull();
    expect(screen.getByText('alpha-latency')).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText(/Filter fault type/i), 'all');
    await user.selectOptions(screen.getByLabelText(/Sort catalog/i), 'name');
    const cards = screen.getAllByRole('heading', { level: 3 });
    expect(cards[0]).toHaveTextContent('alpha-latency');
    expect(cards[1]).toHaveTextContent('zeta-kill');
  });
});

describe('CatalogPage configuration', () => {
  const profile = (id: string) => ({ profile_id: id, profile_name: id, kubeconfig: '/fake', context: id });
  beforeEach(() => {
    vi.mocked(api.queueCatalog).mockReset().mockResolvedValue({ queued: true, name: 'x', replaced_unapproved_count: 0 });
    vi.mocked(api.getTargetInventory).mockReset().mockResolvedValue({
      profile: 'connect-kubernetes:aaaa', default_namespace: 'default', scope: 'cluster',
      namespaces: {
        default: [{ name: 'cartservice', role: 'application', blocked: false },
          { name: 'loadgenerator', role: 'traffic_source', blocked: true }],
        shop: [{ name: 'orders', role: null, blocked: false }],
      },
    });
    vi.mocked(api.getSettings).mockResolvedValue({ settings: { hints: { environment: 'kubernetes' }, connect: {
      kubernetes_profiles: [profile('aaaa'), profile('bbbb')], active_kubernetes_profile_id: 'aaaa',
    } } } as any);
    vi.mocked(api.getCatalog).mockResolvedValue({ count: 1, scenarios: [{
      name: 'latency', description: 'd', architecture: 'microservices', fault_type: 'network_latency', tags: [], source: 'builtin',
      defaults: { name: 'latency', description: 'd', duration: '30s', params: { latency: '100ms' } },
    }] });
  });

  it('loads targets on one click and stages the configured script', async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByRole('option', { name: /aaaa.*execution profile/ });
    expect(api.getTargetInventory).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: /Refresh namespaces and services/ }));
    expect(await screen.findByRole('option', { name: /loadgenerator/ })).toBeDisabled();
    expect(api.getTargetInventory).toHaveBeenCalledWith('connect-kubernetes:aaaa');
    const stage = screen.getByRole('button', { name: /Stage for HITL/ });
    expect(stage).toBeDisabled();
    await user.selectOptions(screen.getByLabelText(/^Namespace/), 'shop');
    await user.selectOptions(screen.getByLabelText(/^Target Service/), 'orders');
    expect(screen.getByText(/Approval stays locked/)).toBeInTheDocument();
    await user.click(screen.getByText('Configure script'));
    const latency = screen.getByLabelText('Latency');
    await user.clear(latency);
    await user.type(latency, '250ms');
    await user.click(stage);
    expect(api.queueCatalog).toHaveBeenCalledWith('latency', false, {
      target: 'orders', namespace: 'shop', profile: 'connect-kubernetes:aaaa', params: { latency: '250ms' },
    });
  });

  it('does not stage on a profile that is not the execution profile', async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByRole('option', { name: /bbbb/ });
    await user.selectOptions(screen.getByLabelText(/Target profile/), 'connect-kubernetes:bbbb');
    expect(screen.getByRole('button', { name: /Stage for HITL/ })).toBeDisabled();
  });

  it('keeps typed targets when the inventory fails', async () => {
    vi.mocked(api.getTargetInventory).mockRejectedValue(new Error('unreachable'));
    const user = userEvent.setup();
    renderPage();
    await screen.findByRole('option', { name: /aaaa/ });
    await user.click(screen.getByRole('button', { name: /Refresh namespaces/ }));
    expect(await screen.findByText(/Typed targets are not verified/)).toBeInTheDocument();
    expect(screen.getByLabelText(/^Target Service/)).toHaveAttribute('type', 'text');
  });
});
