import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { expect, it, vi } from 'vitest';
import { TopBar } from './TopBar';

vi.mock('../lib/api', () => ({ getStoredOperator: () => 'synthetic', setStoredOperator: vi.fn(), api: {
  getStatus: vi.fn(async () => ({ state: 'idle' })), getHistory: vi.fn(async () => ({ runs: [] })),
  checkTelemetry: vi.fn(async () => ({ prometheus: { connected: false }, loki: { connected: false } })),
} }));

it('keeps a disconnected event stream explicit in readable product wording', async () => {
  render(<QueryClientProvider client={new QueryClient()}><TopBar onToggleDrawer={vi.fn()} onToggleChat={vi.fn()}
    streamConnected={false} sseStatus="DISCONNECTED" drawerOpen={false} chatOpen={false} /></QueryClientProvider>);
  expect(screen.getByTestId('sse-status-indicator')).toHaveTextContent('Events: disconnected');
  expect(await screen.findByText('Idle')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Operator: synthetic' })).toBeInTheDocument();
});
