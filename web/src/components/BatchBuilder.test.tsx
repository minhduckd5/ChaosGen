import { beforeEach, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { BatchBuilder } from './BatchBuilder';
import { api } from '../lib/api';

vi.mock('../lib/api', () => ({ api: {
  getSettings: vi.fn(), checkBatch: vi.fn(), queueBatch: vi.fn(), saveBatchTemplate: vi.fn(), getTargetInventory: vi.fn(),
  detectTools: vi.fn(), updateSettings: vi.fn(),
} }));

function renderBuilder(client = new QueryClient()) {
  render(<QueryClientProvider client={client}><MemoryRouter><BatchBuilder /></MemoryRouter></QueryClientProvider>);
}

beforeEach(() => {
  sessionStorage.clear();
  vi.mocked(api.getSettings).mockResolvedValue({ settings: {} } as never);
  vi.mocked(api.checkBatch).mockResolvedValue({ valid: false, content_id: null, checks: [], plan: [], estimated_seconds: null });
});

type Sent = { stages: { steps: { faults: Record<string, unknown>[] }[] }[] };
const sentFault = () => {
  const calls = vi.mocked(api.checkBatch).mock.calls;
  return (calls[calls.length - 1][0] as Sent).stages[0].steps[0].faults[0];
};

it('sends memory stress as a resource fault with an absolute size, and each new fault with its parameter', async () => {
  renderBuilder();
  const fault = await screen.findByLabelText('Stage 1 step 1 fault');
  await userEvent.selectOptions(fault, 'memory_stress');
  await userEvent.clear(screen.getByLabelText('Stage 1 step 1 memory'));
  await userEvent.type(screen.getByLabelText('Stage 1 step 1 memory'), '512Mi');
  await userEvent.click(screen.getByRole('button', { name: /^Check$/ }));
  await waitFor(() => expect(sentFault()).toMatchObject({ fault_type: 'resource_exhaustion', memory_bytes: '512Mi' }));
  expect(sentFault()).not.toHaveProperty('cpu_percent');

  await userEvent.selectOptions(fault, 'bandwidth_limit');
  await userEvent.click(screen.getByRole('button', { name: /^Check$/ }));
  await waitFor(() => expect(sentFault()).toMatchObject({ fault_type: 'bandwidth_limit', rate: '1mbps' }));

  await userEvent.selectOptions(fault, 'pod_failure');
  await userEvent.click(screen.getByRole('button', { name: /^Check$/ }));
  await waitFor(() => expect(sentFault()).toEqual({ fault_type: 'pod_failure', duration: '30s' }));
});

it('sends a partition with its other side and direction, and a container kill with its container names', async () => {
  renderBuilder();
  const fault = await screen.findByLabelText('Stage 1 step 1 fault');
  await userEvent.selectOptions(fault, 'network_partition');
  await userEvent.type(screen.getByLabelText('Stage 1 step 1 partition target'), 'checkout');
  await userEvent.selectOptions(screen.getByLabelText('Stage 1 step 1 direction'), 'to');
  await userEvent.click(screen.getByRole('button', { name: /^Check$/ }));
  await waitFor(() => expect(sentFault()).toEqual({ fault_type: 'network_partition', duration: '30s',
    partition_target: 'checkout', direction: 'to' }));

  await userEvent.selectOptions(fault, 'container_kill');
  await userEvent.type(screen.getByLabelText('Stage 1 step 1 containers'), 'server, proxy ,');
  await userEvent.click(screen.getByRole('button', { name: /^Check$/ }));
  await waitFor(() => expect(sentFault()).toEqual({ fault_type: 'container_kill', duration: '30s',
    container_names: ['server', 'proxy'] }));
});

it('disables faults whose Chaos Mesh kind the Tools page did not find', async () => {
  const client = new QueryClient();
  client.setQueryData(['tools-detect'], { profile: 'p', reachable: true, error: null, modules: [], litmus: null,
    chaos_mesh: { installed: true, controller_healthy: true, kinds: [], faults: ['process_kill', 'pod_failure'] } });
  renderBuilder(client);
  const fault = await screen.findByLabelText('Stage 1 step 1 fault');
  expect(within(fault).getByRole('option', { name: 'Pod failure' })).toBeEnabled();
  expect(within(fault).getByRole('option', { name: 'Network latency (not installed)' })).toBeDisabled();
  expect(within(fault).getByRole('option', { name: 'Memory stress (not installed)' })).toBeDisabled();
});

it('lets a stage hold as many parallel faults as Settings allows', async () => {
  vi.mocked(api.getSettings).mockResolvedValue({ settings: { batch: { max_parallel_faults: 4, default_gap_seconds: 45 } } } as never);
  renderBuilder();
  await waitFor(() => expect(screen.getByDisplayValue('45')).toBeInTheDocument());
  for (let n = 0; n < 3; n++) await userEvent.click(screen.getByRole('button', { name: /Add parallel fault/ }));
  expect(screen.getByLabelText('Stage 1 step 4 fault')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /Add parallel fault/ })).not.toBeInTheDocument();
});
