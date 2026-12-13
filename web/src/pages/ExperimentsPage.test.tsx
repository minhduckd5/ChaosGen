import { beforeEach, expect, it, vi } from 'vitest';
import { cleanup, render, screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { InfraProvider } from '../context/InfraContext';
import { ExperimentsPage } from './ExperimentsPage';
import { CatalogRoute } from './CatalogPage';
import { api } from '../lib/api';
import { draftStageCount, loadDraft } from '../lib/runDraft';
import type { PendingExperiment } from '../types';

vi.mock('../lib/api', () => ({ api: {
  getSettings: vi.fn(), getPending: vi.fn(), getStatus: vi.fn(), getHistory: vi.fn(), getActiveRunLog: vi.fn(),
  listTemplates: vi.fn(), saveTemplate: vi.fn(), approveScript: vi.fn(), armPending: vi.fn(), rejectPending: vi.fn(), rejectAllPending: vi.fn(),
  halt: vi.fn(), runDirect: vi.fn(), updateSettings: vi.fn(),
  checkBatch: vi.fn(), queueBatch: vi.fn(), armBatch: vi.fn(), removeBatch: vi.fn(), getBatchVerdict: vi.fn(), getTargetInventory: vi.fn(),
  listBatchTemplates: vi.fn(), saveBatchTemplate: vi.fn(), deleteBatchTemplate: vi.fn(), listHostFaults: vi.fn(),
} }));

let queue: PendingExperiment[] = [];
const scenario = { name: 'Synthetic example', scenario_id: 'a'.repeat(64), index: 0, target: 'synthetic-service',
  namespace: 'synthetic', fault_types: ['network_latency'], origin: 'catalog' as const, queue: 'queued' as const, consumed: false,
  arm_allowed: true, readiness_state: 'ready' };

beforeEach(() => {
  queue = [];
  sessionStorage.clear();
  vi.mocked(api.listBatchTemplates).mockResolvedValue({ count: 0, templates: [] });
  vi.mocked(api.listTemplates).mockResolvedValue({ count: 0, templates: [] });
  vi.mocked(api.getBatchVerdict).mockRejectedValue(new Error('404'));
  vi.mocked(api.getSettings).mockResolvedValue({ settings: { connect: { primary_driver: 'kubernetes',
    active_kubernetes_profile_id: 'synthetic', kubernetes_profiles: [{ profile_id: 'synthetic', name: 'Synthetic profile', kubeconfig: 'synthetic-config', context: 'synthetic' }] } } });
  vi.mocked(api.getPending).mockImplementation(async () => ({ state: queue.length ? 'pending_approval' : 'idle', count: queue.length, pending: queue }));
  vi.mocked(api.getStatus).mockResolvedValue({ state: 'idle', pending_count: 0 });
  vi.mocked(api.getHistory).mockResolvedValue({ count: 0, runs: [] });
  vi.mocked(api.listHostFaults).mockResolvedValue({ items: [], running: [] });
  vi.mocked(api.getActiveRunLog).mockResolvedValue({ state: 'idle', active: false, lines: [], sources: [] });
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

it('loads a Catalog template into the Run builder, where steps sharing a target are linked', async () => {
  vi.mocked(api.listTemplates).mockResolvedValue({ count: 1, templates: [{ name: 'latency-then-kill', description: 'd',
    hypothesis: null, architecture: 'synthetic', tags: [], source: 'saved', environment: 'kubernetes', unavailable_reason: null,
    gap_seconds: 30, saved_by: 'synthetic', saved_at: null, stages: [
      { steps: [{ slot: 'A', faults: [{ fault_type: 'network_latency', duration: '45s', latency: '150ms' }] }] },
      { steps: [{ slot: 'A', faults: [{ fault_type: 'process_kill', duration: '30s' }] }] }] }] });
  setup();
  await userEvent.click(await screen.findByRole('button', { name: 'Load into run' }));
  expect(screen.getByTestId('added-notice')).toHaveTextContent('as stages 1–2');
  expect(screen.queryByTestId('batch-builder')).toBeNull();                    // stays on the Catalog
  await userEvent.click(screen.getByRole('button', { name: 'Open the Run builder' }));
  expect(await screen.findByTestId('batch-builder')).toBeInTheDocument();
  expect(screen.getByRole('tab', { name: 'Run' })).toHaveAttribute('aria-selected', 'true');
  expect(screen.getByLabelText('Stage 1 step 1 fault')).toHaveValue('network_latency');
  expect(screen.getByLabelText('Stage 1 step 1 duration')).toHaveValue('45s');
  expect(screen.getAllByTestId('linked-target')[0]).toHaveTextContent('linked to 1 other step');
  await userEvent.type(screen.getByLabelText('Stage 2 step 1 target'), 'cart');
  expect(screen.getByLabelText('Stage 1 step 1 target')).toHaveValue('cart');
  expect(screen.getByLabelText('Stage 2 step 1 target')).toHaveValue('cart');
});

it('saves a checked batch to the Catalog only while it is unchanged since Check', async () => {
  vi.mocked(api.checkBatch).mockResolvedValue(CHECKED_EARLY);
  vi.mocked(api.saveBatchTemplate).mockResolvedValue({ saved: true, name: 'my-batch' });
  setup('run');
  const save = await screen.findByRole('button', { name: /Save to catalog/ });
  expect(save).toBeDisabled();
  await userEvent.click(screen.getByRole('button', { name: /^Check$/ }));
  await waitFor(() => expect(save).toBeEnabled());
  await userEvent.click(save);  // opens the Catalog filing first
  await userEvent.selectOptions(screen.getByLabelText('Template architecture'), 'microservices');
  await userEvent.type(screen.getByLabelText('Template tags'), 'CPU, Auto Scaling, cpu');
  await userEvent.type(screen.getByLabelText('Template hypothesis'), 'cart keeps answering');
  await userEvent.click(screen.getByRole('button', { name: 'Save batch' }));
  expect(await screen.findByText(/Saved my-batch to the Catalog/)).toBeInTheDocument();
  expect(api.saveBatchTemplate).toHaveBeenCalledWith(vi.mocked(api.checkBatch).mock.calls[0][0], CHECKED_EARLY.content_id,
    { architecture: 'microservices', tags: ['cpu', 'auto-scaling'], hypothesis: 'cart keeps answering' }, undefined);
  expect(screen.queryByTestId('catalog-filing')).not.toBeInTheDocument();
  expect(api.queueBatch).not.toHaveBeenCalled();
});

const CHECKED_EARLY = { valid: true, content_id: 'f'.repeat(64), estimated_seconds: 30, checks: [], plan: [] };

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
  expect(screen.queryByText(/No experiment runs match/)).not.toBeInTheDocument();
  screen.getByRole('tab', { name: 'History' }).focus();
  await userEvent.keyboard('{ArrowLeft}');
  expect(screen.getByRole('tab', { name: 'Run' })).toHaveAttribute('aria-selected', 'true');
  expect(screen.getByRole('tab', { name: 'Run' })).toHaveFocus();
});

it('shows what users felt apart from the checks, and filters each axis on its own', async () => {
  const row = (run_id: string, outcome: string, resilience?: { class: string; reason?: string }) =>
    ({ run_id, name: `run-${run_id}`, actor: 'synthetic', path_used: 'api_hitl', started_at: '2026-12-10T10:00:00Z',
       status: 'COMPLETED', outcome, resilience });
  vi.mocked(api.getHistory).mockResolvedValue({ count: 3, runs: [
    row('aaaaaaaa1', 'PASS', { class: 'collapsed', reason: 'Users were still affected when the run window closed' }),
    row('bbbbbbbb2', 'PASS', { class: 'resilient' }),
    row('cccccccc3', 'FAIL'),
  ] });
  setup('history');
  const users = await screen.findAllByTestId('history-users');
  expect(users.map(u => u.textContent)).toEqual(['STILL AFFECTED', 'UNAFFECTED', 'RESILIENCE NOT RATED']);
  expect(users[0]).toHaveAttribute('title', expect.stringContaining('still affected'));
  expect(screen.getAllByTestId('history-checks').map(c => c.textContent)).toEqual(['PASS', 'PASS', 'FAIL']);
  expect(screen.getAllByText('checks passed, users affected')).toHaveLength(1);

  await userEvent.click(within(screen.getByRole('group', { name: 'Filter by Users' })).getByRole('button', { name: /STILL AFFECTED/ }));
  expect(screen.getAllByTestId('history-checks')).toHaveLength(1);
  await userEvent.click(within(screen.getByRole('group', { name: 'Filter by System checks' })).getByRole('button', { name: /FAIL/ }));
  expect(screen.getByText('No experiment runs match these filters.')).toBeInTheDocument();
});

it('requires explicit confirmation before a direct authored run', async () => {
  setup('run');
  await userEvent.click(await screen.findByRole('button', { name: 'Advanced JSON' }));
  const submit = await screen.findByTestId('direct-hatch-execute');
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

it('shows a running Bare Metal scenario in Active run detail while the orchestrator is idle', async () => {
  const armed = Math.round(Date.now() / 1000) - 40;
  vi.mocked(api.listHostFaults).mockResolvedValue({ running: ['9a9a9a9a9a9a9a9a'], items: [{ kind: 'scenario',
    profile_id: 'p12', approved_hash: 'h', queued_by: 'owner', queued_at: armed - 60, state: 'running', trusted: true,
    armed_by: 'owner', armed_at: armed, request: { name: 'cpu-then-kill', gap_seconds: 30, stages: [] },
    plan: { run_id: '9a9a9a9a9a9a9a9a', name: 'cpu-then-kill', stages: [{ steps: [{}] }, { steps: [{}] }] } as never,
    steps: [{ run_id: 'aaaaaaaaaaaaaaaa', stage: 1, unit: 'backend-jvm', fault: 'cpu', outcome: 'success' }] }] });
  setup('run');
  const detail = await screen.findByTestId('active-run-detail');
  await waitFor(() => expect(within(detail).getByTestId('active-run-fsm')).toHaveTextContent('bare metal running'));
  expect(detail).toHaveTextContent('9a9a9a9a9a9a9a9a');
  expect(detail).toHaveTextContent('connect-host:p12');
  expect(detail).toHaveTextContent('experiment: cpu-then-kill');
  expect(detail).toHaveTextContent(/elapsed 4\ds/);
  expect(screen.getByTestId('active-run-log')).toHaveTextContent('1 of 2 step(s) finished');
  expect(screen.getByTestId('active-run-log')).toHaveTextContent('stage 1 · cpu on backend-jvm: success');
  expect(screen.getByRole('button', { name: 'EMERGENCY HALT' })).toBeEnabled();
});

it('leaves HALT uncovered while a direct run is still in flight', async () => {
  vi.mocked(api.runDirect).mockImplementation(() => new Promise(() => {}));
  setup('run');
  await userEvent.click(await screen.findByRole('button', { name: 'Advanced JSON' }));
  const submit = await screen.findByTestId('direct-hatch-execute');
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

const CHECKED = { valid: true, content_id: 'c'.repeat(64), estimated_seconds: 90, checks: [{ where: 'batch', check: 'total_time', status: 'pass' as const, detail: 'ok' }],
  plan: [{ stage: 1, mode: 'chain' as const, starts_at_seconds: 0, steps: [{ name: 'my-batch-s1', target: 'default/cart', fault: 'process_kill', kind: 'PodChaos', duration_seconds: 30 }] }] };

it('builds chained and parallel stages, reorders them and sends only what passed Check', async () => {
  vi.mocked(api.checkBatch).mockResolvedValue(CHECKED);
  vi.mocked(api.queueBatch).mockResolvedValue({ queued: true, injected: false, content_id: CHECKED.content_id, names: ['a', 'b'] });
  setup('run');
  await userEvent.type(await screen.findByLabelText('Stage 1 step 1 target'), 'cart');
  await userEvent.click(screen.getByRole('button', { name: /Add chained fault/ }));
  await userEvent.type(screen.getByLabelText('Stage 2 step 1 target'), 'checkout');
  await userEvent.click(within(screen.getByTestId('stage-2')).getByRole('button', { name: /Add parallel fault/ }));
  await userEvent.type(screen.getByLabelText('Stage 2 step 2 target'), 'ads');
  await userEvent.click(screen.getByRole('button', { name: 'Move stage 2 up' }));

  const send = screen.getByRole('button', { name: /Send to queue/ });
  expect(send).toBeDisabled();
  await userEvent.click(screen.getByRole('button', { name: /^Check$/ }));
  await waitFor(() => expect(send).toBeEnabled());
  const batch = vi.mocked(api.checkBatch).mock.calls[0][0] as { stages: { steps: { target: { name: string } }[] }[] };
  expect(batch.stages.map(stage => stage.steps.map(step => step.target.name))).toEqual([['checkout', 'ads'], ['cart']]);

  await userEvent.clear(screen.getByLabelText('Stage 2 step 1 duration'));
  await userEvent.type(screen.getByLabelText('Stage 2 step 1 duration'), '40s');
  expect(send).toBeDisabled(); // any edit needs a new Check
  await userEvent.click(screen.getByRole('button', { name: /^Check$/ }));
  await waitFor(() => expect(send).toBeEnabled());
  await userEvent.click(send);
  expect(await screen.findByText(/Nothing was injected/)).toBeInTheDocument();
  expect(api.queueBatch).toHaveBeenCalledWith(vi.mocked(api.checkBatch).mock.calls[1][0], CHECKED.content_id, undefined, undefined);
});

it('shows every failed check and keeps Send disabled', async () => {
  vi.mocked(api.checkBatch).mockResolvedValue({ ...CHECKED, valid: false, content_id: null, checks: [
    { where: 'stage 1 step 1', check: 'duration', status: 'fail', detail: '200s is over the 120s limit of one step' },
    { where: 'stage 1 step 1', check: 'gate', status: 'fail', detail: 'success check cannot verify the target' }] });
  setup('run');
  await userEvent.click(await screen.findByRole('button', { name: /^Check$/ }));
  expect(await screen.findByText(/120s limit/)).toBeInTheDocument();
  expect(screen.getByText(/cannot verify the target/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /Send to queue/ })).toBeDisabled();
});

const step = (stage: number, stepNo: number, mode: 'chain' | 'parallel', target: string) => ({
  ...scenario, name: `b-s${stage}${stepNo}`, scenario_id: `${stage}${stepNo}`.padEnd(64, 'd'), target, arm_allowed: false,
  batch: { name: 'checkout-chain', content_id: 'e'.repeat(64), stage, step: stepNo, mode, steps_total: 2, gap_seconds: 30 } });

it('arms a queued batch as a whole after confirmation and never offers Arm on one of its steps', async () => {
  queue = [step(1, 1, 'chain', 'cart'), step(2, 1, 'chain', 'checkout')];
  vi.mocked(api.armBatch).mockResolvedValue({ ran: true, outcome: 'PASS', batch: 'checkout-chain', stopped: null, not_run: [],
    stages: [{ stage: 1, step: 1, name: 'b-s11', run_id: 'r1', outcome: 'PASS' }, { stage: 2, step: 1, name: 'b-s21', run_id: 'r2', outcome: 'PASS' }] });
  setup('queue');
  const card = await screen.findByTestId('batch-checkout-chain');
  expect(screen.queryByTestId('arm-run-0')).not.toBeInTheDocument();
  expect(screen.queryByText(/Pending queue is empty/)).not.toBeInTheDocument();
  await userEvent.click(within(card).getByRole('button', { name: /Arm batch/ }));
  expect(api.armBatch).not.toHaveBeenCalled();
  await userEvent.click(screen.getByLabelText(/I verify every target/));
  await userEvent.click(screen.getByRole('button', { name: /CONFIRM & INJECT/ }));
  await waitFor(() => expect(api.armBatch).toHaveBeenCalledWith('e'.repeat(64)));
  expect(await screen.findByText(/Batch checkout-chain: PASS/)).toBeInTheDocument();
});

const VERDICT = { batch: 'checkout-chain', content_id: 'e'.repeat(64), outcome: 'FAIL', stopped: 'stage 2 ended FAIL',
  headline: 'FAIL: 1 of 2 stage(s) passed; stage 2 ended FAIL', finished_at: '2026-11-24T01:00:00Z', armed_by: 'tester',
  stages: [{ stage: 1, mode: 'chain' as const, outcome: 'PASS', steps: [{ step: 1, name: 'b-s11', target: 'synthetic/cart', run_id: 'r1', outcome: 'PASS', effect: 'CPU rose' }] },
    { stage: 2, mode: 'chain' as const, outcome: 'FAIL', steps: [{ step: 1, name: 'b-s21', target: 'synthetic/checkout', run_id: 'r2', outcome: 'FAIL', recovery: 'fail' }] }],
  services: [{ target: 'synthetic/cart', outcome: 'PASS', results: [{ stage: 1, name: 'b-s11', outcome: 'PASS' }] },
    { target: 'synthetic/checkout', outcome: 'FAIL', results: [{ stage: 2, name: 'b-s21', outcome: 'FAIL' }] }] };

it('shows the batch verdict per stage and per service after Arm', async () => {
  queue = [step(1, 1, 'chain', 'cart'), step(2, 1, 'chain', 'checkout')];
  vi.mocked(api.armBatch).mockResolvedValue({ ran: true, outcome: 'FAIL', batch: 'checkout-chain', stopped: 'stage 2 ended FAIL',
    not_run: [], stages: [], verdict: VERDICT });
  setup('queue');
  await userEvent.click(within(await screen.findByTestId('batch-checkout-chain')).getByRole('button', { name: /Arm batch/ }));
  await userEvent.click(screen.getByLabelText(/I verify every target/));
  await userEvent.click(screen.getByRole('button', { name: /CONFIRM & INJECT/ }));
  const view = await screen.findByTestId('batch-verdict');
  expect(within(view).getByText(/checkout-chain: FAIL: 1 of 2 stage\(s\) passed/)).toBeInTheDocument();
  expect(within(view).getByText('stage 2 (chain): FAIL')).toBeInTheDocument();
  expect(within(view).getByText(/recovery fail/)).toBeInTheDocument();
  expect(within(view).getByText(/stage 1 PASS/)).toBeInTheDocument();
});

it('shows the last saved batch verdict when nothing is queued', async () => {
  vi.mocked(api.getBatchVerdict).mockResolvedValue(VERDICT);
  setup('queue');
  const view = await screen.findByTestId('batch-verdict');
  expect(within(view).getByText('Last batch')).toBeInTheDocument();
  expect(within(view).getByText(/by tester/)).toBeInTheDocument();
});

it('offers Arm for a complete parallel batch but not for an incomplete one', async () => {
  queue = [step(1, 1, 'parallel', 'cart'), step(1, 2, 'parallel', 'checkout')];
  setup('queue');
  const card = await screen.findByTestId('batch-checkout-chain');
  expect(within(card).getByRole('button', { name: /Arm batch/ })).toBeEnabled();
  expect(within(card).getByText(/parallel 2/)).toBeInTheDocument();
});

it('does not offer Arm for an incomplete batch', async () => {
  queue = [step(1, 1, 'chain', 'cart')];
  setup('queue');
  const card = await screen.findByTestId('batch-checkout-chain');
  expect(within(card).getByRole('button', { name: /Arm batch/ })).toBeDisabled();
  expect(within(card).getByText(/Incomplete: 1 of 2 steps/)).toBeInTheDocument();
});

it('offers to set up a target that failed the gate, in place', async () => {
  vi.mocked(api.checkBatch).mockResolvedValue({ ...CHECKED, valid: false, content_id: null, checks: [
    { where: 'stage 1 step 1', check: 'gate', status: 'fail', detail: "readiness_state='requires_setup'. Target default/cart has no verified workload role yet." }] });
  vi.mocked(api.getTargetInventory).mockResolvedValue({ profile: 'synthetic', default_namespace: 'default', scope: 'cluster',
    namespaces: { default: [{ name: 'cart', role: null, blocked: false, has_check: false, has_abort: false }] } });
  setup('run');
  await userEvent.click(await screen.findByRole('button', { name: /^Check$/ }));
  await userEvent.click(await screen.findByRole('button', { name: 'Set up default/cart' }));
  expect(await screen.findByTestId('builder-target-setup')).toHaveTextContent('Set up default/cart, then Check again.');
  await waitFor(() => expect(api.getTargetInventory).toHaveBeenCalledOnce());
});

it('picks the batch profile from connected profiles and switches the active one only after confirmation', async () => {
  vi.mocked(api.getSettings).mockResolvedValue({ settings: { connect: { primary_driver: 'kubernetes', active_kubernetes_profile_id: 'synthetic',
    kubernetes_profiles: [{ profile_id: 'synthetic', name: 'Synthetic profile', kubeconfig: 'a', context: 'a' },
      { profile_id: 'other', name: 'Other profile', kubeconfig: 'b', context: 'b' }] } } });
  vi.mocked(api.updateSettings).mockResolvedValue({ saved: true } as never);
  setup('run');
  const select = await screen.findByLabelText('Execution profile');
  await waitFor(() => expect(within(select).getAllByRole('option')).toHaveLength(2));
  const other = within(select).getAllByRole('option').find(o => !o.textContent?.includes('(active)'))!;
  await userEvent.selectOptions(select, other);
  expect(screen.getByText(/not the active profile/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Make active' }));
  expect(api.updateSettings).not.toHaveBeenCalled();
  await userEvent.click(screen.getByLabelText(/changes the active profile/));
  await userEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Make active' }));
  await waitFor(() => expect(api.updateSettings).toHaveBeenCalledOnce());
});

it('keeps HALT enabled in the gap between batch stages', async () => {
  vi.mocked(api.getStatus).mockResolvedValue({ state: 'pending_approval', pending_count: 1, run_in_progress: true });
  setup('run');
  await waitFor(() => expect(screen.getByRole('button', { name: 'EMERGENCY HALT' })).toBeEnabled());
});


const copy = (queueId: string, stage: number, target: string) => {
  const row = step(stage, 1, 'chain', target);
  return { ...row, name: `${row.name}-${queueId}`, scenario_id: `${queueId}${stage}`.padEnd(64, 'c'),
    batch: { ...row.batch, queue_id: queueId } };
};

it('shows each copy of a batch as its own card, armed by its queue_id', async () => {
  queue = [copy('aaa111', 1, 'cart'), copy('aaa111', 2, 'checkout'), copy('bbb222', 1, 'cart'), copy('bbb222', 2, 'checkout')];
  vi.mocked(api.armBatch).mockResolvedValue({ ran: true, outcome: 'PASS', batch: 'checkout-chain', stopped: null, not_run: [], stages: [] });
  setup('queue');
  const cards = await screen.findAllByTestId('batch-checkout-chain');
  expect(cards).toHaveLength(2);
  expect(within(cards[1]).getByText(/copy bbb222/)).toBeInTheDocument();
  await userEvent.click(within(cards[1]).getByRole('button', { name: /Arm batch/ }));
  await userEvent.click(screen.getByLabelText(/I verify every target/));
  await userEvent.click(screen.getByRole('button', { name: /CONFIRM & INJECT/ }));
  await waitFor(() => expect(api.armBatch).toHaveBeenCalledWith('bbb222'));
});

it('removes one queued copy after confirmation without injecting', async () => {
  queue = [copy('aaa111', 1, 'cart'), copy('aaa111', 2, 'checkout')];
  vi.mocked(api.removeBatch).mockResolvedValue({ removed: true, batch: 'checkout-chain', queue_id: 'aaa111', names: [] });
  setup('queue');
  const card = await screen.findByTestId('batch-checkout-chain');
  await userEvent.click(within(card).getByRole('button', { name: /Remove checkout-chain from the queue/ }));
  expect(api.removeBatch).not.toHaveBeenCalled();
  expect(screen.getByText(/Nothing is injected/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: /Remove from queue/ }));
  await waitFor(() => expect(api.removeBatch).toHaveBeenCalledWith('aaa111'));
  expect(api.armBatch).not.toHaveBeenCalled();
});

it('marks the copy the batch runner is running, without Remove, Arm or an "incomplete" warning', async () => {
  const waiting = copy('aaa111', 2, 'checkout');  // stage 1 already taken by the run; stage 2 waits
  queue = [{ ...waiting, batch: { ...waiting.batch, stages_total: 2 } }];
  vi.mocked(api.getStatus).mockResolvedValue({ state: 'pending_approval', pending_count: 1, run_in_progress: true,
    running_batch: 'aaa111' } as never);
  setup('queue');
  const card = await screen.findByTestId('batch-checkout-chain');
  expect(await within(card).findByTestId('batch-running')).toHaveTextContent('Running. 1 of 2 step(s) started; stage 2 waits');
  expect(within(card).queryByText(/Incomplete/)).not.toBeInTheDocument();
  expect(card).toHaveTextContent('2 fault(s) in 2 stage(s)');  // the whole batch, not only the stage left
  expect(within(card).getByRole('button', { name: /Remove checkout-chain/ })).toBeDisabled();
  expect(within(card).getByRole('button', { name: /Arm batch/ })).toBeDisabled();
  expect(screen.getByRole('button', { name: /EMERGENCY HALT/i })).toBeEnabled();
});

it('names the stage being run even before the queue has refreshed after Arm', async () => {
  const first = copy('aaa111', 1, 'cart');
  queue = [first, copy('aaa111', 2, 'checkout')];  // stage 1 rows not yet gone: the queue polls behind
  vi.mocked(api.getStatus).mockResolvedValue({ state: 'injecting', pending_count: 2, run_in_progress: true,
    running_batch: 'aaa111', active_run: { name: first.name } } as never);
  setup('queue');
  const card = await screen.findByTestId('batch-checkout-chain');
  expect(await within(card).findByTestId('batch-running')).toHaveTextContent(
    'Running stage 1. 1 of 2 step(s) started; stage 2 waits for the earlier stage to pass.');
});

it('clears the last batch summary from the page until a newer batch finishes', async () => {
  localStorage.clear();
  vi.mocked(api.getBatchVerdict).mockResolvedValue(VERDICT);
  setup('queue');
  const view = await screen.findByTestId('batch-verdict');
  await userEvent.click(within(view).getByRole('button', { name: /Clear/ }));
  expect(screen.queryByTestId('batch-verdict')).not.toBeInTheDocument();
  cleanup();

  setup('queue');  // a reload keeps it cleared
  await screen.findByText(/Pending queue is empty/);
  expect(screen.queryByTestId('batch-verdict')).not.toBeInTheDocument();
  cleanup();

  vi.mocked(api.getBatchVerdict).mockResolvedValue({ ...VERDICT, finished_at: '2026-11-25T09:00:00Z' });
  setup('queue');  // the next batch's summary shows again
  expect(await screen.findByTestId('batch-verdict')).toBeInTheDocument();
  localStorage.clear();
});

it('shows the batch resilience class next to the step outcomes', async () => {
  localStorage.clear();
  vi.mocked(api.getBatchVerdict).mockResolvedValue({ ...VERDICT, resilience: {
    class: 'recovered', reason: 'Users were affected (frontend error_rate; 2 impact minute(s)) and it ended before the run window closed.' } });
  setup('queue');
  const line = await screen.findByTestId('batch-resilience');
  expect(line).toHaveTextContent('RECOVERED · Users were affected (frontend error_rate; 2 impact minute(s))');
  expect(line.querySelector('[data-role]')).toHaveAttribute('data-role', 'recovered');
  localStorage.clear();
});

it('clears a Kubernetes draft after confirmation, so the next Catalog load starts it again', async () => {
  setup('run');
  await userEvent.type(await screen.findByLabelText('Stage 1 step 1 target'), 'cart');
  await waitFor(() => expect(draftStageCount()).toBe(1));
  await userEvent.click(screen.getByRole('button', { name: /Clear draft/ }));
  await userEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Clear' }));
  expect(screen.getByLabelText('Stage 1 step 1 target')).toHaveValue('');
  await waitFor(() => expect(draftStageCount()).toBe(0));
  expect(loadDraft().name).toBe('my-batch');
});
