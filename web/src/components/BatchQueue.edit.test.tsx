import { beforeEach, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { BatchVerdictView } from './BatchQueue';
import { api } from '../lib/api';
import type { BatchVerdict } from '../types';

vi.mock('../lib/api', () => ({ api: {
  batchRunRequest: vi.fn(), catalogTwins: vi.fn(), addRunToCatalog: vi.fn(), markRunKnown: vi.fn(),
} }));

const verdict = { batch: 'app-jvm-cpu', content_id: 'c'.repeat(64), outcome: 'INCONCLUSIVE', headline: 'INCONCLUSIVE: 0 of 1',
  stopped: null, stages: [], services: [], queue_id: 'd83d4e564080', source_template: null } as unknown as BatchVerdict;
const batch = { name: 'app-jvm-cpu', gap_seconds: 30, stages: [{ steps: [{ pinned_infra_id: 'connect-kubernetes:2efacf687ddc',
  target: { name: 'application', namespace: 'lab-monolith' }, faults: [{ fault_type: 'resource_exhaustion', duration: '60s', cpu_percent: 10 }] }] }] };

function mount() {
  render(<QueryClientProvider client={new QueryClient()}><MemoryRouter>
    <BatchVerdictView verdict={verdict} title="Batch" />
  </MemoryRouter></QueryClientProvider>);
}

beforeEach(() => {
  sessionStorage.clear();
  vi.mocked(api.catalogTwins).mockResolvedValue({ run_id: 'd83d4e564080', source: null, twins: [] });
  vi.mocked(api.batchRunRequest).mockResolvedValue({ queue_id: 'd83d4e564080', batch, infra_id: 'connect-kubernetes:2efacf687ddc',
    source_template: null, source_proposal: '5f26673a9dce4d1b' } as never);
});

it('opens a finished run in the Run builder on its profile, still answering the proposal it came from', async () => {
  mount();
  await userEvent.click(screen.getByRole('button', { name: /Edit in Run builder/ }));
  await waitFor(() => expect(sessionStorage.getItem('chaosgen.run-draft')).not.toBeNull());
  const draft = JSON.parse(sessionStorage.getItem('chaosgen.run-draft')!);
  expect(draft).toMatchObject({ name: 'app-jvm-cpu', profile: 'connect-kubernetes:2efacf687ddc', proposal: '5f26673a9dce4d1b' });
  expect(draft.stages[0].steps[0]).toMatchObject({ target: 'application', namespace: 'lab-monolith', cpu: '10' });
});

it('asks before it replaces a draft the operator already has', async () => {
  sessionStorage.setItem('chaosgen.run-draft', JSON.stringify({ name: 'mine', description: '', gap: 30, profile: '', pristine: false,
    stages: [{ id: 1, steps: [{ id: 2, target: 'cartservice', namespace: 'default', fault: 'process_kill', duration: '30s' }] }] }));
  mount();
  await userEvent.click(screen.getByRole('button', { name: /Edit in Run builder/ }));
  expect(await screen.findByText(/Loading this run's batch replaces it/)).toBeInTheDocument();
  expect(JSON.parse(sessionStorage.getItem('chaosgen.run-draft')!).name).toBe('mine');
  await userEvent.click(screen.getByRole('button', { name: 'Replace' }));
  expect(JSON.parse(sessionStorage.getItem('chaosgen.run-draft')!).proposal).toBe('5f26673a9dce4d1b');
});
