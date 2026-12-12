import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { api } from '../lib/api';
import { InfraProvider } from '../context/InfraContext';
import { PendingApprovals } from './PendingApprovals';
import { takeOpenRequest } from './HostScenarioBuilder';
import { queueState } from '../lib/queue';
import type { HostFaultRow, HostProposal } from '../lib/hostFaults';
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

function mount(rows: HostFaultRow[], stage: 'queued' | 'approval' = 'queued', proposals: HostProposal[] = []) {
  vi.spyOn(api, 'getSettings').mockResolvedValue({ settings: {} });
  vi.spyOn(api, 'listHostProposals').mockResolvedValue({ items: proposals });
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

  it('says where a queued scenario came from: a generated proposal or the Run builder', async () => {
    mount([{ ...scenario('queued'), origin: { kind: 'proposal', proposal_id: 'a1b2c3d4e5f60718', trigger: 'auto', source: 'model',
      model: 'openai / openclaw-full' } }, scenario('queued', '6d6d6d6d6d6d6d6d')]);
    const generated = await screen.findByTestId('host-queue-row-5c5c5c5c5c5c5c5c');
    expect(within(generated).getByTestId('host-queue-origin')).toHaveTextContent('Auto · openai / openclaw-full');
    expect(within(screen.getByTestId('host-queue-row-6d6d6d6d6d6d6d6d')).getByTestId('host-queue-origin')).toHaveTextContent('Run builder');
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

const proposalOf = (id = 'a1b2c3d4e5f60718'): HostProposal => ({ id, profile_id: 'p12', state: 'proposed', created_at: 1796054700,
  created_by: 'operator', trigger: 'auto', source: 'model', model: 'openai / openclaw-full',
  window: { observation_start: 1796054100, observation_end: 1796054700 },
  anomalies: [{ id: 'deviation:backend-jvm:restarts', kind: 'deviation' }],
  scenario: { name: 'crash-under-load', mode: 'combined', group_id: 'group-1', explains: ['deviation:backend-jvm:restarts'],
    why: 'restart caused the latency', content_id: 'c'.repeat(64), estimated_seconds: 30, adjustments: [],
    request: { name: 'crash-under-load', gap_seconds: 30, stages: [{ steps: [{ unit: 'backend-jvm', fault: 'kill', dose: 0, seconds: 30 }] }] } } });

describe('generated proposals in Pending approvals', () => {
  it('lists an automatic proposal with its anomaly, origin and environment, and approves it into the queue', async () => {
    mount([], 'approval', [proposalOf()]);
    const approve = vi.spyOn(api, 'approveHostProposal').mockResolvedValue({ approved: true, run_id: 'feedfeedfeedfeed' });
    const row = await screen.findByTestId('proposal-row-a1b2c3d4e5f60718');
    expect(row).toHaveTextContent('crash-under-load');
    expect(row).toHaveTextContent('backend-jvm restarts');
    expect(row).toHaveTextContent('Auto · openai / openclaw-full');
    expect(within(row).getByTestId('queue-env-badge')).toHaveTextContent('Bare Metal');
    fireEvent.click(within(row).getByRole('button', { name: 'Approve' }));
    await waitFor(() => expect(approve).toHaveBeenCalledWith('a1b2c3d4e5f60718'));
    const notice = await screen.findByRole('status');
    expect(notice).toHaveTextContent('crash-under-load moved to the pending queue after a fresh Check. Nothing was injected. Open pending queue');
    expect(notice.textContent!.match(/Nothing was injected/g)).toHaveLength(1);  // was said twice
  });

  it('says which hints the model was given, and nothing for a rule draft', async () => {
    mount([], 'approval', [{ ...proposalOf(), hints: { entries: ['heap-then-crash', 'heap-only'], rejections: 1 } },
      { ...proposalOf('0e0e0e0e0e0e0e0e'), source: 'fallback', hints: null }]);
    expect(await screen.findByTestId('proposal-hints-a1b2c3d4e5f60718'))
      .toHaveTextContent('Model given 2 Catalog entries and 1 rejection as hints');
    expect(screen.getByTestId('proposal-hints-a1b2c3d4e5f60718')).toHaveAttribute('title', 'Catalog entries given: heap-then-crash, heap-only');
    expect(screen.queryByTestId('proposal-hints-0e0e0e0e0e0e0e0e')).toBeNull();
  });

  it('cancels a reject without calling the API', async () => {
    mount([], 'approval', [proposalOf()]);
    const reject = vi.spyOn(api, 'rejectHostProposal').mockResolvedValue({ rejected: true });
    fireEvent.click(await screen.findByRole('button', { name: 'Reject' }));
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByTestId('reject-form-a1b2c3d4e5f60718')).toBeNull();
    expect(reject).not.toHaveBeenCalled();
  });

  it('shows why an approval was refused and keeps the proposal', async () => {
    mount([], 'approval', [proposalOf()]);
    vi.spyOn(api, 'approveHostProposal').mockRejectedValue(new Error('The scenario changed since it was checked. Check it again.'));
    fireEvent.click(await screen.findByRole('button', { name: 'Approve' }));
    expect(await screen.findByText(/changed since it was checked/)).toBeInTheDocument();
    expect(screen.getByTestId('proposal-row-a1b2c3d4e5f60718')).toBeInTheDocument();
  });

  it('rejects, saves to the Catalog, or opens a proposal in the Run builder', async () => {
    mount([], 'approval', [proposalOf()]);
    const reject = vi.spyOn(api, 'rejectHostProposal').mockResolvedValue({ rejected: true });
    const saved = vi.spyOn(api, 'batchFromProposal').mockResolvedValue({ saved: true, name: 'crash-under-load' });
    const template = vi.spyOn(api, 'templateFromProposal').mockResolvedValue({ saved: true, name: 'crash-under-load' });
    fireEvent.click(await screen.findByRole('button', { name: 'Save as batch' }));
    await waitFor(() => expect(saved).toHaveBeenCalledWith('a1b2c3d4e5f60718'));
    fireEvent.click(screen.getByRole('button', { name: 'Save as template' }));
    await waitFor(() => expect(template).toHaveBeenCalledWith('a1b2c3d4e5f60718'));
    fireEvent.click(screen.getByRole('button', { name: 'Reject' }));
    expect(screen.getByTestId('reject-form-a1b2c3d4e5f60718')).toBeInTheDocument();   // a note is offered, not required
    fireEvent.change(screen.getByLabelText('Reject reason'), { target: { value: '  too wide for a first run ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Reject' }));
    await waitFor(() => expect(reject).toHaveBeenCalledWith('a1b2c3d4e5f60718', 'too wide for a first run'));
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
    expect(JSON.parse(sessionStorage.getItem('chaosgen.host-scenario.p12')!).stages[0].steps[0]).toMatchObject({ unit: 'backend-jvm', fault: 'kill' });
    expect(JSON.parse(sessionStorage.getItem('chaosgen.host-scenario.p12')!).proposal).toBe('a1b2c3d4e5f60718');
    expect(takeOpenRequest()).toBe('p12');
  });

  it('shows a Boutique proposal as Kubernetes, without Bare Metal Catalog actions, and edits its batch in the Run builder', async () => {
    const base = proposalOf('0f0f0f0f0f0f0f0f');
    const batch = { name: 'repro-cpu', gap_seconds: 30, stages: [{ steps: [{ name: 'repro-cpu-s1', rollback: true,
      pinned_infra_id: 'connect-kubernetes:boutiq01aaaa',
      target: { type: 'service', name: 'productcatalogservice', namespace: 'default' },
      faults: [{ fault_type: 'resource_exhaustion', duration: '60s', cpu_percent: 10 }] }] }] };
    mount([], 'approval', [{ ...base, profile_id: 'boutique-lab', kind: 'kubernetes',
      scenario: { ...base.scenario, batch } }]);
    const row = await screen.findByTestId('proposal-row-0f0f0f0f0f0f0f0f');
    expect(within(row).getByTestId('queue-env-badge')).toHaveTextContent('Kubernetes');
    expect(row).toHaveTextContent('connect-kubernetes:boutiq01aaaa');
    expect(within(row).queryByRole('button', { name: 'Save as batch' })).toBeNull();
    expect(within(row).queryByRole('button', { name: 'Save as template' })).toBeNull();
    fireEvent.click(within(row).getByRole('button', { name: 'Edit' }));
    const draft = JSON.parse(sessionStorage.getItem('chaosgen.run-draft')!);
    expect(draft.stages[0].steps[0]).toMatchObject({ target: 'productcatalogservice', fault: 'resource_exhaustion' });
    expect(draft.proposal).toBe('0f0f0f0f0f0f0f0f');                      // a run sent from it answers this incident
    expect(draft.profile).toBe('connect-kubernetes:boutiq01aaaa');         // on the system it was generated for
    expect(sessionStorage.getItem('chaosgen.host-scenario.boutique-lab')).toBeNull();
  });
});

it('counts every environment in one place', () => {
  const k8s = [{ name: 'a', infra_id: 'connect-kubernetes:x' }, { name: 'b', queue: 'queued', infra_id: 'connect-kubernetes:x' }] as unknown as PendingExperiment[];
  const host = [scenario('queued'), scenario('running', 'ffffffffffffffff'), scenario('done', 'dddddddddddddddd')];
  const proposals = [proposalOf()];
  expect(queueState(k8s, host, proposals).counts).toEqual({ approval: 2, queued: 2, running: 1, waiting: 4 });
  expect(queueState(undefined, host, proposals).loaded).toBe(false);
  const onlyHost = queueState(k8s, host, proposals, { id: 'connect-host:p12', isLegacySingleton: false, bareInfraId: undefined });
  expect(onlyHost.pending).toHaveLength(0);
  expect(onlyHost.counts).toEqual({ approval: 1, queued: 1, running: 1, waiting: 2 });
});
