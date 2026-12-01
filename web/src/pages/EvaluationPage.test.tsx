import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { EvaluationPage } from './EvaluationPage';

vi.mock('../lib/api', () => ({ api: { getLastVerdict: vi.fn(), getRunVerdict: vi.fn(), listHostFaults: vi.fn() } }));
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

describe('EvaluationPage Bare Metal verdicts', () => {
  const hostVerdict = { ...failure, verdict: 'fail', experiment_name: 'Bare Metal stop on backend-jvm for 10s',
    presentation: { ...failure.presentation, status_label: 'FAILED — IMPROVE' },
    metadata: { run_id: 'fb4756e57e6b4f44', resilience: 'recovered', run_outcome: 'FAIL' } };
  const row = { plan: { run_id: 'fb4756e57e6b4f44', fault: 'stop', unit: 'backend-jvm' }, state: 'done', outcome: 'success',
    finished_at: 1796017517 };
  beforeEach(() => { vi.resetAllMocks(); window.history.replaceState(null, '', '/evaluation'); });

  it('opens a run from ?run= and shows its resilience class', async () => {
    window.history.replaceState(null, '', '/evaluation?run=fb4756e57e6b4f44');
    vi.mocked(api.getRunVerdict).mockResolvedValue(hostVerdict);
    vi.mocked(api.listHostFaults).mockResolvedValue({ items: [row], running: [] } as never);
    renderPage();
    expect(await screen.findByTestId('verdict-resilience')).toHaveTextContent('RECOVERED');
    expect(api.getRunVerdict).toHaveBeenCalledWith('fb4756e57e6b4f44');
    expect(api.getLastVerdict).not.toHaveBeenCalled();
  });

  it('shows what Analyze saw over the run window', async () => {
    window.history.replaceState(null, '', '/evaluation?run=fb4756e57e6b4f44');
    vi.mocked(api.getRunVerdict).mockResolvedValue({ ...hostVerdict, metadata: { ...hostVerdict.metadata, effect: {
      status: 'observed', detail: '1 user-impact window(s)', window: { observation_start: 1796054700, observation_minutes: 5, baseline_end: 1796054700 },
      impact_windows: [{ service: 'frontend-nginx', signal: 'latency_p95', first_minute_end: 1796055000, last_minute_end: 1796055180, peak: 0.098 }],
      eligible: [{ unit: 'backend-jvm', rank: 1, signals: ['restarts'] }],
      network_paths: [{ caller: 'frontend-nginx', callee: 'backend-api', status: 'callee_unknown' }] } } });
    vi.mocked(api.listHostFaults).mockResolvedValue({ items: [row], running: [] } as never);
    renderPage();
    const block = await screen.findByTestId('verdict-run-window');
    expect(block).toHaveTextContent('16:05 UTC for 5 min');
    expect(block).toHaveTextContent('User impact: frontend-nginx latency p95 16:10 UTC–16:13 UTC, peak 98 ms');
    expect(block).toHaveTextContent('Flagged #1: backend-jvm (restarts)');
    expect(block).toHaveTextContent('Path frontend-nginx → backend-api: callee unknown');
    expect(screen.getByTestId('verdict-effect')).toHaveTextContent('Observed fault effect: observed. 1 user-impact window(s)');
  });

  it('switches from the last experiment to a finished Bare Metal run', async () => {
    vi.mocked(api.getLastVerdict).mockResolvedValue(failure);
    vi.mocked(api.getRunVerdict).mockResolvedValue(hostVerdict);
    vi.mocked(api.listHostFaults).mockResolvedValue({ items: [row, { ...row, plan: { ...row.plan, run_id: 'aaaaaaaaaaaaaaaa' },
      state: 'queued' }], running: [] } as never);
    renderPage();
    const source = await screen.findByLabelText('Verdict source');
    expect(source.querySelectorAll('option')).toHaveLength(2); // the latest run + the one finished Bare Metal run
    fireEvent.change(source, { target: { value: 'fb4756e57e6b4f44' } });
    expect(await screen.findByTestId('verdict-resilience')).toHaveTextContent('RECOVERED');
    expect(window.location.search).toBe('?run=fb4756e57e6b4f44');
  });
});
