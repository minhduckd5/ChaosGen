import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { api } from '../lib/api';
import { InfraProvider } from '../context/InfraContext';
import { PendingApprovals } from './PendingApprovals';
import { takeOpenRequest } from './HostScenarioBuilder';
import { queueState } from '../lib/queue';
import type { HostFaultRow } from '../lib/hostFaults';
import type { PendingExperiment } from '../types';

afterEach(() => { vi.restoreAllMocks(); sessionStorage.clear(); });

const step = (run_id: string, unit: string, fault: string) => ({ run_id, unit, fault, dose: 0, seconds: 30, dose_unit: null,
  expiry: 'timer', ssh: { host: '10.50.1.231', user: 'aio-chaos', port: 22, jump_hosts: [] }, wrapper_argv: [], revert_argv: [],
  executes: false });
const scenario = (state: HostFaultRow['state'], run_id = '5c5c5c5c5c5c5c5c', trusted = true): HostFaultRow => ({ kind: 'scenario',
  profile_id: 'p12', approved_hash: 'h', queued_by: 'owner', queued_at: 1796054700, state, trusted,
  request: { name: 's', gap_seconds: 30, stages: [] },
  plan: { ...step(run_id, '', ''), name: 'crash-loop', gap_seconds: 30, stages: [
    { steps: [step('aaaaaaaaaaaaaaaa', 'backend-jvm', 'kill')] }, { steps: [step('bbbbbbbbbbbbbbbb', 'backend-jvm', 'kill')] }] } as never,
  steps: state === 'running' ? [{ run_id: 'aaaaaaaaaaaaaaaa', stage: 1, unit: 'backend-jvm', fault: 'kill', outcome: 'success' }] : [] });

function mount(rows: HostFaultRow[], stage: 'queued' | 'approval' = 'queued') {
  vi.spyOn(api, 'getSettings').mockResolvedValue({ settings: {} });
  vi.spyOn(api, 'getPending').mockResolvedValue({ pending: [], state: 'idle' } as never);
  vi.spyOn(api, 'listHostFaults').mockResolvedValue({ items: rows, running: rows.filter(r => r.state === 'running').map(r => r.plan.run_id) });
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <InfraProvider><MemoryRouter><PendingApprovals stage={stage} /></MemoryRouter></InfraProvider></QueryClientProvider>);
}

describe('host runs in the shared pending queue', () => {
  it('lists a queued scenario as a row of the same table and arms it through the shared dialog after a re-check', async () => {
    mount([scenario('queued')]);
    const arm = vi.spyOn(api, 'armHostFault').mockResolvedValue({ run_id: '5c5c5c5c5c5c5c5c', state: 'running' });
    const row = await screen.findByTestId('host-queue-row-5c5c5c5c5c5c5c5c');
    expect(row.closest('table')).not.toBeNull();
    expect(within(row).getByTestId('queue-env-badge')).toHaveTextContent('Bare Metal');
    expect(row).toHaveTextContent('2 kill on backend-jvm (10.50.1.231), 30s');
    fireEvent.click(within(row).getByTestId('arm-run-host-5c5c5c5c5c5c5c5c'));
    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveTextContent('Scenario crash-loop');
    expect(dialog).toHaveTextContent("ends on its host's own timer");
    const confirm = within(dialog).getByRole('button', { name: /CONFIRM & INJECT/ });
    expect(confirm).toBeDisabled();
    fireEvent.click(within(dialog).getByRole('checkbox'));
    fireEvent.click(confirm);
    await waitFor(() => expect(arm).toHaveBeenCalledWith('5c5c5c5c5c5c5c5c'));
    // the list, then a re-check right before arming
    expect(vi.mocked(api.listHostFaults).mock.invocationCallOrder[1]).toBeLessThan(arm.mock.invocationCallOrder[0]);
  });

  it('refuses to arm when the queued row changed since it was shown', async () => {
    mount([scenario('queued')]);
    const arm = vi.spyOn(api, 'armHostFault');
    fireEvent.click(await screen.findByTestId('arm-run-host-5c5c5c5c5c5c5c5c'));
    vi.mocked(api.listHostFaults).mockResolvedValue({ items: [{ ...scenario('queued'), approved_hash: 'other' }], running: [] });
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('checkbox'));
    fireEvent.click(within(dialog).getByRole('button', { name: /CONFIRM & INJECT/ }));
    expect(await within(dialog).findByTestId('error-banner')).toHaveTextContent('The pending queue changed');
    expect(arm).not.toHaveBeenCalled();
  });

  it('shows a running scenario with Halt, hides finished runs, and blocks an approval that does not verify', async () => {
    mount([scenario('running'), scenario('done', 'dddddddddddddddd'), scenario('queued', 'eeeeeeeeeeeeeeee', false)]);
    const halt = vi.spyOn(api, 'haltHostFault').mockResolvedValue({ run_id: '5c5c5c5c5c5c5c5c', halt: 'requested' });
    const row = await screen.findByTestId('host-queue-row-5c5c5c5c5c5c5c5c');
    expect(row).toHaveTextContent('1 kill on backend-jvm (10.50.1.231), 30s · success');
    expect(screen.queryByTestId('host-queue-row-dddddddddddddddd')).toBeNull();
    expect(screen.getByTestId('arm-run-host-eeeeeeeeeeeeeeee')).toBeDisabled();
    expect(screen.getByTestId('host-queue-row-eeeeeeeeeeeeeeee')).toHaveTextContent('does not verify');
    fireEvent.click(within(row).getByRole('button', { name: 'Halt' }));
    await waitFor(() => expect(halt).toHaveBeenCalledWith('5c5c5c5c5c5c5c5c'));
  });

  it('filters rows by environment without a separate section', async () => {
    mount([scenario('queued')]);
    await screen.findByTestId('host-queue-row-5c5c5c5c5c5c5c5c');
    fireEvent.change(screen.getByLabelText('Environment filter'), { target: { value: 'kubernetes' } });
    expect(screen.queryByTestId('host-queue-row-5c5c5c5c5c5c5c5c')).toBeNull();
    expect(screen.getByText(/Pending queue is empty/)).toBeInTheDocument();
  });
});

describe('Run builder proposals in Pending approvals', () => {
  const proposal = (sent?: string) => sessionStorage.setItem('chaosgen.host-scenario.p12', JSON.stringify({ name: 'gen-1', gap: 30,
    origin: 'generated: gen-1', sent, stages: [{ id: 1, steps: [{ id: 2, unit: 'backend-jvm', fault: 'kill', dose: 0, seconds: 30 }] }] }));

  it('lists an unsent generated proposal and opens the Run builder on its profile', async () => {
    proposal();
    mount([], 'approval');
    const row = await screen.findByTestId('proposal-row-p12');
    expect(row).toHaveTextContent('generated: gen-1');
    expect(within(row).getByTestId('queue-env-badge')).toHaveTextContent('Bare Metal');
    fireEvent.click(within(row).getByTestId('review-proposal-p12'));
    expect(takeOpenRequest()).toBe('p12');
  });

  it('drops a proposal once it was sent as it stands, or dismissed', async () => {
    proposal(JSON.stringify({ name: 'gen-1', gap_seconds: 30, stages: [{ steps: [{ unit: 'backend-jvm', fault: 'kill', dose: 0, seconds: 30 }] }] }));
    mount([], 'approval');
    expect(await screen.findByText(/Approval queue is empty/)).toBeInTheDocument();
    sessionStorage.clear();
  });
});

it('counts every environment in one place', () => {
  const k8s = [{ name: 'a', infra_id: 'connect-kubernetes:x' }, { name: 'b', queue: 'queued', infra_id: 'connect-kubernetes:x' }] as unknown as PendingExperiment[];
  const host = [scenario('queued'), scenario('running', 'ffffffffffffffff'), scenario('done', 'dddddddddddddddd')];
  const proposals = [{ profile_id: 'p12', name: 'gen', origin: 'generated: gen', stages: 1 }];
  expect(queueState(k8s, host, proposals).counts).toEqual({ approval: 2, queued: 2, running: 1, waiting: 4 });
  expect(queueState(undefined, host, proposals).loaded).toBe(false);
  const onlyHost = queueState(k8s, host, proposals, { id: 'connect-host:p12', isLegacySingleton: false, bareInfraId: undefined });
  expect(onlyHost.pending).toHaveLength(0);
  expect(onlyHost.counts).toEqual({ approval: 1, queued: 1, running: 1, waiting: 2 });
});
