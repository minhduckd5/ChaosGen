import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { EvaluationPage } from './EvaluationPage';

vi.mock('../lib/api', () => ({ api: { getLastVerdict: vi.fn() } }));
import { api } from '../lib/api';

function renderPage(client = new QueryClient({ defaultOptions: { queries: { retry: false } } })) {
  return render(<QueryClientProvider client={client}><EvaluationPage /></QueryClientProvider>);
}

const failure = {
  verdict: 'fail',
  claim: 'Checkout recovers after latency',
  rationale: 'Required health check failed',
  experiment_name: 'checkout-latency',
  evaluated_at: '2026-09-24T01:00:00Z',
  checks: [{ id: 'http_health', check_type: 'http_health', passed: false, required: true, message: 'health endpoint failed' }],
  presentation: {
    status_label: 'FAILED — IMPROVE',
    headline: 'System did not meet the resilience claim',
    improvement_notes: ['Confirm the customer-facing endpoint stays available.'],
  },
};

describe('EvaluationPage operational verdict', () => {
  beforeEach(() => vi.resetAllMocks());

  it('shows claim, evidence, improvement and the failure tone without invented telemetry', async () => {
    vi.mocked(api.getLastVerdict).mockResolvedValue(failure);
    renderPage();
    const status = await screen.findByTestId('verdict-status');
    expect(status).toHaveTextContent('FAILED — IMPROVE');
    expect(status.className).toContain('text-rose-300');
    expect(screen.getByText('Checkout recovers after latency')).toBeInTheDocument();
    expect(screen.getByText('Required health check failed')).toBeInTheDocument();
    expect(screen.getByText('health endpoint failed')).toBeInTheDocument();
    expect(screen.getByText('Confirm the customer-facing endpoint stays available.')).toBeInTheDocument();
    expect(screen.getByText(/run_id: unavailable/)).toBeInTheDocument();
    expect(screen.queryByText(/P99 Latency/)).toBeNull();
  });

  it('shows an inconclusive run without claiming residual risk was accepted', async () => {
    vi.mocked(api.getLastVerdict).mockResolvedValue({
      ...failure,
      verdict: 'partial',
      metadata: { run_outcome: 'INCONCLUSIVE', cleanup_status: 'fail' },
      presentation: {
        status_label: 'INCONCLUSIVE',
        headline: 'Run outcome could not be verified',
        improvement_notes: ['Review cleanup and recovery evidence.'],
      },
    });
    renderPage();
    const status = await screen.findByTestId('verdict-status');
    expect(status).toHaveTextContent('INCONCLUSIVE');
    expect(status.className).toContain('text-amber-300');
    expect(screen.getByText('Cleanup: fail')).toBeInTheDocument();
  });

  it('does not treat a PASS record with zero checks as verified', async () => {
    vi.mocked(api.getLastVerdict).mockResolvedValue({ ...failure, verdict: 'pass', checks: [], presentation: undefined });
    renderPage();
    const status = await screen.findByTestId('verdict-status');
    expect(status).toHaveTextContent('UNVERIFIED');
    expect(status.className).toContain('text-amber-300');
    expect(screen.getAllByText(/No verification checks were recorded/).length).toBeGreaterThan(0);
  });

  it('distinguishes absent report from a load error and supports manual refresh', async () => {
    vi.mocked(api.getLastVerdict).mockRejectedValueOnce(Object.assign(new Error('absent'), { status: 404 }));
    vi.mocked(api.getLastVerdict).mockResolvedValueOnce(failure);
    renderPage();
    expect(await screen.findByText(/No chaos outcome yet/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Refresh outcome/i }));
    await waitFor(() => expect(screen.getByTestId('verdict-status')).toHaveTextContent('FAILED — IMPROVE'));
  });
});

it('retains the last verdict under an explicit stale banner after refresh failure', async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client.setQueryData(['last-verdict'], failure, { updatedAt: Date.now() - 60000 });
  vi.mocked(api.getLastVerdict).mockRejectedValue(new Error('Synthetic verdict unavailable'));
  renderPage(client);
  expect(await screen.findByText(/Operational verdict: Showing stale data/)).toBeInTheDocument();
  expect(screen.getByText('Checkout recovers after latency')).toBeInTheDocument();
  expect(document.querySelector('time[datetime]')).toBeTruthy();
});
