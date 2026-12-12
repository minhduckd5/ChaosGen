import { beforeEach, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { BatchBuilder } from './BatchBuilder';
import { api } from '../lib/api';

vi.mock('../lib/api', () => ({ api: {
  getSettings: vi.fn(), checkBatch: vi.fn(), queueBatch: vi.fn(), saveBatchTemplate: vi.fn(), getTargetInventory: vi.fn(),
  detectTools: vi.fn(), updateSettings: vi.fn(), setUpTarget: vi.fn(),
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

it('opens the inline target setup with its Save button visible and asks for a new Check', async () => {
  vi.mocked(api.checkBatch).mockResolvedValue({ valid: false, content_id: null, estimated_seconds: null,
    checks: [{ where: 'stage 1 step 1', check: 'gate', status: 'fail', detail: 'no abort condition' }],
    plan: [{ stage: 1, mode: 'chain', starts_at_seconds: 0, steps: [{ name: 'a', target: 'default/cart' }] }] } as never);
  vi.mocked(api.getTargetInventory).mockResolvedValue({ profile: 'p', default_namespace: 'default', scope: 'cluster',
    namespaces: { default: [{ name: 'cart', role: 'application', blocked: false, has_check: true, has_abort: false }] } } as never);
  vi.mocked(api.getSettings).mockResolvedValue({ settings: { connect: {
    kubernetes_profiles: [{ profile_id: 'lab', profile_name: 'lab', kubeconfig: 'k', context: 'c' }], active_kubernetes_profile_id: 'lab' } } } as never);
  vi.mocked(api.setUpTarget).mockResolvedValue({ saved: true, role: 'application', has_check: true, has_abort: true });
  renderBuilder();
  await userEvent.click(await screen.findByRole('button', { name: /^Check$/ }));
  await userEvent.click(await screen.findByRole('button', { name: 'Set up default/cart' }));
  const setup = await screen.findByTestId('builder-target-setup');
  const save = await within(setup).findByRole('button', { name: 'Save target setup' });
  expect(save).toBeVisible();
  await userEvent.click(save);
  expect(await within(setup).findByText('Saved. Press Check again to use it.')).toBeInTheDocument();
  expect(within(setup).queryByText(/Stage again/)).toBeNull();
});

type Stages = { stages: { steps: { target: { name: string } }[] }[] };
const lastChecked = () => {
  const calls = vi.mocked(api.checkBatch).mock.calls;
  return (calls[calls.length - 1][0] as Stages).stages.map(stage => stage.steps.map(step => step.target.name));
};

async function twoInParallel() {
  renderBuilder();
  await userEvent.type(await screen.findByLabelText('Stage 1 step 1 target'), 'cart');
  await userEvent.click(screen.getByRole('button', { name: /Add parallel fault/ }));
  await userEvent.type(screen.getByLabelText('Stage 1 step 2 target'), 'email');
  await userEvent.click(screen.getByRole('button', { name: /^Check$/ }));
  await waitFor(() => expect(lastChecked()).toEqual([['cart', 'email']]));
}

it('takes a fault out of a parallel stage into its own chained stage with a button', async () => {
  await twoInParallel();
  await userEvent.click(screen.getByRole('button', { name: 'Make stage 1 step 2 its own chained stage' }));
  expect(screen.queryByRole('button', { name: /its own chained stage/ })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: /^Check$/ }));
  await waitFor(() => expect(lastChecked()).toEqual([['cart'], ['email']]));
});

it('drops a dragged fault between stages as a new chained stage', async () => {
  const { fireEvent } = await import('@testing-library/react');
  await twoInParallel();
  const grip = within(screen.getByTestId('stage-1')).getAllByTitle(/Drag to another stage/)[1];
  fireEvent.dragStart(grip);
  const before = await screen.findByTestId('new-stage-zone-0');  // zones appear only while a step is dragged
  expect(screen.getByTestId('new-stage-zone-1')).toBeInTheDocument();
  fireEvent.dragOver(before);
  fireEvent.drop(before);
  expect(screen.queryByTestId('new-stage-zone-0')).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: /^Check$/ }));
  await waitFor(() => expect(lastChecked()).toEqual([['email'], ['cart']]));
});

it('exports the draft with its filing and imports one back, asking before it replaces a draft', async () => {
  const { exportFile, parseImport } = await import('../lib/runDraft');
  const file = exportFile({ name: 'chain', gap_seconds: 45, pinned_infra_id: 'p', stages: [{ steps: [
    { name: 'chain-s1', target: { name: 'cart', namespace: 'shop' }, pinned_infra_id: 'p',
      faults: [{ fault_type: 'resource_exhaustion', duration: '45s', memory_bytes: '512Mi' }] }] }] } as never,
    { architecture: 'microservices', tags: ['oom'], hypothesis: 'restarts' });
  expect(file).not.toContain('pinned_infra_id');
  const draft = parseImport(file);
  expect([draft.name, draft.gap, draft.stages[0].steps[0].fault, draft.stages[0].steps[0].memory, draft.filing])
    .toEqual(['chain', 45, 'memory_stress', '512Mi', { architecture: 'microservices', tags: ['oom'], hypothesis: 'restarts' }]);
  expect(() => parseImport('{"name": "x", "stages": [{"steps": [{"target": {"name": "a"}, "faults": [{"fault_type": "dns"}]}]}]}'))
    .toThrow('the Run builder has no dns fault');
  expect(() => parseImport('not json')).toThrow('The file is not JSON.');

  renderBuilder();
  await userEvent.type(await screen.findByLabelText('Stage 1 step 1 target'), 'cart');  // the draft now has content
  await userEvent.upload(screen.getByLabelText('Import draft file'), new File([file], 'chain.chaosgen.json', { type: 'application/json' }));
  expect(await screen.findByRole('alertdialog')).toHaveTextContent('Importing chain replaces it');
  await userEvent.click(screen.getByRole('button', { name: 'Replace' }));
  expect(await screen.findByText(/Imported chain: 1 stage/)).toBeInTheDocument();
  expect(screen.getByLabelText('Batch name')).toHaveValue('chain');
  expect(screen.getByLabelText('Stage 1 step 1 memory')).toHaveValue('512Mi');

  await userEvent.upload(screen.getByLabelText('Import draft file'), new File(['[]'], 'bad.json'));
  expect(await screen.findByText(/Import failed: The batch has no name/)).toBeInTheDocument();
});

it('calls a kill duration a watch window and sends a repeat only when one is set', async () => {
  renderBuilder();
  await screen.findByLabelText('Stage 1 step 1 fault');  // pod kill is the default fault
  expect(screen.getByText('Watch window')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: /^Check$/ }));
  await waitFor(() => expect(sentFault()).toEqual({ fault_type: 'process_kill', duration: '30s' }));
  await userEvent.type(screen.getByLabelText('Stage 1 step 1 repeat'), '10s');
  await userEvent.click(screen.getByRole('button', { name: /^Check$/ }));
  await waitFor(() => expect(sentFault()).toEqual({ fault_type: 'process_kill', duration: '30s', repeat_every: '10s' }));
  await userEvent.selectOptions(screen.getByLabelText('Stage 1 step 1 fault'), 'pod_failure');
  expect(screen.queryByLabelText('Stage 1 step 1 repeat')).not.toBeInTheDocument();  // pod failure already holds
  expect(screen.queryByText('Watch window')).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: /^Check$/ }));
  await waitFor(() => expect(sentFault()).toEqual({ fault_type: 'pod_failure', duration: '30s' }));
});

const hostSettings = { settings: { connect: {
  kubernetes_profiles: [{ profile_id: 'k1', name: 'kube boutique', kubeconfig_path: '/k', context: 'lab' }],
  active_kubernetes_profile_id: 'k1',
  host_profiles: [{ profile_id: 'p12', name: 'plan12', hostname: '10.50.1.231', telemetry: { max_fault_seconds: 120, units: [
    { name: 'backend-jvm', resources: 'jvm_actuator', job: 'app', instance: '', role: 'target', ssh_host: '10.50.1.231',
      service: 'petclinic.service', allowed_faults: ['cpu', 'memory', 'kill', 'stop'] },
    { name: 'frontend-host', resources: 'node_exporter', job: 'nodes', instance: '', role: 'target', ssh_host: '10.50.1.230',
      service: 'nginx.service', allowed_faults: ['cpu', 'latency'] },
    { name: 'backend-host', resources: 'node_exporter', job: 'nodes', instance: '', role: 'protected', allowed_faults: [] }] } }],
} } };

it('switches to the Bare Metal stage editor when the execution profile is a host, and back', async () => {
  vi.mocked(api.getSettings).mockResolvedValue(hostSettings as never);
  renderBuilder();
  const select = await screen.findByLabelText('Execution profile');
  await waitFor(() => expect(within(select).getAllByRole('option')).toHaveLength(2));
  expect(screen.getByLabelText('Stage 1 step 1 target')).toBeInTheDocument();
  await userEvent.selectOptions(select, 'connect-host:p12');
  expect(await screen.findByTestId('host-scenario-builder')).toBeInTheDocument();
  expect(screen.queryByLabelText('Stage 1 step 1 target')).toBeNull();
  expect(screen.getByLabelText('Stage 1 step 1 unit')).toHaveValue('backend-jvm');
  expect(screen.getByText(/Protected, never targeted: backend-host/)).toBeInTheDocument();
  await userEvent.selectOptions(select, 'connect-kubernetes:k1');
  expect(await screen.findByLabelText('Stage 1 step 1 target')).toBeInTheDocument();
});

it('adds a fault drafted on the Analyze page as a stage of its Bare Metal profile', async () => {
  sessionStorage.setItem('chaosgen.host-fault-draft', JSON.stringify(
    { profile_id: 'p12', request: { unit: 'backend-jvm', fault: 'kill', dose: 0, seconds: 30 }, reason: 'restarts' }));
  vi.mocked(api.getSettings).mockResolvedValue(hostSettings as never);
  renderBuilder();
  expect(await screen.findByTestId('host-fault-drafted')).toHaveTextContent('restarts');
  expect(screen.getByLabelText('Stage 1 step 1 fault')).toHaveValue('kill');
  expect(screen.getByLabelText('Stage 1 step 1 seconds')).toHaveValue(30);
  expect(sessionStorage.getItem('chaosgen.host-fault-draft')).toBeNull();
});

it('sends a draft loaded from a proposal with that proposal, and says so', async () => {
  sessionStorage.setItem('chaosgen.run-draft', JSON.stringify({ name: 'repro-cpu', description: '', gap: 30,
    profile: '', pristine: false, proposal: 'a1b2c3d4e5f60718',
    stages: [{ id: 1, steps: [{ id: 2, target: 'application', namespace: 'lab-monolith', fault: 'resource_exhaustion',
      duration: '60s', cpu: '50' }] }] }));
  vi.mocked(api.checkBatch).mockResolvedValue({ valid: true, content_id: 'c'.repeat(64), checks: [], plan: [], estimated_seconds: 60 });
  vi.mocked(api.queueBatch).mockResolvedValue({ queued: true, injected: false, content_id: 'c'.repeat(64), names: ['repro-cpu-s1'] });
  renderBuilder();
  expect(await screen.findByTestId('draft-proposal')).toHaveTextContent('a1b2c3d4');
  await userEvent.click(screen.getByRole('button', { name: /^Check$/ }));
  await userEvent.click(await screen.findByRole('button', { name: /Send to queue/ }));
  await waitFor(() => expect(api.queueBatch).toHaveBeenCalledWith(expect.anything(), 'c'.repeat(64), undefined, 'a1b2c3d4e5f60718'));
});
