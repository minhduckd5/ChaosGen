import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { TelemetryAdvisorPage } from './TelemetryAdvisorPage';
import { InfraProvider } from '../context/InfraContext';

vi.mock('../lib/api', () => ({
  api: {
    getSettings: vi.fn(),
    getPending: vi.fn(),
    approvePending: vi.fn(),
    rejectPending: vi.fn(),
    rejectAllPending: vi.fn(),
    analyzeTelemetry: vi.fn(),
  },
}));

import { api } from '../lib/api';

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <InfraProvider>
        <MemoryRouter>
          <TelemetryAdvisorPage />
        </MemoryRouter>
      </InfraProvider>
    </QueryClientProvider>
  );
}

describe('TelemetryAdvisorPage MS-Q1 queue pin UI', () => {
  beforeEach(() => {
    vi.mocked(api.getSettings).mockResolvedValue({
      settings: {
        llm_provider: 'openai',
        llm_model: 'gpt-4o',
        connect: {
          kubernetes_profiles: [
            {
              profile_id: 'boutiqueaaaa',
              name: 'kube boutique',
              kubeconfig: 'C:/k/b',
              context: 'boutique',
              is_legacy_singleton: true,
            },
            {
              profile_id: 'hotelbbbbbbbb',
              name: 'kube hotel',
              kubeconfig: 'C:/k/h',
              context: 'hotel',
            },
          ],
          active_kubernetes_profile_id: 'hotelbbbbbbbb',
        },
      },
    });
    vi.mocked(api.getPending).mockResolvedValue({
      state: 'pending_approval',
      count: 2,
      active_infra_id: 'connect-kubernetes:hotelbbbbbbbb',
      pending: [
        {
          name: 'ai-pin-boutique',
          target: 'frontend',
          namespace: 'default',
          fault_types: ['process_kill'],
          origin: 'ai_advisor',
          confidence: 0.9,
          hypothesis: 'net flap',
          sci_score: 1,
          consumed: false,
          infra_id: 'connect-kubernetes:boutiqueaaaa',
        },
        {
          name: 'ai-pin-hotel',
          target: 'cart',
          namespace: 'default',
          fault_types: ['process_kill'],
          origin: 'ai_advisor',
          confidence: 0.8,
          hypothesis: null,
          sci_score: null,
          consumed: false,
          infra_id: 'connect-kubernetes:hotelbbbbbbbb',
        },
      ],
    });
  });

  it('shows pinned profile column and mismatch banner', async () => {
    renderPage();
    expect(await screen.findByTestId('queue-pin-mismatch-banner')).toBeInTheDocument();
    expect(await screen.findByTestId('queue-pin-0')).toHaveTextContent(/boutique/i);
    expect(await screen.findByTestId('queue-pin-1')).toHaveTextContent(/hotel/i);
    expect(screen.getByText(/Pinned profile/i)).toBeInTheDocument();
  });

  it('shows read-only active LLM from settings with no dropdown or DeepSeek', async () => {
    renderPage();
    const llm = await screen.findByTestId('telemetry-active-llm');
    expect(await screen.findByText(/openai/i)).toBeInTheDocument();
    expect(llm).toHaveTextContent(/gpt-4o/i);
    expect(llm.querySelector('select')).toBeNull();
    expect(screen.queryByText(/DeepSeek/i)).toBeNull();
    expect(screen.getByRole('link', { name: /Settings → AI/i })).toHaveAttribute(
      'href',
      '/settings'
    );
  });
});
