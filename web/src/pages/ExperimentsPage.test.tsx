import { beforeEach, expect, it, vi } from 'vitest';
import { render, screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { InfraProvider } from '../context/InfraContext';
import { ExperimentsPage } from './ExperimentsPage';
import { CatalogRoute } from './CatalogPage';
import { api } from '../lib/api';
import type { PendingExperiment } from '../types';

vi.mock('../lib/api', () => ({ api: {
  getSettings: vi.fn(), getPending: vi.fn(), getStatus: vi.fn(), getHistory: vi.fn(), getActiveRunLog: vi.fn(),
  getCatalog: vi.fn(), queueCatalog: vi.fn(), approveScript: vi.fn(), armPending: vi.fn(), rejectPending: vi.fn(), rejectAllPending: vi.fn(),
  halt: vi.fn(), runDirect: vi.fn(), updateSettings: vi.fn(),
} }));

let queue: PendingExperiment[] = [];
const scenario = { name: 'Synthetic example', scenario_id: 'a'.repeat(64), index: 0, target: 'synthetic-service',
  namespace: 'synthetic', fault_types: ['network_latency'], origin: 'catalog' as const, queue: 'queued' as const, consumed: false,
  arm_allowed: true, readiness_state: 'ready' };

beforeEach(() => {
  queue = [];
  vi.mocked(api.getSettings).mockResolvedValue({ settings: { connect: { primary_driver: 'kubernetes',
    active_kubernetes_profile_id: 'synthetic', kubernetes_profiles: [{ profile_id: 'synthetic', name: 'Synthetic profile', kubeconfig: 'synthetic-config', context: 'synthetic' }] } } });
  vi.mocked(api.getPending).mockImplementation(async () => ({ state: queue.length ? 'pending_approval' : 'idle', count: queue.length, pending: queue }));
  vi.mocked(api.getStatus).mockResolvedValue({ state: 'idle', pending_count: 0 });
  vi.mocked(api.getHistory).mockResolvedValue({ count: 0, runs: [] });
  vi.mocked(api.getActiveRunLog).mockResolvedValue({ state: 'idle', active: false, lines: [], sources: [] });
  vi.mocked(api.getCatalog).mockResolvedValue({ scenarios: [{ name: scenario.name, description: 'Synthetic UI fixture', architecture: 'synthetic', fault_type: 'network_latency', tags: ['synthetic'], source: 'synthetic' }], count: 1 });
  vi.mocked(api.queueCatalog).mockImplementation(async () => { queue = [scenario]; return { queued: true, name: scenario.name }; });
  vi.mocked(api.armPending).mockResolvedValue({ ran: false, reason: 'Synthetic execution deliberately blocked' });
  vi.mocked(api.runDirect).mockResolvedValue({ status: 'synthetic', run_id: 'synthetic-run', result: {} });
  vi.spyOn(window, 'alert').mockImplementation(() => {});
});

function setup(tab = 'library') {
  // 'library' is the old link; it must land on the Catalog
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <InfraProvider><MemoryRouter initialEntries={[`/experiments?tab=${tab}`]}><Routes>
      <Route path="/experiments" element={<ExperimentsPage />} /><Route path="/catalog" element={<CatalogRoute />} />
    </Routes></MemoryRouter></InfraProvider>
  </QueryClientProvider>);
}

it('stages from the Catalog tab into the pending queue and requires ARM before sending the current fingerprint', async () => {
  setup();
  await userEvent.click(await screen.findByRole('button', { name: 'Add to pending queue' }));
  expect(await screen.findByRole('heading', { name: 'Pending queue' })).toBeInTheDocument();
  expect(screen.getByRole('tab', { name: 'Pending queue' })).toHaveAttribute('aria-selected', 'true');
  await userEvent.click(await screen.findByTestId('arm-run-0'));
  expect(screen.getByRole('dialog')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /CONFIRM & INJECT/ })).toBeDisabled();
  expect(api.armPending).not.toHaveBeenCalled();
  await userEvent.click(screen.getByLabelText(/I verify the blast radius/));
  await userEvent.click(screen.getByRole('button', { name: /CONFIRM & INJECT/ }));
  expect(await screen.findByText('Synthetic execution deliberately blocked')).toBeInTheDocument();
  expect(api.armPending).toHaveBeenCalledWith(0, scenario.scenario_id);
});

it('never offers Arm for an unapproved row or a row from an older backend', async () => {
  queue = [{ ...scenario, queue: 'approval' }, { ...scenario, scenario_id: 'b'.repeat(64), queue: undefined }];
  setup('approvals'); // an old link lands on the pending queue
  expect(await screen.findByText(/Pending queue is empty/)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Arm & run' })).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Several faults on one service', hidden: true })).toBeDisabled();
});

it('supports keyboard tabs and distinguishes failed history from empty history', async () => {
  vi.mocked(api.getHistory).mockRejectedValue(new Error('Synthetic history failure'));
  setup('history');
  expect(await screen.findByText('Synthetic history failure')).toBeInTheDocument();
  expect(screen.queryByText(/No experiment runs found/)).not.toBeInTheDocument();
  screen.getByRole('tab', { name: 'History' }).focus();
  await userEvent.keyboard('{ArrowLeft}');
  expect(screen.getByRole('tab', { name: 'Run' })).toHaveAttribute('aria-selected', 'true');
  expect(screen.getByRole('tab', { name: 'Run' })).toHaveFocus();
});

it('requires explicit confirmation before a direct authored run', async () => {
  setup('run');
  const form = await screen.findByTestId('experiment-create-form');
  const submit = within(form).getByRole('button', { name: 'Review direct run' });
  await waitFor(() => expect(submit).toBeEnabled());
  await userEvent.click(submit);
  expect(await screen.findByRole('alertdialog')).toHaveTextContent('Confirm direct execution');
  expect(api.runDirect).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: 'Confirm & run' })).toBeDisabled();
  await userEvent.click(screen.getByLabelText(/I reviewed the execution profile/));
  await userEvent.click(screen.getByRole('button', { name: 'Confirm & run' }));
  expect(api.runDirect).toHaveBeenCalledOnce();
});

it('keeps HALT armed and never calls it when the operator cancels', async () => {
  vi.mocked(api.getStatus).mockResolvedValue({ state: 'injecting', pending_count: 0 });
  setup('run');
  await userEvent.click(await screen.findByRole('button', { name: 'EMERGENCY HALT' }));
  expect(screen.getByRole('button', { name: 'EXECUTE HALT' })).toBeDisabled();
  await userEvent.click(screen.getByRole('button', { name: 'Abort / Cancel' }));
  expect(api.halt).not.toHaveBeenCalled();
});

it('leaves HALT uncovered while a direct run is still in flight', async () => {
  vi.mocked(api.runDirect).mockImplementation(() => new Promise(() => {}));
  setup('run');
  const submit = within(await screen.findByTestId('experiment-create-form')).getByRole('button', { name: 'Review direct run' });
  await waitFor(() => expect(submit).toBeEnabled());
  await userEvent.click(submit);
  await userEvent.click(await screen.findByLabelText(/I reviewed the execution profile/));
  await userEvent.click(screen.getByRole('button', { name: 'Confirm & run' }));
  await waitFor(() => expect(api.runDirect).toHaveBeenCalled());
  await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
});

it('leaves HALT uncovered while an armed run is still in flight', async () => {
  queue = [scenario];
  vi.mocked(api.armPending).mockImplementation(() => new Promise(() => {}));
  setup('queue');
  await userEvent.click(await screen.findByTestId('arm-run-0'));
  await userEvent.click(await screen.findByLabelText(/I verify the blast radius/));
  await userEvent.click(screen.getByRole('button', { name: /CONFIRM & INJECT/ }));
  await waitFor(() => expect(api.armPending).toHaveBeenCalled());
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
});
