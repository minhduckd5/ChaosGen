import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { CatalogPage } from './CatalogPage';

vi.mock('../lib/api', () => ({
  api: {
    getCatalog: vi.fn(),
    queueCatalog: vi.fn(),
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
