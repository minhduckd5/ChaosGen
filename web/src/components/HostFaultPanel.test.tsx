import { afterEach, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { api } from '../lib/api';
import { HostFaultPanel } from './HostFaultPanel';
import type { HostFaultPlan, HostFaultRow } from '../lib/hostFaults';

afterEach(() => { vi.restoreAllMocks(); sessionStorage.clear(); });

const profile = { profile_id: 'p12', name: 'plan12', telemetry: { max_fault_seconds: 120, units: [
  { name: 'backend-jvm', resources: 'jvm_actuator', job: 'app', instance: '', ssh_host: '10.50.1.231',
    service: 'petclinic.service', role: 'target', allowed_faults: ['cpu', 'kill'] },
  { name: 'observer', resources: 'node_exporter', job: 'nodes', instance: '', role: 'protected', allowed_faults: [] },
] } };
const plan: HostFaultPlan = { run_id: '0123456789abcdef', unit: 'backend-jvm', fault: 'cpu', dose: 10, seconds: 60,
  dose_unit: '% of one core', expiry: 'RuntimeMaxSec on the stress unit',
  ssh: { host: '10.50.1.231', user: 'aio-chaos', port: 22, jump_hosts: [] },
  wrapper_argv: ['sudo', '-n', '/usr/local/sbin/aio-fault', 'arm', 'cpu', 'petclinic.service', '10', '60', '0123456789abcdef'],
  revert_argv: [], executes: false };
const row = (state: HostFaultRow['state']): HostFaultRow => ({ plan, profile_id: 'p12', request: { unit: 'backend-jvm',
  fault: 'cpu', dose: 10, seconds: 60 }, approved_hash: 'h', queued_by: 'owner', queued_at: 1795900000, state, trusted: true });

function mount(items: HostFaultRow[] = []) {
  vi.spyOn(api, 'getSettings').mockResolvedValue({ settings: { connect: { host_profiles: [profile] } } });
  vi.spyOn(api, 'listHostFaults').mockResolvedValue({ items, running: items.filter(r => r.state === 'running').map(r => r.plan.run_id) });
  render(<QueryClientProvider client={new QueryClient()}><HostFaultPanel /></QueryClientProvider>);
}

it('checks a plan before it can be queued, and offers only target units and their allowed faults', async () => {
  mount();
  const plans = vi.spyOn(api, 'planHostFault').mockResolvedValue({ valid: true, checks: [{ check: 'role', status: 'pass', detail: 'target' }], plan });
  const queue = vi.spyOn(api, 'queueHostFault').mockResolvedValue(row('queued'));
  await screen.findByTestId('host-fault-panel');
  expect(screen.getByLabelText('Fault unit').querySelectorAll('option')).toHaveLength(1);
  expect([...screen.getByLabelText('Fault type').querySelectorAll('option')].map(o => o.textContent)).toEqual(['cpu', 'kill']);
  expect(screen.getByRole('button', { name: 'Send to queue' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'Check plan' }));
  await screen.findByText(/Runs/);
  expect(plans).toHaveBeenCalledWith('p12', { unit: 'backend-jvm', fault: 'cpu', dose: 10, seconds: 60 });
  expect(screen.getByTestId('host-fault-check')).toHaveTextContent('arm cpu petclinic.service 10 60 as aio-chaos@10.50.1.231');
  fireEvent.change(screen.getByLabelText('Fault dose'), { target: { value: '20' } });
  expect(screen.getByRole('button', { name: 'Send to queue' })).toBeDisabled(); // inputs changed after the check
  fireEvent.change(screen.getByLabelText('Fault dose'), { target: { value: '10' } });
  fireEvent.click(screen.getByRole('button', { name: 'Send to queue' }));
  await waitFor(() => expect(queue).toHaveBeenCalledOnce());
});

it('arms only after an in-page confirm and halts a running fault', async () => {
  mount([row('queued')]);
  const arm = vi.spyOn(api, 'armHostFault').mockResolvedValue({ run_id: plan.run_id, state: 'running' });
  fireEvent.click(await screen.findByRole('button', { name: 'Arm' }));
  expect(arm).not.toHaveBeenCalled();
  expect(screen.getByText('Run cpu on 10.50.1.231 now?')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Confirm arm' }));
  await waitFor(() => expect(arm).toHaveBeenCalledWith(plan.run_id, expect.anything()));
});

it('shows Halt on a running fault', async () => {
  mount([row('running')]);
  const halt = vi.spyOn(api, 'haltHostFault').mockResolvedValue({ run_id: plan.run_id, halt: 'requested' });
  fireEvent.click(await screen.findByRole('button', { name: 'Halt' }));
  await waitFor(() => expect(halt).toHaveBeenCalled());
});

it('renders nothing when no Bare Metal unit is a fault target', async () => {
  vi.spyOn(api, 'getSettings').mockResolvedValue({ settings: { connect: { host_profiles: [] } } });
  const { container } = render(<QueryClientProvider client={new QueryClient()}><HostFaultPanel /></QueryClientProvider>);
  await waitFor(() => expect(api.getSettings).toHaveBeenCalled());
  expect(container).toBeEmptyDOMElement();
});

it('prefills a fault drafted on the Analyze page once, and still requires Check plan', async () => {
  sessionStorage.setItem('chaosgen.host-fault-draft', JSON.stringify(
    { profile_id: 'p12', request: { unit: 'backend-jvm', fault: 'kill', dose: 0, seconds: 30 }, reason: 'restarts' }));
  mount();
  await screen.findByTestId('host-fault-drafted');
  expect(screen.getByLabelText('Fault type')).toHaveValue('kill');
  expect(screen.getByLabelText('Fault seconds')).toHaveValue(30);
  expect(screen.getByRole('button', { name: 'Send to queue' })).toBeDisabled();
  expect(sessionStorage.getItem('chaosgen.host-fault-draft')).toBeNull();
});
