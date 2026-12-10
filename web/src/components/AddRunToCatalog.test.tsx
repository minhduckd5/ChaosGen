import { beforeEach, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { AddRunToCatalog } from './AddRunToCatalog';
import { api } from '../lib/api';

vi.mock('../lib/api', () => ({ api: { addRunToCatalog: vi.fn(), markRunKnown: vi.fn(), catalogTwins: vi.fn() } }));

const renderIt = (outcome: string) => render(<QueryClientProvider client={new QueryClient()}>
  <AddRunToCatalog environment="kubernetes" runId="0123456789ab" outcome={outcome} defaultName="cart-latency" /></QueryClientProvider>);

beforeEach(() => {
  vi.mocked(api.addRunToCatalog).mockReset();
  vi.mocked(api.markRunKnown).mockReset();
  vi.mocked(api.catalogTwins).mockResolvedValue({ run_id: 'x', source: null, twins: [] });
});

it.each(['INCONCLUSIVE', 'ABORTED', 'ERROR', 'HALTED'])('a run that ended %s gets the reason, never the button', outcome => {
  renderIt(outcome);
  expect(screen.queryByRole('button', { name: /Add to Catalog/ })).toBeNull();
  expect(screen.getByTestId('add-run-to-catalog-refused').textContent).toContain('gave no answer');
});

it.each(['PASS', 'FAIL', 'PARTIAL'])('a run that ended %s can be added with a name and residual risk', async outcome => {
  vi.mocked(api.addRunToCatalog).mockResolvedValue({ saved: true, name: 'cart-known', knowledge: {} as never });
  renderIt(outcome);
  await userEvent.click(screen.getByRole('button', { name: /Add to Catalog/ }));
  await userEvent.clear(screen.getByLabelText('Catalog name'));
  await userEvent.type(screen.getByLabelText('Catalog name'), 'cart-known');
  await userEvent.type(screen.getByLabelText('Residual risk'), 'checkout retries hide the latency');
  await userEvent.click(screen.getByRole('button', { name: 'Add' }));
  expect(await screen.findByTestId('add-run-to-catalog-done')).toBeTruthy();
  expect(api.addRunToCatalog).toHaveBeenCalledWith({ environment: 'kubernetes', run_id: '0123456789ab', name: 'cart-known',
    residual_risk: 'checkout retries hide the latency' });
});

it('marks the entry an answered run was filled from KNOWN, or adds it as a new entry instead', async () => {
  vi.mocked(api.markRunKnown).mockResolvedValue({ marked: ['cart-batch', 'cart-template'], knowledge: {} as never });
  render(<QueryClientProvider client={new QueryClient()}>
    <AddRunToCatalog environment="host" runId="0123456789abcdef" outcome="FAIL" defaultName="cart" sourceEntry="cart-batch" />
  </QueryClientProvider>);
  expect(screen.getByRole('button', { name: /Add to Catalog/ })).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: /Mark cart-batch KNOWN/ }));
  await userEvent.type(screen.getByLabelText('Residual risk'), 'petclinic is not restarted');
  await userEvent.click(screen.getByRole('button', { name: 'Mark KNOWN' }));
  expect((await screen.findByTestId('mark-known-done')).textContent).toContain('cart-batch and cart-template are KNOWN now');
  expect(api.markRunKnown).toHaveBeenCalledWith({ environment: 'host', run_id: '0123456789abcdef',
    residual_risk: 'petclinic is not restarted' });
  expect(api.addRunToCatalog).not.toHaveBeenCalled();
});

it('offers no Mark KNOWN for a run not filled from a Catalog entry', () => {
  renderIt('PASS');
  expect(screen.queryByRole('button', { name: /KNOWN/ })).toBeNull();
});

it.each([['PARTIAL', 'resilient', 'some checks failed'], ['PASS', 'recovered', 'users were affected (recovered)'],
  ['PASS', 'collapsed', 'users were affected (collapsed)']])('a %s run with users %s needs a written residual risk', async (outcome, resilience, why) => {
  vi.mocked(api.addRunToCatalog).mockResolvedValue({ saved: true, name: 'cart-known', knowledge: {} as never });
  render(<QueryClientProvider client={new QueryClient()}>
    <AddRunToCatalog environment="kubernetes" runId="0123456789ab" outcome={outcome} resilience={resilience} defaultName="cart-latency" />
  </QueryClientProvider>);
  await userEvent.click(screen.getByRole('button', { name: /Add to Catalog/ }));
  expect(screen.getByText(/Residual risk \(required/).textContent).toContain(why);
  expect(screen.getByLabelText('Residual risk')).toHaveAttribute('aria-required', 'true');
  expect(screen.getByRole('button', { name: 'Add' })).toBeDisabled();
  await userEvent.type(screen.getByLabelText('Residual risk'), '   ');
  expect(screen.getByRole('button', { name: 'Add' })).toBeDisabled();
  await userEvent.type(screen.getByLabelText('Residual risk'), 'accepted: it recovered by itself');
  expect(screen.getByRole('button', { name: 'Add' })).toBeEnabled();
});

it.each([['PASS', 'resilient'], ['FAIL', 'collapsed']])('a %s run with users %s may leave the residual risk empty', async (outcome, resilience) => {
  render(<QueryClientProvider client={new QueryClient()}>
    <AddRunToCatalog environment="kubernetes" runId="0123456789ab" outcome={outcome} resilience={resilience} defaultName="cart-latency" />
  </QueryClientProvider>);
  await userEvent.click(screen.getByRole('button', { name: /Add to Catalog/ }));
  expect(screen.getByText(/Residual risk \(optional\)/)).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Add' })).toBeEnabled();
});

it('a run whose experiment the Catalog already holds offers to mark that entry, and a duplicate needs a tick', async () => {
  vi.mocked(api.catalogTwins).mockResolvedValue({ run_id: '0123456789ab', source: null,
    twins: [{ name: 'cart-twin', kind: 'template', state: 'DESCRIBED' }] });
  vi.mocked(api.markRunKnown).mockResolvedValue({ marked: ['cart-twin'], knowledge: {} as never });
  vi.mocked(api.addRunToCatalog).mockResolvedValue({ saved: true, name: 'cart-latency', knowledge: {} as never });
  renderIt('PASS');
  expect((await screen.findByTestId('catalog-twins')).textContent).toContain('already holds this experiment as cart-twin (DESCRIBED)');

  await userEvent.click(screen.getByRole('button', { name: /Add to Catalog/ }));
  expect(screen.getByRole('button', { name: 'Add' })).toBeDisabled();
  await userEvent.click(screen.getByLabelText(/Save it as a separate entry anyway/));
  expect(screen.getByRole('button', { name: 'Add' })).toBeEnabled();
  await userEvent.click(screen.getByRole('button', { name: 'Cancel' }));

  await userEvent.click(screen.getByRole('button', { name: /Mark cart-twin KNOWN/ }));
  expect(screen.getByText(/holds the same experiment as/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Mark KNOWN' }));
  expect(await screen.findByTestId('mark-known-done')).toBeTruthy();
  expect(api.markRunKnown).toHaveBeenCalledWith({ environment: 'kubernetes', run_id: '0123456789ab', name: 'cart-twin' });
  expect(api.addRunToCatalog).not.toHaveBeenCalled();
});
