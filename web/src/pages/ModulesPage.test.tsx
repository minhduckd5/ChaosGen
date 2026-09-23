import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { ModulesPage } from './ModulesPage';

vi.mock('../lib/api', () => ({
  api: {
    getModules: vi.fn(),
  },
}));

import { api } from '../lib/api';

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <ModulesPage />
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe('ModulesPage', () => {
  beforeEach(() => {
    vi.mocked(api.getModules).mockResolvedValue({
      count: 2,
      modules: [
        {
          name: 'chaos-toolkit',
          actions: ['attack', 'probe'],
          status: { success: true },
        },
        {
          name: 'pumba',
          actions: ['network-delay'],
          status: { success: true },
        },
      ],
    });
  });

  it('lists modules and shows detail pane', async () => {
    renderPage();
    expect(await screen.findByTestId('modules-page')).toBeInTheDocument();
    expect(await screen.findByTestId('module-row-chaos-toolkit')).toBeInTheDocument();
    expect(screen.getByTestId('module-detail')).toHaveTextContent(/chaos-toolkit/);
    expect(screen.getByTestId('module-detail')).toHaveTextContent(/attack/);
  });
});
