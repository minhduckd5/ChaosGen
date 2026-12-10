import { expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ProfileTelemetryForm, type HostTelemetryUnit } from './ProfileTelemetryForm';

vi.mock('../lib/api', () => ({ api: { testSystemProfile: vi.fn() } }));

const unit: HostTelemetryUnit = { name: 'backend-jvm', resources: 'jvm_actuator', job: 'app', instance: '10.50.1.231:9966' };
const view = (driver: 'host' | 'kubernetes', u: HostTelemetryUnit, onChange = vi.fn()) => {
  render(<QueryClientProvider client={new QueryClient()}>
    <ProfileTelemetryForm profileId="p1" driver={driver} onChange={onChange} value={{ enabled: true, units: [u] }} />
  </QueryClientProvider>);
  return onChange;
};

it('keeps a unit protected with its faults locked until it is made a target', () => {
  const onChange = view('host', unit);
  const kill = screen.getByRole('group', { name: 'Unit allowed faults 0' }).querySelectorAll('input')[2];
  expect(kill).toBeDisabled();
  fireEvent.change(screen.getByLabelText('Unit role 0'), { target: { value: 'target' } });
  expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ units: [expect.objectContaining({ role: 'target' })] }));
});

it('adds an allowed fault on a target and drops all faults when it becomes protected again', () => {
  const onChange = view('host', { ...unit, role: 'target', allowed_faults: ['cpu'] });
  fireEvent.click(screen.getByRole('group', { name: 'Unit allowed faults 0' }).querySelectorAll('input')[2]);
  expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({
    units: [expect.objectContaining({ allowed_faults: ['cpu', 'kill'] })] }));
  fireEvent.change(screen.getByLabelText('Unit role 0'), { target: { value: 'protected' } });
  expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({
    units: [expect.objectContaining({ role: 'protected', allowed_faults: [] })] }));
});

it('shows no fault fields on Kubernetes profiles', () => {
  view('kubernetes', { ...unit, namespace: 'lab-monolith' });
  expect(screen.queryByTestId('host-unit-faults-p1-0')).toBeNull();
  expect(screen.queryByText(/Longest fault/)).toBeNull();
});

it('switches a Bare Metal entry point to nginx log metrics and hides the URI filter', () => {
  const onChange = vi.fn();
  const entry = { name: 'frontend-nginx', job: 'alloy', instance: '10.50.1.230:12345', exclude_uri: '/actuator.*' };
  const { rerender } = render(<QueryClientProvider client={new QueryClient()}>
    <ProfileTelemetryForm profileId="p1" driver="host" onChange={onChange} value={{ enabled: true, units: [unit], entry_points: [entry] }} />
  </QueryClientProvider>);
  expect(screen.getByLabelText('Entry exclude 0')).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Entry kind 0'), { target: { value: 'nginx_alloy' } });
  expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({
    entry_points: [expect.objectContaining({ kind: 'nginx_alloy' })] }));
  rerender(<QueryClientProvider client={new QueryClient()}>
    <ProfileTelemetryForm profileId="p1" driver="host" onChange={onChange} value={{ enabled: true, units: [unit], entry_points: [{ ...entry, kind: 'nginx_alloy' }] }} />
  </QueryClientProvider>);
  expect(screen.queryByLabelText('Entry exclude 0')).toBeNull();
});

it('offers no entry-point kind on Kubernetes profiles', () => {
  render(<QueryClientProvider client={new QueryClient()}>
    <ProfileTelemetryForm profileId="p1" driver="kubernetes" onChange={vi.fn()}
      value={{ enabled: true, units: [{ ...unit, namespace: 'lab-monolith' }], entry_points: [{ name: 'web', job: 'app', instance: '', exclude_uri: '' }] }} />
  </QueryClientProvider>);
  expect(screen.queryByLabelText('Entry kind 0')).toBeNull();
});

it('lets an entry point name the other entry point it forwards to, never itself', () => {
  const onChange = vi.fn();
  const entries = [{ name: 'frontend-nginx', kind: 'nginx_alloy' as const, job: 'alloy', instance: '', exclude_uri: '' },
    { name: 'backend-api', job: 'petclinic', instance: '', exclude_uri: '/actuator.*' }];
  render(<QueryClientProvider client={new QueryClient()}>
    <ProfileTelemetryForm profileId="p1" driver="host" onChange={onChange} value={{ enabled: true, units: [unit], entry_points: entries }} />
  </QueryClientProvider>);
  const options = [...screen.getByLabelText('Entry upstream 0').querySelectorAll('option')].map(o => o.value);
  expect(options).toEqual(['', 'backend-api']);
  fireEvent.change(screen.getByLabelText('Entry upstream 0'), { target: { value: 'backend-api' } });
  expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({
    entry_points: [expect.objectContaining({ upstream: 'backend-api' }), expect.objectContaining({ name: 'backend-api' })] }));
});

it('reads a Kubernetes unit by its containers and workload name, whatever runtime it uses', () => {
  const onChange = view('kubernetes', { ...unit, namespace: 'default' });
  expect(screen.getByLabelText('Unit job 0')).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Unit metrics 0'), { target: { value: 'container' } });
  expect(onChange.mock.lastCall![0].units[0]).toMatchObject({ resources: 'container', namespace: 'default' });
});

it('shows the workload field, not job and instance, for a container unit', () => {
  const onChange = view('kubernetes', { name: 'cartservice', resources: 'container', job: '', instance: '', namespace: 'default' });
  expect(screen.queryByLabelText('Unit job 0')).toBeNull();
  fireEvent.change(screen.getByLabelText('Unit workload 0'), { target: { value: 'cartservice' } });
  expect(onChange.mock.lastCall![0].units[0]).toMatchObject({ resources: 'container', workload: 'cartservice' });
  expect(screen.queryByRole('option', { name: /node_exporter/ })).toBeNull();   // host metrics are not offered in a cluster
});

it('says a Kubernetes profile on the pinned Boutique source needs no setup, and says nothing for other profiles', () => {
  const client = new QueryClient();
  const { rerender } = render(<QueryClientProvider client={client}><ProfileTelemetryForm profileId="boutiq01aaaa" driver="kubernetes"
    value={{ enabled: true }} status={{ id: 'boutiq01aaaa', status: 'ready', collector: 'builtin_boutique' }} onChange={() => {}} /></QueryClientProvider>);
  expect(screen.getByTestId('host-telemetry-linked-boutiq01aaaa')).toHaveTextContent('built-in Boutique collector');
  expect(screen.queryByTestId('host-telemetry-test-boutiq01aaaa')).toBeNull();        // its Test route needs units it does not use
  expect(screen.queryByTestId('host-telemetry-status-boutiq01aaaa')).toBeNull();
  rerender(<QueryClientProvider client={client}><ProfileTelemetryForm profileId="2efacf687ddc" driver="kubernetes"
    status={{ id: '2efacf687ddc', status: 'ready' }} onChange={() => {}} /></QueryClientProvider>);
  expect(screen.queryByTestId('host-telemetry-linked-2efacf687ddc')).toBeNull();
});

it('takes optional SLO limits, and an emptied field turns the limit off', () => {
  const onChange = view('host', unit);
  fireEvent.change(screen.getByLabelText('SLO latency p95 (ms)'), { target: { value: '500' } });
  expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ slo_latency_p95_ms: 500 }));
  cleanup();
  const later = vi.fn();
  render(<QueryClientProvider client={new QueryClient()}>
    <ProfileTelemetryForm profileId="p1" driver="host" onChange={later} value={{ enabled: true, units: [unit], slo_errors_per_minute: 3 }} />
  </QueryClientProvider>);
  fireEvent.change(screen.getByLabelText('SLO errors (per min)'), { target: { value: '' } });
  expect(later).toHaveBeenLastCalledWith(expect.objectContaining({ slo_errors_per_minute: null }));
});
