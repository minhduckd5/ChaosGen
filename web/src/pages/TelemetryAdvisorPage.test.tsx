import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { PendingApprovals } from '../components/PendingApprovals';
import { TelemetryAdvisorPage } from './TelemetryAdvisorPage';
import { InfraProvider } from '../context/InfraContext';

vi.mock('../lib/api', () => ({
  api: {
    getFrozenPilotStatus: vi.fn().mockResolvedValue({ enabled: false, live_enabled: false }),
    getSettings: vi.fn(),
    updateSettings: vi.fn(),
    getPending: vi.fn(),
    approveScript: vi.fn(),
    armPending: vi.fn(),
    rejectPending: vi.fn(),
    rejectAllPending: vi.fn(),
    analyzeTelemetry: vi.fn(),
    analyzeFrozenWindow: vi.fn(),
    analyzeLiveEvidence: vi.fn(),
    listSystemProfiles: vi.fn().mockResolvedValue({ default: 'boutique-lab', systems: [{
      id: 'client-server-plan12', status: 'ready', architecture: 'client_server', site: 'proxmox-local',
      calibration: 'provisional', units: ['frontend-host', 'backend-jvm', 'backend-host'], entry_points: ['backend-api'],
      baseline_hours: 2, retention_seconds: 604800, blind_spots: ['nginx on VM230 exposes no metrics.'] }] }),
    guidedDiscover: vi.fn(),
    checkTelemetry: vi.fn(),
    getMlModels: vi.fn(),
    checkAi: vi.fn(),
    getTelemetryAnalyzeProgress: vi.fn(),
    getLabMeshStatus: vi.fn(),
    prepareLabMesh: vi.fn(),
    teardownLabMesh: vi.fn(),
  },
}));

import { api } from '../lib/api';

function renderPage(client = new QueryClient({ defaultOptions: { queries: { retry: false } } }), queue = false) {
  return render(
    <QueryClientProvider client={client}>
      <InfraProvider>
        <MemoryRouter initialEntries={[queue ? '/experiments?tab=queue' : '/telemetry']}>
          <Routes><Route path="/telemetry" element={<TelemetryAdvisorPage />} /><Route path="/experiments" element={<PendingApprovals stage="queued" />} /></Routes>
        </MemoryRouter>
      </InfraProvider>
    </QueryClientProvider>
  );
}

// Most tests below exercise the hidden legacy controls, so they opt in to showing them.
beforeEach(() => { vi.stubEnv('VITE_CHAOSGEN_LEGACY_ANALYZE', '1'); });
afterEach(() => { vi.unstubAllEnvs(); });

describe('TelemetryAdvisorPage default sources', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_CHAOSGEN_LEGACY_ANALYZE', '');
    vi.mocked(api.getSettings).mockResolvedValue({ settings: {} } as any);
    vi.mocked(api.getPending).mockResolvedValue({ pending: [] } as any);
    vi.mocked(api.getLabMeshStatus).mockResolvedValue({} as any);
  });

  it('offers live and offline analysis and hides the legacy controls', async () => {
    renderPage();
    const source = screen.getByTestId('analysis-source');
    expect(within(source).getByLabelText('Live lab')).toBeChecked();
    expect(screen.getByTestId('analyze-live-evidence-btn')).toBeVisible();
    expect(screen.getByText('Specific window')).toBeVisible();
    expect(screen.queryByText('Live tools (advanced)')).not.toBeInTheDocument();
    // Guided Discovery (with its Check connection) is commented out in the page.
    expect(screen.queryByRole('button', { name: 'Check connection' })).not.toBeInTheDocument();
    // Frozen-path options and the execution profile live with the legacy path; Settings > AI tests the model.
    expect(screen.queryByRole('button', { name: 'Test LLM connection' })).not.toBeInTheDocument();
    expect(screen.queryByTestId('advisor-target-banner')).not.toBeInTheDocument();
    expect(screen.getByTestId('environment-badge')).toHaveTextContent('Kubernetes');
    expect(screen.getByTestId('lab-mesh-panel')).toBeInTheDocument();
    expect(screen.queryByText('Synthetic lab capture')).not.toBeInTheDocument();
    expect(screen.queryByTestId('frozen-rollback')).not.toBeInTheDocument();
    expect(screen.queryByTestId('analyze-frozen-btn')).not.toBeInTheDocument();

    await userEvent.click(within(source).getByLabelText('Offline (pulled dataset)'));
    expect(screen.getByRole('heading', { name: 'Offline analysis' })).toBeVisible();
    expect(screen.queryByTestId('analyze-live-evidence-btn')).not.toBeInTheDocument();
    // Golden-signal discovery needs Prometheus, so it is live only; environment preparation stays.
    expect(screen.queryByRole('button', { name: 'Check connection' })).not.toBeInTheDocument();
    expect(screen.getByTestId('environment-preparation')).toBeVisible();
  });
});

describe('TelemetryAdvisorPage MS-Q1 queue pin UI', () => {
  beforeEach(() => {
    vi.mocked(api.getFrozenPilotStatus).mockResolvedValue({ enabled: true, live_enabled: true });
    vi.mocked(api.getSettings).mockResolvedValue({
      settings: {
        llm_provider: 'openai',
        llm_model: 'gpt-4o',
        hints: { environment: 'kubernetes' },
        connect: {
          kubernetes_profiles: [
            {
              profile_id: 'boutiqueaaaa',
              name: 'kube boutique',
              kubeconfig: 'C:/k/b',
              context: 'boutique',
              is_legacy_singleton: true,
            },
            {
              profile_id: 'hotelbbbbbbbb',
              name: 'kube hotel',
              kubeconfig: 'C:/k/h',
              context: 'hotel',
            },
          ],
          active_kubernetes_profile_id: 'hotelbbbbbbbb',
        },
      },
    });
    vi.mocked(api.updateSettings).mockResolvedValue({ saved: true, settings: {} });
    vi.mocked(api.analyzeFrozenWindow).mockResolvedValue({
      analyzed: true,
      metric_series: 0,
      log_streams: 0,
      anomalies_found: 0,
      generated_experiments_count: 0,
      replaced_unapproved_count: 0,
    });
    vi.mocked(api.guidedDiscover).mockResolvedValue({
      ok: true,
      namespace: 'default',
      service_label: 'service',
      prom_services: [],
      loki_apps: [],
      warnings: [],
      stack_summary: 'HTTP/RPC + cAdvisor',
      suggested_count: 1,
      query_count: 2,
      queries: [
        {
          id: 'traffic:http_requests_total',
          bucket: 'traffic',
          metric: 'http_requests_total',
          query: 'sum(rate(http_requests_total[5m]))',
          source: 'prometheus',
          suggested: true,
          service_label: 'service',
        },
        {
          id: 'errors:http_errors_total',
          bucket: 'errors',
          metric: 'http_errors_total',
          query: 'sum(rate(http_errors_total[5m]))',
          source: 'prometheus',
          suggested: false,
          service_label: 'service',
        },
      ],
    });
    vi.mocked(api.checkTelemetry).mockResolvedValue({
      prometheus: { connected: true, message: "OK (16 targets in 'up' query)" },
      loki: { connected: true, message: 'OK' },
    });
    vi.mocked(api.getMlModels).mockResolvedValue({
      models: [{ label: 'None (Dynamic Fit)', path: '' }],
    });
    vi.mocked(api.checkAi).mockResolvedValue({
      ok: true,
      provider: 'openai',
      model: 'gpt-4o',
      message: 'reachable',
    });
    vi.mocked(api.getTelemetryAnalyzeProgress).mockResolvedValue({
      phase: 'idle',
      message: '',
      seq: 0,
      updated_at: 0,
    });
    vi.mocked(api.getLabMeshStatus).mockResolvedValue({
      state: 'absent',
      auto_approve: false,
      auto_inject: false,
    });
    vi.mocked(api.prepareLabMesh).mockResolvedValue({
      prepared: true,
      auto_approved: false,
      auto_injected: false,
      session: { state: 'ready' },
    });
    vi.mocked(api.teardownLabMesh).mockResolvedValue({
      torn_down: true,
      foreign_deleted: false,
      crds_retained: true,
      session: { state: 'absent' },
    });
    vi.mocked(api.getPending).mockResolvedValue({
      state: 'pending_approval',
      count: 2,
      active_infra_id: 'connect-kubernetes:hotelbbbbbbbb',
      pending: [
        {
          queue: 'queued',
          name: 'ai-pin-boutique',
          target: 'frontend',
          namespace: 'default',
          fault_types: ['process_kill'],
          origin: 'ai_advisor',
          confidence: 0.9,
          hypothesis: 'net flap',
          sci_score: 1,
          consumed: false,
          infra_id: 'connect-kubernetes:boutiqueaaaa',
        },
        {
          queue: 'queued',
          name: 'ai-pin-hotel',
          target: 'cart',
          namespace: 'default',
          fault_types: ['process_kill'],
          origin: 'ai_advisor',
          confidence: 0.8,
          hypothesis: null,
          sci_score: null,
          consumed: false,
          infra_id: 'connect-kubernetes:hotelbbbbbbbb',
        },
      ],
    });
  });

  it('shows pinned profile column and mismatch banner', async () => {
    renderPage(undefined, true);
    expect(await screen.findByTestId('queue-pin-mismatch-banner')).toBeInTheDocument();
    expect(await screen.findByTestId('queue-pin-0')).toHaveTextContent(/boutique/i);
    expect(await screen.findByTestId('queue-pin-1')).toHaveTextContent(/hotel/i);
    expect(screen.getByText(/Pinned profile/i)).toBeInTheDocument();
  });

  it.each([false, true])('review approval never arms or injects; changed queue=%s', async (changed) => {
    vi.mocked(api.approveScript).mockReset().mockResolvedValue({ approved: true });
    vi.mocked(api.armPending).mockReset();
    const id = 'a'.repeat(64);
    const exp = { scenario_id: id, name: 'synthetic-review', target: 'synthetic', namespace: 'synthetic',
      fault_types: ['network_latency'], origin: 'ai_advisor' as const, consumed: false,
      readiness_state: 'ready', arm_allowed: true };
    vi.mocked(api.getPending).mockResolvedValue({ state: 'pending_approval', count: 1, pending: [exp] });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    client.setQueryData(['analyze-telemetry-review'], { summary: { source_label: 'Synthetic', lookback_hours: 1,
      metric_series: 1, total_samples: 1, log_streams: 0, feature_rows: 1, clustering_label: 'Synthetic',
      anomalies_found: 1, gatekeeper_line: 'Not used' }, anomalies: [], clusters: [], timeline: [], gatekeeper: [],
      descriptions: [], scenarios: [{ ...exp, index: 0, sci: null, confidence: null }] });
    renderPage(client);
    await userEvent.click(await screen.findByRole('button', { name: 'Scenarios' }));
    await userEvent.click(screen.getByRole('button', { name: 'Review' }));
    expect(api.approveScript).not.toHaveBeenCalled();
    if (changed) {
      vi.mocked(api.getPending).mockResolvedValue({ state: 'pending_approval', count: 1,
        pending: [{ ...exp, scenario_id: 'b'.repeat(64) }] });
    }
    await userEvent.click(await screen.findByTestId('approve-script-0'));
    if (changed) {
      expect(await screen.findByText(/The queue changed/)).toBeInTheDocument();
      expect(api.approveScript).not.toHaveBeenCalled();
    } else {
      expect(await screen.findByText(/moved to the pending queue. Nothing was injected/)).toBeInTheDocument();
      expect(api.approveScript).toHaveBeenCalledWith(0, id);
    }
    expect(api.armPending).not.toHaveBeenCalled();
    expect(screen.queryByText(/ARM INJECTION/)).not.toBeInTheDocument();
  });

  it('does not call a failed queue empty or idle', async () => {
    vi.mocked(api.getPending).mockRejectedValue(new Error('Synthetic queue unavailable'));
    renderPage(undefined, true);
    expect(await screen.findByText('Synthetic queue unavailable')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Pending queue' })).toBeInTheDocument();
    expect(screen.queryByText(/Pending queue is empty/)).not.toBeInTheDocument();
  });

  it('uses backend state when an empty queue belongs to an active run', async () => {
    vi.mocked(api.getPending).mockResolvedValue({ pending: [], count: 0, state: 'injecting' });
    renderPage(undefined, true);
    expect(await screen.findByText(/Pending queue is empty. Orchestrator status: injecting/)).toBeInTheDocument();
    expect(screen.queryByText(/Orchestrator is IDLE/)).not.toBeInTheDocument();
  });

  it('shows a failed individual rejection', async () => {
    vi.mocked(api.rejectPending).mockRejectedValue(new Error('Synthetic rejection failed'));
    renderPage(undefined, true);
    await userEvent.click((await screen.findAllByTitle('Remove single scenario from queue'))[0]);
    expect(await screen.findByText('Synthetic rejection failed')).toBeInTheDocument();
  });

  it('restores analysis controls without restoring model selectors', async () => {
    renderPage();
    const live = within(document.getElementById('live-tools')!);
    expect(live.getByTestId('telemetry-analysis-options')).toBeVisible();
    expect(live.queryByRole('button', { name: 'Check connection' })).not.toBeInTheDocument();
    expect(live.queryByText('Discovery only: does not change the frozen analysis')).not.toBeInTheDocument();
    expect(live.getByRole('button', { name: 'Test LLM connection' })).toBeVisible();
    // K-means and detector tuning are hidden: the advanced toggle and its controls are not rendered.
    expect(live.queryByLabelText('Show Advanced / Developer Options')).not.toBeInTheDocument();
    expect(live.queryByRole('group', { name: 'Cluster Mode (K)' })).not.toBeInTheDocument();
    expect(live.queryByLabelText('Z-Score Threshold')).not.toBeInTheDocument();
    expect(live.queryByLabelText('Live analysis mode')).not.toBeInTheDocument();
    expect(screen.queryByTestId('telemetry-active-llm')).not.toBeInTheDocument();
    expect(screen.queryByTestId('opt-ml-model')).not.toBeInTheDocument();
    expect(api.getMlModels).not.toHaveBeenCalled();
  });

  it('analyzes without changing the saved execution profile', async () => {
    renderPage();
    await userEvent.click(await screen.findByTestId('analyze-frozen-btn'));
    await waitFor(() => expect(api.analyzeFrozenWindow).toHaveBeenCalled());
    expect(api.updateSettings).not.toHaveBeenCalled();
    expect(screen.getByTestId('advisor-target-select')).toHaveValue('connect-kubernetes:hotelbbbbbbbb');
  });

  it('surfaces empty analyze outcome instead of silence', async () => {
    const { default: userEvent } = await import('@testing-library/user-event');
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByTestId('analyze-frozen-btn'));
    expect(await screen.findByTestId('advisor-analysis-outcome')).toHaveTextContent(
      /No scenarios were staged/i
    );
  });

  it('renders Evidence timeline graph after analyze review payload', async () => {
    const { default: userEvent } = await import('@testing-library/user-event');
    const user = userEvent.setup();
    vi.mocked(api.analyzeFrozenWindow).mockResolvedValue({
      analyzed: true,
      metric_series: 10,
      log_streams: 1,
      anomalies_found: 1,
      generated_experiments_count: 0,
      replaced_unapproved_count: 0,
      review: {
        summary: {
          source_label: 'live (1.0h)',
          lookback_hours: 1,
          window_start: '2024-01-01T00:00:00+00:00',
          window_end: '2024-01-01T01:00:00+00:00',
          metric_series: 10,
          total_samples: 100,
          log_streams: 1,
          feature_rows: 4,
          clustering_label: 'auto-k=2',
          anomalies_found: 1,
          gatekeeper_line: 'Gatekeeper: 0 candidates, noise dropped: 0, transient: 0 | Described: 0 | Scenarios: 0',
          empty_help: null,
        },
        anomalies: [
          {
            service_name: 'frontend',
            severity: 0.8,
            time_window: '2024-01-01 00:15-00:45 UTC',
            source_cluster_id: 0,
            top_features: [{ name: 'http_errors', z: 3.2 }],
          },
          // MODIFIED: the reserved entity must render as telemetry, not a service.
          {
            service_name: '_system',
            severity: 0.5,
            time_window: '2024-01-01 00:15-00:45 UTC',
            source_cluster_id: 1,
            top_features: [{ name: 'other__mean', z: 2.6 }],
          },
        ],
        clusters: [],
        timeline: [
          { t: '2024-01-01T00:00:00Z', score: 0.1, cluster: -1, anomalous: false },
          { t: '2024-01-01T00:15:00Z', score: 0.9, cluster: 0, anomalous: true },
        ],
        gatekeeper: [],
        descriptions: [],
        scenarios: [],
      },
    });
    renderPage();
    await user.click(await screen.findByTestId('analyze-frozen-btn'));
    expect(await screen.findByTestId('telemetry-review-panel')).toBeInTheDocument();
    expect(screen.getByTestId('anomaly-timeline-graph')).toBeInTheDocument();
    expect(screen.getByTestId('review-anomaly-0')).toHaveTextContent(/frontend/i);
    expect(screen.getByTestId('review-anomaly-1')).toHaveTextContent(/System-wide \/ unattributed/i);
    await user.click(screen.getByTestId('review-anomaly-1'));
    expect(screen.getByTestId('telemetry-review-panel')).toHaveTextContent(/other__\* pools discovered metrics/i);
    await user.click(screen.getByTestId('review-tab-triage'));
    expect(screen.getByTestId('review-triage')).toBeInTheDocument();
  });

  it('shows admission refusal without trying legacy analysis, discovery or fitting', async () => {
    vi.mocked(api.analyzeFrozenWindow).mockRejectedValueOnce(new Error('No eligible detector: identity drift.'));
    renderPage();
    await userEvent.click(await screen.findByTestId('analyze-frozen-btn'));
    expect(await screen.findByTestId('advisor-analysis-error')).toHaveTextContent('identity drift');
    expect(api.analyzeFrozenWindow).toHaveBeenCalledTimes(1);
    expect(api.analyzeTelemetry).not.toHaveBeenCalled();
    expect(api.guidedDiscover).not.toHaveBeenCalled();
    expect(api.updateSettings).not.toHaveBeenCalled();
    expect(screen.queryByText(/Force Replace Queue/)).not.toBeInTheDocument();
  });

  it('keeps saved capture separate and sends only a bounded frozen window with the default K', async () => {
    renderPage();
    const captures = screen.getAllByRole('heading', { name: 'Analyze a synthetic lab capture', hidden: true });
    expect(captures).toHaveLength(1);
    expect(captures[0].closest('#live-tools')).toBeNull();
    expect(screen.getByTestId('telemetry-output-log')).toBeInTheDocument();
    await userEvent.click(await screen.findByTestId('analyze-frozen-btn'));
    await waitFor(() => expect(api.analyzeFrozenWindow).toHaveBeenCalled());
    const calls = vi.mocked(api.analyzeFrozenWindow).mock.calls;
    const [start, end, mode, k] = calls[calls.length - 1];
    expect([mode, k]).toEqual(['fixed', 2]);   // default K; the K control is hidden
    expect(end - start).toBe(86400);
    expect(start % 60).toBe(0);
    expect(end % 60).toBe(0);
    expect(api.analyzeTelemetry).not.toHaveBeenCalled();
  });

  it('keeps Analyzing state across route remount (shared QueryClient)', async () => {
    const { default: userEvent } = await import('@testing-library/user-event');
    const user = userEvent.setup();
    // MODIFIED: pin Promise<unknown> so resolve matches (value: unknown) => void.
    let resolveAnalyze!: (value: unknown) => void;
    vi.mocked(api.analyzeFrozenWindow).mockReturnValue(
      new Promise<unknown>((resolve) => {
        resolveAnalyze = resolve;
      }) as ReturnType<typeof api.analyzeFrozenWindow>
    );

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const tree = (
      <QueryClientProvider client={client}>
        <InfraProvider>
          <MemoryRouter>
            <TelemetryAdvisorPage />
          </MemoryRouter>
        </InfraProvider>
      </QueryClientProvider>
    );

    const first = render(tree);
    await user.click(await screen.findByTestId('analyze-frozen-btn'));
    expect(await screen.findByRole('button', { name: /Analyzing/i })).toBeDisabled();

    first.unmount();
    render(tree);
    expect(await screen.findByRole('button', { name: /Analyzing/i })).toBeDisabled();

    resolveAnalyze({
      analyzed: true,
      metric_series: 1,
      log_streams: 1,
      anomalies_found: 2,
      generated_experiments_count: 1,
      replaced_unapproved_count: 0,
    });
    expect(await screen.findByTestId('advisor-analysis-outcome')).toHaveTextContent(/No scenarios were staged/i);
  });
});

describe('TelemetryAdvisorPage Arm readiness gate', () => {
  beforeEach(() => {
    vi.mocked(api.getFrozenPilotStatus).mockResolvedValue({ enabled: true, live_enabled: true });
    vi.mocked(api.getSettings).mockResolvedValue({
      settings: {
        llm_provider: 'openai',
        llm_model: 'gpt-4o',
        hints: { environment: 'kubernetes' },
        connect: {
          kubernetes_profiles: [
            {
              profile_id: 'hotelbbbbbbbb',
              name: 'kube hotel',
              kubeconfig: 'C:/k/h',
              context: 'hotel',
              is_legacy_singleton: true,
            },
          ],
          active_kubernetes_profile_id: 'hotelbbbbbbbb',
        },
      },
    });
    vi.mocked(api.updateSettings).mockResolvedValue({ saved: true, settings: {} });
    vi.mocked(api.analyzeFrozenWindow).mockResolvedValue({
      analyzed: true,
      metric_series: 0,
      log_streams: 0,
      anomalies_found: 0,
      generated_experiments_count: 0,
      replaced_unapproved_count: 0,
    });
    vi.mocked(api.guidedDiscover).mockResolvedValue({
      ok: true,
      namespace: 'default',
      service_label: 'service',
      prom_services: [],
      loki_apps: [],
      warnings: [],
      stack_summary: 'HTTP/RPC',
      suggested_count: 0,
      query_count: 0,
      queries: [],
    });
    vi.mocked(api.checkTelemetry).mockResolvedValue({
      prometheus: { connected: true, message: 'OK' },
      loki: { connected: true, message: 'OK' },
    });
    vi.mocked(api.getMlModels).mockResolvedValue({
      models: [{ label: 'None (Dynamic Fit)', path: '' }],
    });
    vi.mocked(api.checkAi).mockResolvedValue({
      ok: true,
      provider: 'openai',
      model: 'gpt-4o',
      message: 'reachable',
    });
    vi.mocked(api.getTelemetryAnalyzeProgress).mockResolvedValue({
      phase: 'idle',
      message: '',
      seq: 0,
      updated_at: 0,
    });
    vi.mocked(api.getLabMeshStatus).mockResolvedValue({
      state: 'absent',
      auto_approve: false,
      auto_inject: false,
    });
  });

  it('disables Arm when readiness_state is not ready', async () => {
    vi.mocked(api.getPending).mockResolvedValue({
      state: 'pending_approval',
      count: 3,
      active_infra_id: 'connect-kubernetes:hotelbbbbbbbb',
      pending: [
        {
          queue: 'queued',
          name: 'ai-ready-cart',
          target: 'cartservice',
          namespace: 'default',
          fault_types: ['network_latency'],
          origin: 'ai_advisor',
          confidence: 0.9,
          hypothesis: null,
          sci_score: null,
          consumed: false,
          infra_id: 'connect-kubernetes:hotelbbbbbbbb',
          readiness_state: 'ready',
          arm_allowed: true,
        },
        {
          queue: 'queued',
          name: 'ai-needs-mesh',
          target: 'frontend',
          namespace: 'default',
          fault_types: ['network_latency'],
          origin: 'catalog',
          confidence: 0.8,
          hypothesis: null,
          sci_score: null,
          consumed: false,
          infra_id: 'connect-kubernetes:hotelbbbbbbbb',
          readiness_state: 'requires_setup',
          readiness_reasons: ['Chaos Mesh CRDs not found'],
          arm_allowed: false,
        },
        {
          queue: 'queued',
          name: 'frozen-review-draft',
          target: 'frontend',
          fault_types: ['resource_exhaustion'],
          origin: 'ai_advisor',
          confidence: 0.5,
          consumed: false,
          readiness_state: 'requires_setup',
          readiness_reasons: ['Frozen Review draft; target and readiness require separate verification.'],
          arm_allowed: false,
        },
      ],
    });
    renderPage(undefined, true);
    const readyBtn = await screen.findByTestId('arm-run-0');
    const blockedBtn = await screen.findByTestId('arm-run-1');
    expect(readyBtn).not.toBeDisabled();
    expect(blockedBtn).toBeDisabled();
    expect(screen.getByTestId('arm-run-2')).toBeDisabled();
    expect(screen.getByText('80%')).toBeInTheDocument();
    expect(screen.getByText('unvalidated draft')).toBeInTheDocument();
    expect(screen.queryByText('50%')).not.toBeInTheDocument();
  });

  it('shows Arm blocked capability-drift reason and refreshes readiness (no success)', async () => {
    const user = userEvent.setup();
    const driftReason =
      'Arm blocked: capability drift — Chaos Mesh CRDs not found on fresh probe';
    let pendingCalls = 0;
    vi.mocked(api.getPending).mockImplementation(async () => {
      pendingCalls += 1;
      if (pendingCalls <= 3) {
        return {
          state: 'pending_approval',
          count: 1,
          active_infra_id: 'connect-kubernetes:hotelbbbbbbbb',
          pending: [
            {
              queue: 'queued',
              name: 'ai-ready-cart',
              scenario_id: 'a'.repeat(64),
              target: 'cartservice',
              namespace: 'default',
              fault_types: ['network_latency'],
              origin: 'ai_advisor',
              confidence: 0.9,
              hypothesis: null,
              sci_score: null,
              consumed: false,
              infra_id: 'connect-kubernetes:hotelbbbbbbbb',
              readiness_state: 'ready',
              arm_allowed: true,
            },
          ],
        };
      }
      return {
        state: 'pending_approval',
        count: 1,
        active_infra_id: 'connect-kubernetes:hotelbbbbbbbb',
        pending: [
          {
            queue: 'queued',
            name: 'ai-ready-cart',
            scenario_id: 'a'.repeat(64),
            target: 'cartservice',
            namespace: 'default',
            fault_types: ['network_latency'],
            origin: 'ai_advisor',
            confidence: 0.9,
            hypothesis: null,
            sci_score: null,
            consumed: false,
            infra_id: 'connect-kubernetes:hotelbbbbbbbb',
            readiness_state: 'requires_setup',
            readiness_reasons: ['Chaos Mesh CRDs not found'],
            arm_allowed: false,
          },
        ],
      };
    });
    vi.mocked(api.armPending).mockReset().mockResolvedValue({
      ran: false,
      reason: driftReason,
      outcome: 'BLOCKED',
    });

    renderPage(undefined, true);
    const armBtn = await screen.findByTestId('arm-run-0');
    expect(armBtn).not.toBeDisabled();
    await user.click(armBtn);
    expect(await screen.findByText(/ARM INJECTION/i)).toBeInTheDocument();
    const confirm = await screen.findByLabelText(/I verify the blast radius/i);
    await user.click(confirm);
    await user.click(screen.getByRole('button', { name: /CONFIRM & INJECT/i }));

    expect(await screen.findByTestId('error-banner')).toHaveTextContent(/Arm blocked/i);
    expect(screen.getByTestId('error-banner')).toHaveTextContent(/capability drift/i);
    // Dialog stays open — not a successful run dismissal
    expect(screen.getByText(/ARM INJECTION/i)).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByText('requires_setup')).toBeInTheDocument();
    });
    expect(api.armPending).toHaveBeenCalledTimes(1);
  });
});

it('uses the frozen live endpoint by default when enabled, without updating settings or choosing a bundle path', async () => {
  vi.clearAllMocks();
  vi.mocked(api.getFrozenPilotStatus).mockResolvedValue({ enabled: true, live_enabled: true });
  vi.mocked(api.analyzeFrozenWindow).mockResolvedValue({ analyzed: true, analysis_mode: 'frozen', metric_series: 28, log_streams: 0, anomalies_found: 0, generated_experiments_count: 0, replaced_unapproved_count: 0 });
  vi.mocked(api.getSettings).mockResolvedValue({settings: {}});
  vi.mocked(api.getPending).mockResolvedValue({pending: [], state: 'idle'} as any);
  renderPage();
  await waitFor(() => expect(screen.getByTestId('analyze-frozen-btn')).toBeEnabled());
  await userEvent.click(screen.getByTestId('analyze-frozen-btn'));
  await waitFor(() => expect(api.analyzeFrozenWindow).toHaveBeenCalled());
  expect(api.analyzeTelemetry).not.toHaveBeenCalled();
  expect(api.updateSettings).not.toHaveBeenCalled();
});

it('keeps the frozen rollback available without querying an enable switch', async () => {
  vi.clearAllMocks();
  vi.mocked(api.getFrozenPilotStatus).mockResolvedValue({ enabled: false, live_enabled: false });
  renderPage();
  expect(await screen.findByTestId('analyze-frozen-btn')).toBeEnabled();
  expect(api.getFrozenPilotStatus).not.toHaveBeenCalled();
  expect(screen.queryByText(/pilot is OFF/)).not.toBeInTheDocument();
  expect(api.analyzeTelemetry).not.toHaveBeenCalled();
});

it('runs live analysis with the evidence pipeline and keeps frozen detectors as a rollback', async () => {
  const { default: userEvent } = await import('@testing-library/user-event');
  const user = userEvent.setup();
  vi.mocked(api.analyzeLiveEvidence).mockResolvedValue({
    analysis_mode: 'evidence', inspection_status: 'not_requested', inspection: null,
    live_window: { observation_start: 3960, observation_end: 4860, baseline_start: 3960 - 2 * 3600, baseline_end: 3960,
      source: 'approved lab Prometheus', mode: 'read-only queries' },
    report: { observation_start: 3960, observation_end: 4860, baseline_capture_sha256: ['b'], unavailable_inputs: ['logs', 'traces'],
      services: [{ namespace: 'default', service: 'adservice', signals: {}, triage: {
        verdict: 'noise', reason: 'comparable_samples_within_range', baseline_pod_binding: 'same_pod',
        workload_match: 'comparable', impact: 'unknown', experiment_eligible: false, deviations: [] } }] },
  });
  renderPage();
  await user.click(await screen.findByTestId('analyze-live-evidence-btn'));
  expect(api.analyzeLiveEvidence).toHaveBeenCalledWith(15, false, { autoGenerate: true });
  expect(screen.getByTestId('live-window-note')).toHaveTextContent(/UTC, compared with the 2 h before it/);
  expect(screen.queryByLabelText('Baseline hours')).not.toBeInTheDocument();
  expect(await screen.findByText('1 services in the capture')).toBeInTheDocument();
  expect(api.analyzeFrozenWindow).not.toHaveBeenCalled();
  expect(screen.getByTestId('frozen-rollback')).toHaveTextContent('Rollback: frozen detectors (legacy)');
});

function localInput(msAgo: number) {
  // the value a datetime-local input holds: local wall time, minute precision
  const d = new Date(Date.now() - msAgo);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

const liveResultFor = (kind: 'lookback' | 'specific', verdict: 'noise' | 'unknown'): Awaited<ReturnType<typeof api.analyzeLiveEvidence>> => ({
  analysis_mode: 'evidence' as const, inspection_status: 'not_requested' as const, inspection: null,
  live_window: { observation_start: 1795068000, observation_end: 1795068900, baseline_start: 1795060800, baseline_end: 1795068000,
    source: 'approved lab Prometheus', mode: 'read-only queries', window_kind: kind },
  report: { observation_start: 1795068000, observation_end: 1795068900, baseline_capture_sha256: ['b'], unavailable_inputs: ['logs', 'traces'],
    services: [{ namespace: 'default', service: 'adservice', signals: {}, triage: {
      verdict, reason: verdict === 'unknown' ? 'incomplete_comparison' : 'comparable_samples_within_range',
      baseline_pod_binding: 'same_pod', workload_match: 'unverified', impact: 'unknown', experiment_eligible: false, deviations: [] } }] },
});

it('analyzes a specific window chosen in local time and says which window was used', async () => {
  const { default: userEvent } = await import('@testing-library/user-event');
  const { fireEvent } = await import('@testing-library/react');
  const user = userEvent.setup();
  vi.mocked(api.analyzeLiveEvidence).mockReset();
  vi.mocked(api.analyzeLiveEvidence).mockResolvedValue(liveResultFor('specific', 'noise'));
  renderPage();
  const button = await screen.findByTestId('analyze-live-evidence-btn');
  expect(screen.queryByLabelText('Window start (your local time)')).not.toBeInTheDocument();
  await user.click(screen.getByLabelText('Specific window'));
  expect(button).toBeDisabled();
  expect(screen.getByTestId('live-window-invalid')).toHaveTextContent('Choose a start time');
  const value = localInput(3 * 86400000);
  fireEvent.change(screen.getByLabelText('Window start (your local time)'), { target: { value } });
  const expected = Math.floor(new Date(value).getTime() / 60000) * 60;
  expect(screen.getByTestId('live-start-utc')).toHaveTextContent(`${value.replace('T', ' ')} local (24 h) =`);
  expect(screen.getByTestId('live-start-utc')).toHaveTextContent('UTC');
  expect(button).toBeEnabled();
  await user.click(button);
  expect(api.analyzeLiveEvidence).toHaveBeenCalledWith(15, false, { observationStart: expected, autoGenerate: true });
  expect(await screen.findByTestId('live-window-note')).toHaveTextContent(/Specific window: 2026-11-\d\d \d\d:\d\d to \d\d:\d\d UTC/);
});

it('rejects a window that is in the future or older than the retention before calling the server', async () => {
  const { default: userEvent } = await import('@testing-library/user-event');
  const { fireEvent } = await import('@testing-library/react');
  const user = userEvent.setup();
  vi.mocked(api.analyzeLiveEvidence).mockReset();
  renderPage();
  await user.click(await screen.findByLabelText('Specific window'));
  const input = screen.getByLabelText('Window start (your local time)');
  const button = screen.getByTestId('analyze-live-evidence-btn');
  fireEvent.change(input, { target: { value: localInput(-3600000) } });          // an hour from now
  expect(button).toBeDisabled();
  expect(screen.getByTestId('live-window-invalid')).toHaveTextContent('Analyze opens at');
  fireEvent.change(input, { target: { value: localInput(20 * 86400000) } });     // 20 days ago
  expect(button).toBeDisabled();
  fireEvent.change(input, { target: { value: localInput(86400000) } });
  expect(button).toBeEnabled();
  expect(api.analyzeLiveEvidence).not.toHaveBeenCalled();
});

it('enables Analyze once a too-recent window is old enough, without retyping it', async () => {
  const { act, fireEvent } = await import('@testing-library/react');
  vi.mocked(api.analyzeLiveEvidence).mockReset();
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
  const clock = vi.spyOn(Date, 'now');
  try {
    renderPage();
    fireEvent.click(await screen.findByLabelText('Specific window'));
    const button = screen.getByTestId('analyze-live-evidence-btn');
    // 15 min ending about a minute ago: inside the two-minute settle time
    fireEvent.change(screen.getByLabelText('Window start (your local time)'), { target: { value: localInput(16 * 60000) } });
    expect(button).toBeDisabled();
    expect(screen.getByTestId('live-window-invalid')).toHaveTextContent('Analyze opens at');
    clock.mockReturnValue(new Date().getTime() + 90000);
    act(() => { vi.advanceTimersByTime(15000); });
    expect(button).toBeEnabled();
    expect(screen.queryByTestId('live-window-invalid')).not.toBeInTheDocument();
  } finally {
    clock.mockRestore();
    vi.useRealTimers();
  }
});

it('pins a fixed baseline before the window, refuses one after it, and says which baseline was used', async () => {
  const { default: userEvent } = await import('@testing-library/user-event');
  const { fireEvent } = await import('@testing-library/react');
  const user = userEvent.setup();
  vi.mocked(api.analyzeLiveEvidence).mockReset();
  const result = liveResultFor('specific', 'noise');
  vi.mocked(api.analyzeLiveEvidence).mockResolvedValue({ ...result,
    live_window: { ...result.live_window, baseline_start: 1795053600, baseline_end: 1795060800, baseline_kind: 'fixed' } });
  renderPage();
  await user.click(await screen.findByLabelText('Specific window'));
  const start = localInput(86400000);
  fireEvent.change(screen.getByLabelText('Window start (your local time)'), { target: { value: start } });
  const button = screen.getByTestId('analyze-live-evidence-btn');
  fireEvent.change(screen.getByTestId('live-baseline-end'), { target: { value: localInput(86400000 - 3600000) } });
  expect(screen.getByTestId('live-baseline-end-invalid')).toBeInTheDocument();   // ends after the window starts
  expect(button).toBeDisabled();
  const pinned = localInput(86400000 + 3600000);
  fireEvent.change(screen.getByTestId('live-baseline-end'), { target: { value: pinned } });
  expect(button).toBeEnabled();
  await user.click(button);
  expect(api.analyzeLiveEvidence).toHaveBeenCalledWith(15, false, {
    observationStart: Math.floor(new Date(start).getTime() / 60000) * 60,
    baselineEnd: Math.floor(new Date(pinned).getTime() / 60000) * 60, autoGenerate: true });
  expect(await screen.findByTestId('live-window-note')).toHaveTextContent(/compared with the fixed baseline/);
});

it('explains a specific window with no usable data and switching back to the latest window sends no start', async () => {
  const { default: userEvent } = await import('@testing-library/user-event');
  const { fireEvent } = await import('@testing-library/react');
  const user = userEvent.setup();
  vi.mocked(api.analyzeLiveEvidence).mockReset();
  vi.mocked(api.analyzeLiveEvidence).mockResolvedValueOnce(liveResultFor('specific', 'unknown'));
  renderPage();
  await user.click(await screen.findByLabelText('Specific window'));
  fireEvent.change(screen.getByLabelText('Window start (your local time)'), { target: { value: localInput(5 * 86400000) } });
  await user.click(screen.getByTestId('analyze-live-evidence-btn'));
  expect(await screen.findByTestId('live-window-no-data')).toHaveTextContent('1 of 1 services have no usable data in that window');
  vi.mocked(api.analyzeLiveEvidence).mockResolvedValueOnce(liveResultFor('lookback', 'noise'));
  await user.click(screen.getByLabelText('Last N minutes (ending now)'));
  await user.click(screen.getByTestId('analyze-live-evidence-btn'));
  expect(vi.mocked(api.analyzeLiveEvidence).mock.calls[1]).toEqual([15, false, { autoGenerate: true }]);
});


it('analyzes a bare-metal system profile with its baseline and without model review', async () => {
  const { default: userEvent } = await import('@testing-library/user-event');
  const user = userEvent.setup();
  vi.mocked(api.analyzeLiveEvidence).mockReset();
  vi.mocked(api.analyzeLiveEvidence).mockResolvedValueOnce(liveResultFor('lookback', 'noise'));
  renderPage();
  await screen.findByRole('option', { name: /client-server-plan12/ });
  await user.selectOptions(screen.getByTestId('live-system-select'), 'client-server-plan12');
  expect(screen.getByTestId('live-system-summary')).toHaveTextContent('provisional thresholds');
  expect(screen.getByLabelText('Also send flagged services to the configured model for review.')).toBeDisabled();
  await user.click(screen.getByTestId('analyze-live-evidence-btn'));
  expect(vi.mocked(api.analyzeLiveEvidence).mock.calls[0]).toEqual(
    [15, false, { system: 'client-server-plan12', baselineHours: 2, autoGenerate: false }]);
  // the profile has no host driver: automatic generation is shown, disabled, with the reason
  expect(screen.getByLabelText('Generate chaos scenarios automatically when a real anomaly is found.')).toBeDisabled();
  expect(screen.getByTestId('test-model-btn')).toBeVisible();
});

it('sends the automatic-generation choice for a host system before Analyze, and tests the model from the form', async () => {
  const user = userEvent.setup();
  vi.mocked(api.getSettings).mockResolvedValue({ settings: { llm_provider: 'openai', llm_model: 'openclaw-full' } } as any);
  vi.mocked(api.getPending).mockResolvedValue({ pending: [] } as any);
  vi.mocked(api.listSystemProfiles).mockResolvedValueOnce({ default: 'boutique-lab', systems: [{ id: 'p12', name: 'plan12', driver: 'host',
    status: 'ready', architecture: 'client_server', units: ['backend-jvm'], entry_points: [], baseline_hours: 2,
    retention_seconds: 604800 }] } as any);
  vi.mocked(api.checkAi).mockResolvedValue({ ok: true, provider: 'openai', model: 'openclaw-full', message: 'models.list OK' } as any);
  vi.mocked(api.analyzeLiveEvidence).mockReset();
  vi.mocked(api.analyzeLiveEvidence).mockResolvedValueOnce(liveResultFor('lookback', 'noise'));
  renderPage();
  await screen.findByRole('option', { name: /plan12/ });
  await user.selectOptions(screen.getByTestId('live-system-select'), 'p12');
  const auto = screen.getByLabelText('Generate chaos scenarios automatically when a real anomaly is found.');
  expect(auto).toBeChecked();
  expect(screen.getByText(/Uses the Settings → AI model \(openai \/ openclaw-full\)/)).toBeVisible();
  await user.click(screen.getByTestId('test-model-btn'));
  expect(await screen.findByTestId('test-model-result')).toHaveTextContent('ok openai/openclaw-full');
  await user.click(auto);
  await user.click(screen.getByTestId('analyze-live-evidence-btn'));
  expect(vi.mocked(api.analyzeLiveEvidence).mock.calls[0][2]).toMatchObject({ system: 'p12', autoGenerate: false });
});

it('shows a Kubernetes profile on the pinned Boutique source in place of the built-in lab and analyzes it the same way', async () => {
  const { default: userEvent } = await import('@testing-library/user-event');
  const user = userEvent.setup();
  vi.mocked(api.listSystemProfiles).mockResolvedValueOnce({ default: 'boutique-lab', systems: [
    { id: 'boutiq01aaaa', name: 'kube boutique', driver: 'kubernetes', status: 'ready', collector: 'builtin_boutique',
      architecture: 'microservices', units: ['adservice'], entry_points: ['frontend', 'checkoutservice'], baseline_hours: 2,
      retention_seconds: 13 * 86400 }] });
  vi.mocked(api.analyzeLiveEvidence).mockReset();
  vi.mocked(api.analyzeLiveEvidence).mockResolvedValueOnce(liveResultFor('lookback', 'noise'));
  renderPage();
  const option = await screen.findByRole('option', { name: /kube boutique \(Kubernetes, built-in Boutique collector/ });
  expect(screen.queryByRole('option', { name: /^Boutique lab/ })).toBeNull();          // listed once
  expect(screen.getByTestId('live-system-select')).toHaveValue('boutiq01aaaa');
  expect(option).toBeInTheDocument();
  expect(screen.getByTestId('live-system-linked')).toHaveTextContent('built-in Boutique collector');
  expect(screen.queryByTestId('live-system-summary')).toBeNull();
  expect(screen.getByLabelText('Also send flagged services to the configured model for review.')).toBeEnabled();
  await user.click(screen.getByTestId('analyze-live-evidence-btn'));
  expect(vi.mocked(api.analyzeLiveEvidence).mock.calls[0]).toEqual([15, false, { autoGenerate: true }]);     // exactly the built-in request
});
