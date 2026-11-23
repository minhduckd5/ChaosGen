import { expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { ToolsPage } from './ToolsPage';
import { api } from '../lib/api';

vi.mock('../lib/api', () => ({ api: { getModules: vi.fn(), detectTools: vi.fn() } }));

function renderPage() {
  render(<QueryClientProvider client={new QueryClient()}><MemoryRouter><ToolsPage /></MemoryRouter></QueryClientProvider>);
}

it('detects tools only on click and shows the faults each kind enables', async () => {
  vi.mocked(api.getModules).mockResolvedValue({ count: 0, modules: [] });
  vi.mocked(api.detectTools).mockResolvedValue({ profile: 'connect-kubernetes:synthetic', reachable: true, error: null, modules: [],
    litmus: { installed: false, crds: [] },
    chaos_mesh: { installed: true, controller_healthy: true, faults: ['network_latency', 'packet_loss'],
      kinds: [{ kind: 'networkchaos', crd: 'networkchaos.chaos-mesh.org', faults: ['network_latency', 'packet_loss'], also: 'partition' },
        { kind: 'iochaos', crd: 'iochaos.chaos-mesh.org', faults: [], also: 'disk latency' }] } });
  renderPage();
  expect(api.detectTools).not.toHaveBeenCalled();
  await userEvent.click(screen.getByRole('button', { name: /Detect on execution profile/ }));
  const mesh = await screen.findByTestId('tool-chaos-mesh');
  expect(mesh).toHaveTextContent('installed yes');
  expect(mesh).toHaveTextContent('network_latency, packet_loss');
  expect(mesh).toHaveTextContent('disk latency');
});

it('reports an unreachable cluster instead of an empty list', async () => {
  vi.mocked(api.getModules).mockResolvedValue({ count: 0, modules: [] });
  vi.mocked(api.detectTools).mockResolvedValue({ profile: null, reachable: false, error: 'Could not list CRDs: timed out',
    chaos_mesh: null, litmus: null, modules: [] });
  renderPage();
  await userEvent.click(screen.getByRole('button', { name: /Detect/ }));
  expect(await screen.findByRole('alert')).toHaveTextContent('timed out');
});
