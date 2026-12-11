import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { DashboardPage } from './DashboardPage';
import { InfraProvider } from '../context/InfraContext';

vi.mock('../lib/api', () => ({
  api: {
    getSettings: vi.fn(),
    getStatus: vi.fn(),
    getHealth: vi.fn(),
    getTelemetryReady: vi.fn(),
    getPending: vi.fn(),
    getHistory: vi.fn(),
    getLastVerdict: vi.fn(),
    halt: vi.fn(),
  },
}));

import { api } from '../lib/api';

function renderDash(client = new QueryClient({ defaultOptions: { queries: { retry: false } } })) {
  return render(
    <QueryClientProvider client={client}>
      <InfraProvider>
        <MemoryRouter>
          <DashboardPage />
        </MemoryRouter>
      </InfraProvider>
    </QueryClientProvider>
  );
}

describe('DashboardPage MS-D1 honesty + MS-D2 scope', () => {
  beforeEach(() => {
    vi.mocked(api.getSettings).mockResolvedValue({
      settings: {
        connect: {
          kubernetes: { kubeconfig: 'C:/kube/config', context: 'lab', default_namespace: 'default' },
        },
        hints: {
          observability: [
            { tool: 'prometheus', url: 'http://prom.example:9090' },
            { tool: 'loki', url: 'http://loki.example:3100' },
          ],
        },
      },
    });
    vi.mocked(api.getStatus).mockResolvedValue({ state: 'idle', pending_count: 0 });
    vi.mocked(api.getHealth).mockResolvedValue({ status: 'ok' });
    vi.mocked(api.getTelemetryReady).mockResolvedValue({
      prometheus_configured: true,
      loki_configured: true,
      ready: true,
    });
    vi.mocked(api.getPending).mockResolvedValue({
      pending: [
        {
          name: 'k8s-pending',
          target: 'checkout',
          fault_types: ['pod_kill'],
          origin: 'catalog',
          consumed: false,
          infra_id: 'connect-kubernetes',
        },
        {
          name: 'docker-pending',
          target: 'web',
          fault_types: ['latency'],
          origin: 'catalog',
          consumed: false,
          infra_id: 'connect-docker',
        },
      ],
      count: 2,
      state: 'idle',
    });
    vi.mocked(api.getHistory).mockResolvedValue({
      runs: [
        {
          run_id: 'r1',
          name: 'k8s-pass',
          actor: 'sre',
          path_used: 'operator_direct',
          started_at: '2026-09-15T10:00:00Z',
          outcome: 'PASS',
          status: 'PASSED',
          infra_id: 'connect-kubernetes',
          halted: false,
        },
        {
          run_id: 'r2',
          name: 'docker-fail',
          actor: 'sre',
          path_used: 'operator_direct',
          started_at: '2026-09-15T11:00:00Z',
          outcome: 'FAIL',
          status: 'FAILED',
          infra_id: 'connect-docker',
          halted: false,
        },
        {
          run_id: 'r3',
          name: 'k8s-halt',
          actor: 'sre',
          path_used: 'api_halt',
          started_at: '2026-09-15T12:00:00Z',
          outcome: 'FAIL',
          status: 'ROLLBACK',
          infra_id: 'connect-kubernetes',
          halted: true,
        },
      ],
      count: 3,
    });
    vi.mocked(api.getLastVerdict).mockResolvedValue({
      verdict: 'PASS',
      run_id: 'verdict-1',
      checks: [{ id: 'http_health', check_type: 'http_health', passed: true, required: true, message: 'healthy' }],
    });
  });

  it('shows Connect-backed env panel and API sidecar label, not fake cloud target', async () => {
    renderDash();
    expect(await screen.findByTestId('connected-environments')).toBeInTheDocument();
    const select = await screen.findByTestId('connected-env-select');
    const options = Array.from(select.querySelectorAll('option')).map((o) => o.textContent || '');
    expect(options.some((t) => t.includes('k8s://lab'))).toBe(true);
    expect(options.some((t) => t.includes('aws') || t.includes('faas'))).toBe(false);
    expect(screen.getByText(/API sidecar:/i)).toBeInTheDocument();
    expect(screen.getByText(/process liveness, not infra/i)).toBeInTheDocument();
    expect(screen.queryByText(/^Health:/)).toBeNull();
  });

  it('HALT dialog states serial FSM audit intent', async () => {
    vi.mocked(api.getStatus).mockResolvedValue({ state: 'injecting', pending_count: 0 });
    renderDash();
    await waitFor(() => expect(screen.getByRole('button', { name: /EMERGENCY HALT/i })).toBeEnabled());
    fireEvent.click(await screen.findByRole('button', { name: /EMERGENCY HALT/i }));
    expect(await screen.findByText(/audit intent labels only/i)).toBeInTheDocument();
    expect(screen.getByText(/FSM is serial/i)).toBeInTheDocument();
  });

  it('filters KPIs and recent runs by selected env (G2 display-only)', async () => {
    renderDash();
    const select = await screen.findByTestId('connected-env-select');
    await waitFor(() => {
      const options = Array.from(select.querySelectorAll('option')).map((o) => o.textContent || '');
      expect(options.some((t) => t.includes('k8s://lab'))).toBe(true);
    });
    fireEvent.change(select, { target: { value: 'connect-kubernetes' } });

    await waitFor(() => {
      expect(screen.getByTestId('kpi-pass').textContent).toBe('1');
      expect(screen.getByTestId('kpi-fail').textContent).toBe('0');
      expect(screen.getByTestId('kpi-aborted').textContent).toBe('1');
      expect(screen.getByTestId('kpi-pending').textContent).toBe('1');
    });
    expect(screen.getByText('k8s-pass')).toBeInTheDocument();
    expect(screen.getByText('k8s-halt')).toBeInTheDocument();
    expect(screen.queryByText('docker-fail')).toBeNull();
    expect(screen.getAllByText(/G2=A serial FSM unchanged/i).length).toBeGreaterThan(0);
  });

  it('merges the operational verdict and retains outbound-only observability links', async () => {
    renderDash();
    await waitFor(() => {
      expect(screen.getByTestId('verdict-status')).toHaveTextContent(/PASS/i);
    });
    const links = await screen.findByTestId('outbound-obs-links');
    const prom = links.querySelector('a[href="http://prom.example:9090"]');
    const loki = links.querySelector('a[href="http://loki.example:3100"]');
    expect(prom).toBeTruthy();
    expect(loki).toBeTruthy();
    expect(prom?.tagName).toBe('A');
    expect(loki?.tagName).toBe('A');
    // Negative: Option C — links out, never embed
    expect(links.querySelector('iframe')).toBeNull();
    expect(links.querySelector('embed')).toBeNull();
    expect(links.querySelector('object')).toBeNull();
    expect(document.querySelector('[data-testid="ops-kpis"] iframe')).toBeNull();
  });

  it('leads with the latest verdict as a summary and leaves the evidence to the Verdict page', async () => {
    renderDash();
    expect(await screen.findByTestId('verdict-full-link')).toHaveAttribute('href', '/evaluation');
    expect(screen.getByRole('heading', { name: /Latest verdict/ })).toBeInTheDocument();
    expect(screen.queryByText('Where to improve')).toBeNull();
    expect(screen.queryByText('Raw verdict record')).toBeNull();
    expect(screen.queryByLabelText('Verdict source')).toBeNull();
    // the answer comes before the filter that scopes the counts below it
    const verdict = screen.getByTestId('verdict-status');
    const filter = screen.getByTestId('connected-environments');
    expect(verdict.compareDocumentPosition(filter) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  // MODIFIED: Dashboard must use the same failure semantics as Evaluation.
  it('does not color a failed verdict as success', async () => {
    vi.mocked(api.getLastVerdict).mockResolvedValue({ verdict: 'fail' });
    renderDash();
    const line = await screen.findByTestId('verdict-status');
    await waitFor(() => expect(line).toHaveTextContent('FAIL'));
    expect(line).toHaveAttribute('data-role', 'collapsed');
  });

  it('omits sparkline with honest empty when no runs in scope (no flat-zero series)', async () => {
    vi.mocked(api.getHistory).mockResolvedValue({ runs: [], count: 0 });
    renderDash();
    const spark = await screen.findByTestId('ops-sparkline');
    await waitFor(() => expect(spark).toHaveTextContent(/honest empty/i));
    // Negative: must not render a faux bar series when history is empty in scope
    expect(spark.querySelectorAll('[title]').length).toBe(0);
    expect(spark.querySelector('.flex.h-8')).toBeNull();
    expect(spark.textContent || '').not.toMatch(/flat-zero/i);
  });

  it('ops KPI panel has no idle-duration field (negative lock)', async () => {
    renderDash();
    expect(screen.getByLabelText('View filter')).toBeInTheDocument();
    const kpis = await screen.findByTestId('ops-kpis');
    const text = (kpis.textContent || '').toLowerCase();
    expect(kpis.querySelector('[data-testid="kpi-pass"]')).toBeTruthy();
    expect(kpis.querySelector('[data-testid="kpi-fail"]')).toBeTruthy();
    expect(kpis.querySelector('[data-testid="kpi-aborted"]')).toBeTruthy();
    expect(kpis.querySelector('[data-testid="kpi-pending"]')).toBeTruthy();
    // Locked closed: idle-too-long must not re-enter as a KPI label
    expect(text).not.toMatch(/idle/);
    expect(text).not.toMatch(/since last run/);
    expect(text).not.toMatch(/idle-duration|idle_duration|idle duration/);
    expect(kpis.querySelector('[data-testid="kpi-idle"]')).toBeNull();
  });

  it('shows failed reads as unknown and unavailable, never idle or zero', async () => {
    vi.mocked(api.getStatus).mockRejectedValue(new Error('Synthetic status unavailable'));
    vi.mocked(api.getHistory).mockRejectedValue(new Error('Synthetic history unavailable'));
    vi.mocked(api.getPending).mockRejectedValue(new Error('Synthetic queue unavailable'));
    renderDash();
    expect(await screen.findByText('Synthetic status unavailable')).toBeInTheDocument();
    expect(screen.getByText('unknown', { exact: true })).toBeInTheDocument();
    expect(screen.getByTestId('kpi-pass')).toHaveTextContent('—');
    expect(screen.getByTestId('kpi-pending')).toHaveTextContent('—');
    expect(screen.queryByText('Queue empty in this scope')).not.toBeInTheDocument();
    expect(screen.queryByText('No runs recorded in this scope yet.')).not.toBeInTheDocument();
  });
});

it('shows loading separately from empty history', async () => {
  vi.mocked(api.getHistory).mockReturnValue(new Promise(() => {}));
  renderDash();
  expect(await screen.findByText('Run history: Loading…')).toBeInTheDocument();
  expect(screen.queryByText('No runs recorded in this scope yet.')).not.toBeInTheDocument();
});

it('retains cached history with a timestamp when refresh fails', async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client.setQueryData(['history'], { count: 1, runs: [{ run_id: 'synthetic-stale', infra_id: 'connect-kubernetes', name: 'Cached synthetic run',
    actor: 'synthetic', path_used: 'operator_direct', started_at: '2026-11-03T00:00:00Z', status: 'COMPLETED', outcome: 'SUCCESS' }] }, { updatedAt: Date.now() - 60000 });
  vi.mocked(api.getHistory).mockRejectedValue(new Error('Synthetic refresh failed'));
  renderDash(client);
  expect(await screen.findByText(/Run history: Showing stale data/)).toBeInTheDocument();
  expect(screen.getByText('Cached synthetic run')).toBeInTheDocument();
  expect(document.querySelector('time[datetime]')).toBeTruthy();
});

describe('DashboardPage outcome colors and newer-run notice', () => {
  const run = (run_id: string, outcome: string, status: string, halted = false) => ({
    run_id, name: run_id, actor: 'sre', path_used: 'api_hitl', started_at: '2026-11-24T09:00:00Z',
    outcome, status, infra_id: 'connect-kubernetes', halted,
  });

  beforeEach(() => {
    vi.mocked(api.getSettings).mockResolvedValue({ settings: { connect: {}, hints: {} } });
    vi.mocked(api.getStatus).mockResolvedValue({ state: 'idle', pending_count: 0 });
    vi.mocked(api.getHealth).mockResolvedValue({ status: 'ok' });
    vi.mocked(api.getTelemetryReady).mockResolvedValue({ prometheus_configured: true, loki_configured: true, ready: true });
    vi.mocked(api.getPending).mockResolvedValue({ pending: [], count: 0, state: 'idle' });
    vi.mocked(api.getHistory).mockResolvedValue({
      runs: [run('s2a', 'ERROR', 'ERROR'), run('s1a', 'PASS', 'PASSED'), run('h1', 'FAIL', 'ROLLBACK', true)],
      count: 3,
    });
    vi.mocked(api.getLastVerdict).mockResolvedValue({ verdict: 'pass', run_id: 's1a', experiment_name: 's1a',
      metadata: { run_id: 's1a' }, checks: [{ id: 'ready', check_type: 'prometheus_threshold', passed: true, required: true, message: 'ok' }] });
  });

  it('marks each recent run by role and label (not colour alone), with a legend and counts', async () => {
    renderDash();
    const spark = await screen.findByTestId('ops-sparkline');
    await waitFor(() => expect(spark.querySelector('[title="s2a: error"]')).toBeTruthy());
    expect(spark.querySelector('[title="s2a: error"]')).toHaveAttribute('data-role', 'neutral');
    expect(spark.querySelector('[title="h1: aborted"]')).toHaveAttribute('data-role', 'recovered');
    expect(spark.querySelector('[title="s1a: pass"]')).toHaveAttribute('data-role', 'survived');
    expect(spark).toHaveTextContent('h1: ABORTED'); // the screen-reader label, so no outcome is colour-only
    expect(spark).toHaveTextContent('Last 3 runs in scope');
    const legend = screen.getByTestId('ops-sparkline-legend');
    expect(legend).toHaveTextContent('pass (1)');
    expect(legend).toHaveTextContent('error (1)');
    expect(legend).toHaveTextContent('aborted (1)');
    expect(screen.getByTestId('kpi-error')).toHaveTextContent('1');
    expect(screen.queryByTestId('kpi-partial')).toBeNull(); // PARTIAL retired 2026-12-11
  });

  it('says when the newest run saved no verdict and an earlier one is shown', async () => {
    renderDash();
    const note = await screen.findByTestId('verdict-newer-run');
    expect(note).toHaveTextContent('Latest run s2a ended ERROR and saved no verdict of its own.');
    expect(note).toHaveTextContent('Showing the last saved verdict, from s1a (earlier).');
  });
});

describe('DashboardPage during a batch and with inconclusive runs', () => {
  const run = (run_id: string, outcome: string | null, status: string) => ({ run_id, name: run_id, actor: 'sre',
    path_used: 'api_hitl', started_at: '2026-11-25T02:00:00Z', outcome, status, infra_id: 'connect-kubernetes', halted: false });
  beforeEach(() => {
    vi.mocked(api.getSettings).mockResolvedValue({ settings: { connect: {}, hints: {} } });
    vi.mocked(api.getHealth).mockResolvedValue({ status: 'ok' });
    vi.mocked(api.getTelemetryReady).mockResolvedValue({ prometheus_configured: true, loki_configured: true, ready: true });
    vi.mocked(api.getPending).mockResolvedValue({ pending: [], count: 0, state: 'pending_approval' });
    vi.mocked(api.getHistory).mockResolvedValue({ runs: [run('s2', null, 'RUNNING'), run('s1', 'INCONCLUSIVE', 'COMPLETED')], count: 2 });
    vi.mocked(api.getLastVerdict).mockResolvedValue({ verdict: 'inconclusive', run_id: 's1', experiment_name: 's1',
      metadata: { run_id: 's1', run_outcome: 'INCONCLUSIVE', main_outcome: 'PASS', peers: [
        { name: 's1b', target: 'default/email', outcome: 'INCONCLUSIVE', recovery: 'pass', effect: { detail: 'no change in callers latency' } }] },
      checks: [{ id: 'ready', check_type: 'prometheus_threshold', passed: true, required: true, message: 'ok' }] });
  });

  it('keeps HALT available in the gap between stages', async () => {
    vi.mocked(api.getStatus).mockResolvedValue({ state: 'pending_approval', pending_count: 1, run_in_progress: true } as never);
    renderDash();
    await waitFor(() => expect(screen.getByRole('button', { name: /EMERGENCY HALT/i })).toBeEnabled());
  });

  it('counts and colors inconclusive runs, and says a verifying run is still running', async () => {
    vi.mocked(api.getStatus).mockResolvedValue({ state: 'verifying', pending_count: 0 });
    renderDash();
    const spark = await screen.findByTestId('ops-sparkline');
    await waitFor(() => expect(spark.querySelector('[title="s1: inconclusive"]')).toHaveAttribute('data-role', 'neutral'));
    expect(screen.getByTestId('kpi-inconclusive')).toHaveTextContent('1');
    expect(screen.getByTestId('ops-sparkline-legend')).toHaveTextContent('inconclusive (1)');
    expect(await screen.findByTestId('verdict-newer-run')).toHaveTextContent('Latest run s2 is still running.');
    const peers = await screen.findByTestId('verdict-peers');
    expect(peers).toHaveTextContent('Main step (s1): PASS');
    expect(peers).toHaveTextContent('INCONCLUSIVE · s1b on default/email · no change in callers latency · recovery pass');
  });
});

it('fetches the verdict of a judged newer run instead of saying it saved none', async () => {
  vi.mocked(api.getSettings).mockResolvedValue({ settings: { connect: {}, hints: {} } });
  vi.mocked(api.getStatus).mockResolvedValue({ state: 'idle', pending_count: 0 });
  vi.mocked(api.getHealth).mockResolvedValue({ status: 'ok' });
  vi.mocked(api.getTelemetryReady).mockResolvedValue({ prometheus_configured: true, loki_configured: true, ready: true });
  vi.mocked(api.getPending).mockResolvedValue({ pending: [], count: 0, state: 'idle' });
  vi.mocked(api.getHistory).mockResolvedValue({ count: 2, runs: [
    { run_id: 'new', name: 'new', actor: 'a', path_used: 'api_hitl', started_at: 't', outcome: 'PASS', status: 'COMPLETED', infra_id: 'x', halted: false },
    { run_id: 'old', name: 'old', actor: 'a', path_used: 'api_hitl', started_at: 't', outcome: 'PASS', status: 'COMPLETED', infra_id: 'x', halted: false }] });
  const older = { verdict: 'pass', run_id: 'old', experiment_name: 'old', metadata: { run_id: 'old' },
    checks: [{ id: 'c', check_type: 'prometheus_threshold', passed: true, required: true, message: 'ok' }] };
  vi.mocked(api.getLastVerdict).mockReset().mockResolvedValueOnce(older).mockResolvedValueOnce(older)
    .mockResolvedValue({ ...older, run_id: 'new', experiment_name: 'new', metadata: { run_id: 'new' } });
  renderDash();
  expect(await screen.findByTestId('verdict-newer-run')).toHaveTextContent('Latest run new ended PASS; loading its verdict.');
  await waitFor(() => expect(screen.queryByTestId('verdict-newer-run')).not.toBeInTheDocument(), { timeout: 5000 });
  expect(vi.mocked(api.getLastVerdict).mock.calls.length).toBeGreaterThan(1);
});
