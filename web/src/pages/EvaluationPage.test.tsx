import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { EvaluationPage } from './EvaluationPage';

vi.mock('../lib/api', () => ({ api: { getLastVerdict: vi.fn(), getRunVerdict: vi.fn(), getHistory: vi.fn() } }));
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
    expect(status).toHaveAttribute('data-role', 'collapsed');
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
    expect(status).toHaveAttribute('data-role', 'neutral'); // no answer, not a caution
    expect(screen.getByText('Cleanup: fail')).toBeInTheDocument();
  });

  it('does not treat a PASS record with zero checks as verified', async () => {
    vi.mocked(api.getLastVerdict).mockResolvedValue({ ...failure, verdict: 'pass', checks: [], presentation: undefined });
    renderPage();
    const status = await screen.findByTestId('verdict-status');
    expect(status).toHaveTextContent('UNVERIFIED');
    expect(status).toHaveAttribute('data-role', 'neutral');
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
  beforeEach(() => { vi.resetAllMocks(); window.history.replaceState(null, '', '/evaluation'); });

  it('opens a run from ?run= and shows its resilience class', async () => {
    window.history.replaceState(null, '', '/evaluation?run=fb4756e57e6b4f44');
    vi.mocked(api.getRunVerdict).mockResolvedValue(hostVerdict);
    renderPage();
    expect(await screen.findByTestId('verdict-resilience')).toHaveTextContent('RECOVERED');
    expect(api.getRunVerdict).toHaveBeenCalledWith('fb4756e57e6b4f44');
    expect(api.getLastVerdict).not.toHaveBeenCalled();
  });

  it('shows what Analyze saw over the run window', async () => {
    window.history.replaceState(null, '', '/evaluation?run=fb4756e57e6b4f44');
    vi.mocked(api.getRunVerdict).mockResolvedValue({ ...hostVerdict, metadata: { ...hostVerdict.metadata, effect: {
      status: 'observed', detail: '1 user-impact window(s)', window: { observation_start: 1796054700, observation_minutes: 5, baseline_end: 1796054700 },
      impact_windows: [{ service: 'frontend-nginx', signal: 'latency_p95', first_minute_end: 1796055000, last_minute_end: 1796055180, peak: 0.098,
        baseline_p95: 0.02, material_limit: 0.04 }],
      eligible: [{ unit: 'backend-jvm', rank: 1, signals: ['restarts'] }],
      network_paths: [{ caller: 'frontend-nginx', callee: 'backend-api', status: 'callee_unknown' }] } } });
    renderPage();
    const block = await screen.findByTestId('verdict-run-window');
    expect(block).toHaveTextContent('16:05 UTC for 5 min');
    expect(block).toHaveTextContent('User impact: frontend-nginx latency p95 16:09 UTC–16:13 UTC, peak 98 ms (normal 20 ms, counted as impact above 40 ms)');  // from the start of the first minute, like the timeline
    expect(screen.getByTestId('run-timeline')).toHaveAccessibleName(/16:05–16:10 UTC: 0 fault\(s\), 1 user-impact window/);
    expect(block).toHaveTextContent('Flagged #1: backend-jvm (restarts)');
    expect(block).toHaveTextContent('Path frontend-nginx → backend-api: callee unknown');
    expect(screen.getByTestId('verdict-effect')).toHaveTextContent('Observed fault effect: observed. 1 user-impact window(s)');
  });

  const runs = [
    { run_id: 'fb4756e57e6b4f44', name: 'stop backend-jvm', infra_id: 'connect-host:p12', status: 'COMPLETED', outcome: 'pass', started_at: '2026-11-30T05:00:00Z' },
    { run_id: 'live-run', name: 'still going', infra_id: 'connect-host:p12', status: 'RUNNING', started_at: '2026-11-30T06:00:00Z' },
    { run_id: 'k8s-run-1', name: 'checkout-latency', infra_id: 'connect-kubernetes:boutique', status: 'COMPLETED', outcome: 'fail', started_at: '2026-11-29T05:00:00Z' },
  ];

  it('lists finished runs of every environment in one source list and switches to one', async () => {
    vi.mocked(api.getLastVerdict).mockResolvedValue(failure);
    vi.mocked(api.getRunVerdict).mockResolvedValue(hostVerdict);
    vi.mocked(api.getHistory).mockResolvedValue({ runs } as never);
    renderPage();
    const source = await screen.findByLabelText('Verdict source');
    await waitFor(() => expect(source.querySelectorAll('option')).toHaveLength(3)); // latest saved + 2 finished runs
    expect(source).toHaveTextContent('stop backend-jvm · Bare Metal');
    expect(source).toHaveTextContent('checkout-latency · Kubernetes');
    fireEvent.change(source, { target: { value: 'fb4756e57e6b4f44' } });
    expect(await screen.findByTestId('verdict-resilience')).toHaveTextContent('RECOVERED');
    expect(window.location.search).toBe('?run=fb4756e57e6b4f44');
  });

  it('keeps the resilience and run-window slots on a run that cannot fill them, with the reason', async () => {
    window.history.replaceState(null, '', '/evaluation?run=k8s-run-1');
    vi.mocked(api.getRunVerdict).mockResolvedValue({ ...failure, metadata: { run_id: 'k8s-run-1' } });
    vi.mocked(api.getHistory).mockResolvedValue({ runs } as never);
    renderPage();
    const badge = await screen.findByTestId('verdict-resilience');
    expect(badge).toHaveTextContent('RESILIENCE NOT RATED');
    await waitFor(() => expect(badge.getAttribute('title')).toMatch(/Not available for Kubernetes runs yet/));
    expect(screen.getByTestId('verdict-run-window-unavailable')).toHaveTextContent('not available for Kubernetes runs yet');
  });

  it('rates a Chaos Mesh run from run_window and keeps its injection effect apart', async () => {
    window.history.replaceState(null, '', '/evaluation?run=k8s-run-1');
    vi.mocked(api.getRunVerdict).mockResolvedValue({ ...failure, verdict: 'pass',
      presentation: { status_label: 'PASSED', headline: 'Every check passed, but users were affected: the system recovered, it did not survive', improvement_notes: [] }, metadata: {
      run_id: 'k8s-run-1', resilience: 'recovered',
      resilience_reason: 'Users were affected (frontend error_rate; 2 impact minute(s)) and it ended before the run window closed.',
      effect: { status: 'observed', detail: 'Chaos Mesh killed default/productcatalogservice-x' },
      run_window: { status: 'observed', window: { observation_start: 1796396100, observation_minutes: 8, baseline_end: 1796388900 },
        baseline: { status: 'moved', detail: 'Baseline moved back to the 2 h before 12:55 UTC: the 2 h before 14:55 UTC had user impact (frontend latency p95).' },
        impact_windows: [{ service: 'frontend', signal: 'error_rate', first_minute_end: 1796396220, last_minute_end: 1796396280, peak: 0.667 }] } } });
    vi.mocked(api.getHistory).mockResolvedValue({ runs } as never);
    renderPage();
    expect(await screen.findByTestId('verdict-resilience')).toHaveTextContent('RECOVERED');
    expect(screen.getByTestId('verdict-resilience-reason')).toHaveTextContent('frontend error_rate; 2 impact minute(s)');
    expect(screen.getByTestId('verdict-run-window')).toHaveTextContent('14:55 UTC for 8 min, baseline the 2 h before 12:55 UTC');
    expect(screen.getByTestId('verdict-run-window-baseline')).toHaveTextContent('had user impact (frontend latency p95)');
    expect(screen.getByTestId('verdict-effect')).toHaveTextContent('Chaos Mesh killed default/productcatalogservice-x');
    expect(screen.getByRole('heading', { name: /Every check passed, but users were affected/ })).toBeInTheDocument();
    expect(screen.queryByText('System met the resilience claim')).not.toBeInTheDocument();
  });

  it('says a Chaos Mesh run is pending until its window settles', async () => {
    window.history.replaceState(null, '', '/evaluation?run=k8s-run-1');
    vi.mocked(api.getRunVerdict).mockResolvedValue({ ...failure, metadata: { run_id: 'k8s-run-1',
      resilience_pending: 'The run-window evidence is not available yet, so resilience is not judged. Analyze runs from 15:07 UTC.' } });
    vi.mocked(api.getHistory).mockResolvedValue({ runs } as never);
    renderPage();
    expect(await screen.findByTestId('verdict-resilience')).toHaveTextContent('RESILIENCE PENDING');
    expect(screen.getByTestId('verdict-run-window-unavailable')).toHaveTextContent('Analyze runs from 15:07 UTC');
  });
});
