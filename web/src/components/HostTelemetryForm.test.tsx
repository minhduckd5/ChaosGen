import { expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { HostTelemetryForm, type HostTelemetryUnit } from './HostTelemetryForm';

vi.mock('../lib/api', () => ({ api: { testSystemProfile: vi.fn() } }));

const unit: HostTelemetryUnit = { name: 'backend-jvm', resources: 'jvm_actuator', job: 'app', instance: '10.50.1.231:9966' };
const view = (driver: 'host' | 'kubernetes', u: HostTelemetryUnit, onChange = vi.fn()) => {
  render(<QueryClientProvider client={new QueryClient()}>
    <HostTelemetryForm profileId="p1" driver={driver} onChange={onChange} value={{ enabled: true, units: [u] }} />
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
