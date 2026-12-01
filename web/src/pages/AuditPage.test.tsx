import { act, render, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { expect, it, vi } from 'vitest';
import { AuditPage, infraHint } from './AuditPage';
import { InfraProvider } from '../context/InfraContext';
import { api } from '../lib/api';

vi.mock('../lib/api', () => ({ api: {
  getSettings: vi.fn(async () => ({ settings: {} })),
  getAuditSummary: vi.fn(async () => ({ all: 0, total: 0, pass: 0, fail: 0, partial: 0, no_target: 0, inconclusive: 0, success: 0, failure: 0, aborted: 0, blocked: 0 })),
  getAuditRecent: vi.fn(async () => ({ count: 0, events: [] })),
  getHistory: vi.fn(async () => ({ count: 0, runs: [] })),
  getLastVerdict: vi.fn(async () => ({})),
} }));

it('refreshes both Audit queries when existing mutations invalidate the audit prefix', async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><InfraProvider><AuditPage /></InfraProvider></QueryClientProvider>);
  await waitFor(() => expect(api.getAuditRecent).toHaveBeenCalledTimes(1));
  await waitFor(() => expect(api.getAuditSummary).toHaveBeenCalledTimes(1));
  await act(() => client.invalidateQueries({ queryKey: ['audit'] }));
  expect(api.getAuditRecent).toHaveBeenCalledTimes(2);
  expect(api.getAuditSummary).toHaveBeenCalledTimes(2);
  expect(api.getHistory).toHaveBeenCalledTimes(1);
});

it('files host fault events under the host type the Infra filter offers', () => {
  const event = (ctx: Record<string, unknown>) => ({ target_cluster_context: ctx }) as never;
  expect(infraHint(event({ infra_id: 'connect-host:p12', environment_hint: 'bare_metal' }))).toBe('host');
  expect(infraHint(event({ infra_id: 'connect-kubernetes:b', environment_hint: 'kubernetes' }))).toBe('kubernetes');
  expect(infraHint(event({}))).toBe('unknown');
});
