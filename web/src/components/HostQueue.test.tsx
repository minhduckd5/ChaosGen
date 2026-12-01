import { afterEach, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { api } from '../lib/api';
import { HostQueue } from './HostQueue';
import type { HostFaultRow } from '../lib/hostFaults';

afterEach(() => vi.restoreAllMocks());

const step = (run_id: string, unit: string, fault: string) => ({ run_id, unit, fault, dose: 0, seconds: 30, dose_unit: null,
  expiry: 'timer', ssh: { host: '10.50.1.231', user: 'aio-chaos', port: 22, jump_hosts: [] }, wrapper_argv: [], revert_argv: [],
  executes: false });
const scenario = (state: HostFaultRow['state']): HostFaultRow => ({ kind: 'scenario', profile_id: 'p12', approved_hash: 'h',
  queued_by: 'owner', queued_at: 1796054700, state, trusted: true, request: { name: 's', gap_seconds: 30, stages: [] },
  plan: { ...step('5c5c5c5c5c5c5c5c', '', ''), name: 'crash-loop', gap_seconds: 30, stages: [
    { steps: [step('aaaaaaaaaaaaaaaa', 'backend-jvm', 'kill')] }, { steps: [step('bbbbbbbbbbbbbbbb', 'backend-jvm', 'kill')] }] } as never,
  steps: state === 'running' ? [{ run_id: 'aaaaaaaaaaaaaaaa', stage: 1, unit: 'backend-jvm', fault: 'kill', outcome: 'success' }] : [] });

function mount(rows: HostFaultRow[]) {
  vi.spyOn(api, 'listHostFaults').mockResolvedValue({ items: rows, running: rows.filter(r => r.state === 'running').map(r => r.plan.run_id) });
  render(<QueryClientProvider client={new QueryClient()}><HostQueue /></QueryClientProvider>);
}

it('arms a queued scenario only after an in-page confirm', async () => {
  mount([scenario('queued')]);
  const arm = vi.spyOn(api, 'armHostFault').mockResolvedValue({ run_id: '5c5c5c5c5c5c5c5c', state: 'running' });
  fireEvent.click(await screen.findByRole('button', { name: 'Arm' }));
  expect(arm).not.toHaveBeenCalled();
  expect(screen.getByText('Run Scenario crash-loop now?')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Confirm arm' }));
  await waitFor(() => expect(arm).toHaveBeenCalledWith('5c5c5c5c5c5c5c5c'));
});

it('shows a running scenario step by step with Halt, and hides finished runs', async () => {
  mount([scenario('running'), { ...scenario('done'), plan: { ...scenario('done').plan, run_id: 'dddddddddddddddd' } }]);
  const halt = vi.spyOn(api, 'haltHostFault').mockResolvedValue({ run_id: '5c5c5c5c5c5c5c5c', halt: 'requested' });
  const row = await screen.findByTestId('host-queue-row-5c5c5c5c5c5c5c5c');
  expect(row).toHaveTextContent('1 kill on backend-jvm (10.50.1.231), 30s · success');
  expect(screen.queryByTestId('host-queue-row-dddddddddddddddd')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Halt' }));
  await waitFor(() => expect(halt).toHaveBeenCalledWith('5c5c5c5c5c5c5c5c'));
});
