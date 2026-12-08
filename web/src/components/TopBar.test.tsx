import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, it, vi } from 'vitest';
import { TopBar } from './TopBar';
import { api } from '../lib/api';

vi.mock('../lib/api', () => ({ getStoredOperator: () => 'synthetic', setStoredOperator: vi.fn(), api: {
  getStatus: vi.fn(async () => ({ state: 'idle' })), getHistory: vi.fn(async () => ({ runs: [] })),
  checkTelemetry: vi.fn(async () => ({ prometheus: { connected: false }, loki: { connected: false } })),
  getPending: vi.fn(async () => ({ pending: [] })), listHostProposals: vi.fn(async () => ({ items: [] })),
  listHostFaults: vi.fn(async () => ({ items: [], running: [] })),
} }));

afterEach(() => vi.mocked(api.listHostFaults).mockResolvedValue({ items: [], running: [] }));

const mount = () => render(<QueryClientProvider client={new QueryClient()}><TopBar onToggleDrawer={vi.fn()} onToggleChat={vi.fn()}
  streamConnected={false} sseStatus="DISCONNECTED" drawerOpen={false} chatOpen={false} /></QueryClientProvider>);

it('keeps a disconnected event stream explicit in readable product wording', async () => {
  mount();
  expect(screen.getByTestId('sse-status-indicator')).toHaveTextContent('Events: disconnected');
  expect(await screen.findByText('Idle')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Operator: synthetic' })).toBeInTheDocument();
});

it('shows a running Bare Metal run while the Kubernetes orchestrator stays idle', async () => {
  vi.mocked(api.listHostFaults).mockResolvedValue({ running: ['3c3c3c3c3c3c3c3c'], items: [{
    profile_id: 'p12', approved_hash: 'h', queued_by: 'owner', queued_at: 1, state: 'running', trusted: true,
    request: { unit: 'backend-jvm', fault: 'cpu', dose: 10, seconds: 60 },
    plan: { run_id: '3c3c3c3c3c3c3c3c', unit: 'backend-jvm', fault: 'cpu' } as never }] });
  mount();
  expect(await screen.findByText('Bare Metal running')).toHaveAttribute('title', 'Bare Metal run 3c3c3c3c3c3c3c3c: cpu on backend-jvm');
});
