import { afterEach, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { api } from '../lib/api';
import { blockedReason, HostScenarioBuilder, hostStageCount, loadIntoBuilder } from './HostScenarioBuilder';

afterEach(() => { vi.restoreAllMocks(); sessionStorage.clear(); });

const units = [
  { name: 'backend-jvm', resources: 'jvm_actuator' as const, job: 'app', instance: '', role: 'target' as const, ssh_host: '10.50.1.231',
    service: 'petclinic.service', allowed_faults: ['cpu' as const, 'kill' as const] },
  { name: 'frontend-host', resources: 'node_exporter' as const, job: 'nodes', instance: '', role: 'target' as const, ssh_host: '10.50.1.230',
    service: 'nginx.service', allowed_faults: ['cpu' as const, 'latency' as const] },
];

function mount() {
  vi.spyOn(api, 'getSettings').mockResolvedValue({ settings: { connect: { host_profiles: [
    { profile_id: 'p12', name: 'plan12', telemetry: { max_fault_seconds: 120, units } }] } } });
  render(<QueryClientProvider client={new QueryClient()}><HostScenarioBuilder profileId="p12" /></QueryClientProvider>);
}

it('lists every Bare Metal fault and says why a unit cannot run one', async () => {
  mount();
  const fault = await screen.findByLabelText('Stage 1 step 1 fault');
  const options = within(fault).getAllByRole('option') as HTMLOptionElement[];
  expect(options.map(o => o.textContent)).toEqual(expect.arrayContaining([
    'CPU stress', 'Process kill', 'Memory stress (not allowed on backend-jvm)', 'Network latency (not allowed on backend-jvm)',
    'Database clean stop (not allowed on backend-jvm)', 'Packet loss (not allowed on backend-jvm)']));
  expect(options.filter(o => !o.disabled).map(o => o.value)).toEqual(['cpu', 'kill']);
  expect(blockedReason(units[1], 'latency')).toBeNull();
  expect(blockedReason(units[1], 'kill')).toBe('not allowed on frontend-host');
});

it('checks a parallel and chained scenario on the server and queues exactly what passed', async () => {
  mount();
  const plan = (unit: string, fault: string, host: string) => ({ run_id: `${unit}${fault}`.padEnd(16, '0').slice(0, 16), unit, fault,
    dose: 10, seconds: 60, dose_unit: '% of one core', expiry: 'timer', ssh: { host, user: 'aio-chaos', port: 22, jump_hosts: [] },
    wrapper_argv: ['sudo', '-n', 'w', 'arm', fault, 'svc', '10', '60', 'id'], revert_argv: [], executes: false });
  const check = vi.spyOn(api, 'checkHostScenario').mockResolvedValue({ valid: true, estimated_seconds: 100, content_id: 'c'.repeat(64),
    checks: [{ where: 'scenario', check: 'name', status: 'pass', detail: 'ok' }],
    plan: { run_id: 'feedfeedfeedfeed', name: 'my-scenario', gap_seconds: 30, stages: [
      { steps: [plan('backend-jvm', 'cpu', '10.50.1.231') as never, plan('frontend-host', 'cpu', '10.50.1.230') as never] },
      { steps: [plan('backend-jvm', 'kill', '10.50.1.231') as never] }] } });
  const queue = vi.spyOn(api, 'queueHostScenario').mockResolvedValue({ plan: { name: 'my-scenario' } } as never);
  await screen.findByLabelText('Stage 1 step 1 unit');
  await userEvent.click(screen.getByRole('button', { name: /Add parallel fault/ }));
  await userEvent.selectOptions(screen.getByLabelText('Stage 1 step 2 unit'), 'frontend-host');
  await userEvent.click(screen.getByRole('button', { name: /Add chained fault/ }));
  await userEvent.selectOptions(screen.getByLabelText('Stage 2 step 1 fault'), 'kill');
  expect(screen.queryByLabelText('Stage 2 step 1 dose')).toBeNull();
  expect(screen.getByRole('button', { name: /Send to queue/ })).toBeDisabled();
  await userEvent.click(screen.getByRole('button', { name: /^Check$/ }));
  const sent = check.mock.calls[0][1];
  expect(sent.stages.map(stage => stage.steps.map(st => `${st.unit}:${st.fault}`))).toEqual(
    [['backend-jvm:cpu', 'frontend-host:cpu'], ['backend-jvm:kill']]);
  expect(await screen.findByRole('table', { name: 'Plan' })).toHaveTextContent('after stage 1 recovers, +30s');
  await userEvent.click(screen.getByRole('button', { name: /Send to queue/ }));
  await waitFor(() => expect(queue).toHaveBeenCalledWith('p12', sent, 'c'.repeat(64), undefined, undefined));
  expect(await screen.findByText(/Arm it from the Pending queue tab/)).toBeInTheDocument();
});

it('saves a checked batch with its description and filing, architecture from the profile by default', async () => {
  vi.spyOn(api, 'getSettings').mockResolvedValue({ settings: { connect: { host_profiles: [
    { profile_id: 'p12', name: 'plan12', architecture: 'client_server', telemetry: { max_fault_seconds: 120, units } }] } } });
  render(<QueryClientProvider client={new QueryClient()}><HostScenarioBuilder profileId="p12" /></QueryClientProvider>);
  vi.spyOn(api, 'checkHostScenario').mockResolvedValue({ valid: true, estimated_seconds: 60, content_id: 'd'.repeat(64),
    checks: [{ where: 'scenario', check: 'name', status: 'pass', detail: 'ok' }] } as never);
  const save = vi.spyOn(api, 'saveHostBatch').mockResolvedValue({ saved: true, name: 'my-scenario' });
  await userEvent.type(await screen.findByLabelText('Batch description'), 'kill under load');
  await userEvent.click(screen.getByRole('button', { name: /^Check$/ }));
  await userEvent.click(await screen.findByRole('button', { name: /Save to catalog/ }));
  expect(screen.getByLabelText('Template architecture')).toHaveValue('client_server');
  const tags = screen.getByLabelText('Template tags');
  await userEvent.type(tags, 'Kill, Load');
  tags.blur();
  await userEvent.type(screen.getByLabelText('Template hypothesis'), 'recovers within 60s');
  await userEvent.click(screen.getByRole('button', { name: 'Save batch' }));
  await waitFor(() => expect(save).toHaveBeenCalledWith('p12', expect.objectContaining({ name: 'my-scenario' }), 'd'.repeat(64),
    { description: 'kill under load', architecture: 'client_server', tags: ['kill', 'load'], hypothesis: 'recovers within 60s' }));
  expect(await screen.findByText(/as a batch, DESCRIBED until a run of it gives an answer. Nothing was queued/)).toBeInTheDocument();
  expect(screen.queryByTestId('catalog-filing')).not.toBeInTheDocument();
});

it('links the units of steps that share a template slot, and saves the checked scenario as a template without units', async () => {
  loadIntoBuilder('p12', { name: 'from-template', gap_seconds: 30, stages: [
    { steps: [{ unit: '', slot: 'A', fault: 'cpu', dose: 20, seconds: 60 }, { unit: '', slot: 'B', fault: 'cpu', dose: 20, seconds: 60 }] },
    { steps: [{ unit: '', slot: 'A', fault: 'kill', dose: 0, seconds: 30 }] }] } as never);
  mount();
  expect(screen.queryByTestId('fill-targets')).toBeNull();
  expect(await screen.findAllByTestId('linked-target')).toHaveLength(2);       // the two A steps, not B
  await userEvent.selectOptions(screen.getByLabelText('Stage 2 step 1 unit'), 'backend-jvm');
  await userEvent.selectOptions(screen.getByLabelText('Stage 1 step 2 unit'), 'frontend-host');
  expect(screen.getByLabelText('Stage 1 step 1 unit')).toHaveValue('backend-jvm');
  expect(screen.getByLabelText('Stage 2 step 1 unit')).toHaveValue('backend-jvm');
  expect(screen.getByLabelText('Stage 1 step 2 unit')).toHaveValue('frontend-host');
  vi.spyOn(api, 'checkHostScenario').mockResolvedValue({ valid: true, estimated_seconds: 60, content_id: 'e'.repeat(64),
    checks: [{ where: 'scenario', check: 'name', status: 'pass', detail: 'ok' }] } as never);
  const save = vi.spyOn(api, 'saveHostTemplate').mockResolvedValue({ saved: true, name: 'from-template' });
  await userEvent.click(screen.getByRole('button', { name: /^Check$/ }));
  await userEvent.click(await screen.findByRole('button', { name: /Save to catalog/ }));
  await userEvent.click(screen.getByRole('button', { name: 'Save as template' }));
  await waitFor(() => expect(save).toHaveBeenCalledWith('p12', expect.objectContaining({ name: 'from-template' }), 'e'.repeat(64),
    expect.objectContaining({ tags: [] })));
  expect(await screen.findByText(/as a template, without its units/)).toBeInTheDocument();
});

it('shows an empty unit as empty, never as the first unit', async () => {
  loadIntoBuilder('p12', { name: 'from-template', gap_seconds: 30, stages: [
    { steps: [{ unit: '', slot: 'A', fault: 'cpu', dose: 20, seconds: 60 }] }] } as never);
  mount();
  expect(await screen.findByLabelText('Stage 1 step 1 unit')).toHaveValue('');
  expect(screen.queryByTestId('linked-target')).toBeNull();
});

it('clears the draft after confirmation, so the next Catalog load starts it again', async () => {
  loadIntoBuilder('p12', { name: 'two-stages', gap_seconds: 45, stages: [
    { steps: [{ unit: 'backend-jvm', fault: 'cpu', dose: 20, seconds: 60 }] },
    { steps: [{ unit: 'backend-jvm', fault: 'kill', dose: 0, seconds: 30 }] }] });
  mount();
  expect(await screen.findByLabelText('Stage 2 step 1 unit')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: /Clear draft/ }));
  await userEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Clear' }));
  expect(screen.queryByLabelText('Stage 2 step 1 unit')).toBeNull();
  expect(screen.getByLabelText('Scenario name')).toHaveValue('my-scenario');
  await waitFor(() => expect(hostStageCount('p12')).toBe(0));                   // untouched again
});
