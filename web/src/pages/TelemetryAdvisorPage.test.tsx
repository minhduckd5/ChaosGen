import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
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
    approvePending: vi.fn(),
    rejectPending: vi.fn(),
    rejectAllPending: vi.fn(),
    analyzeTelemetry: vi.fn(),
    analyzeFrozenWindow: vi.fn(),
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
        <MemoryRouter initialEntries={[queue ? '/experiments?tab=approvals' : '/telemetry']}>
          <Routes><Route path="/telemetry" element={<TelemetryAdvisorPage />} /><Route path="/experiments" element={<PendingApprovals />} /></Routes>
        </MemoryRouter>
      </InfraProvider>
    </QueryClientProvider>
  );
}

describe('TelemetryAdvisorPage MS-Q1 queue pin UI', () => {
  beforeEach(() => {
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
    vi.mocked(api.analyzeTelemetry).mockResolvedValue({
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

  it.each([false, true])('review approval opens ARM without executing; changed queue=%s', async (changed) => {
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
    await userEvent.click(screen.getByRole('button', { name: 'Approve' }));
    expect(await screen.findByText(/ARM INJECTION/)).toBeInTheDocument();
    expect(api.approvePending).not.toHaveBeenCalled();
    if (changed) {
      vi.mocked(api.getPending).mockResolvedValue({ state: 'pending_approval', count: 1,
        pending: [{ ...exp, scenario_id: 'b'.repeat(64) }] });
      await userEvent.click(screen.getByLabelText(/I verify the blast radius/));
      await userEvent.click(screen.getByRole('button', { name: /CONFIRM & INJECT/ }));
      expect(await screen.findByText(/Cancel and review the current scenario/)).toBeInTheDocument();
      expect(api.approvePending).not.toHaveBeenCalled();
    }
  });

  it('does not call a failed queue empty or idle', async () => {
    vi.mocked(api.getPending).mockRejectedValue(new Error('Synthetic queue unavailable'));
    renderPage(undefined, true);
    expect(await screen.findByText('Synthetic queue unavailable')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Pending approvals' })).toBeInTheDocument();
    expect(screen.queryByText(/Approval queue is empty/)).not.toBeInTheDocument();
  });

  it('uses backend state when an empty queue belongs to an active run', async () => {
    vi.mocked(api.getPending).mockResolvedValue({ pending: [], count: 0, state: 'injecting' });
    renderPage(undefined, true);
    expect(await screen.findByText(/Approval queue is empty. Orchestrator status: injecting/)).toBeInTheDocument();
    expect(screen.queryByText(/Orchestrator is IDLE/)).not.toBeInTheDocument();
  });

  it('shows a failed individual rejection', async () => {
    vi.mocked(api.rejectPending).mockRejectedValue(new Error('Synthetic rejection failed'));
    renderPage(undefined, true);
    await userEvent.click((await screen.findAllByTitle('Remove single scenario from queue'))[0]);
    expect(await screen.findByText('Synthetic rejection failed')).toBeInTheDocument();
  });

  it('shows read-only active LLM from settings with no dropdown or DeepSeek', async () => {
    const { waitFor } = await import('@testing-library/react');
    renderPage();
    const llm = await screen.findByTestId('telemetry-active-llm');
    await waitFor(() => expect(llm).toHaveTextContent(/openai/i));
    expect(llm).toHaveTextContent(/gpt-4o/i);
    expect(llm.querySelector('select')).toBeNull();
    expect(screen.queryByText(/DeepSeek/i)).toBeNull();
    expect(screen.getByRole('link', { name: /Settings → AI/i })).toHaveAttribute(
      'href',
      '/settings'
    );
    const opts = await screen.findByTestId('telemetry-analysis-options');
    expect(opts.querySelector('select[data-testid="opt-ml-model"]')).toBeNull();
    expect(opts).toHaveTextContent(/openai/);
  });

  it('labels the saved selection as Execution profile', async () => {
    renderPage();
    expect(await screen.findByTestId('advisor-target-banner')).toBeInTheDocument();
    const sel = await screen.findByTestId('advisor-target-select');
    expect(screen.getByLabelText('Execution profile')).toBe(sel);
    expect(sel).toHaveValue('connect-kubernetes:hotelbbbbbbbb');
    expect(screen.getByTestId('advisor-target-active-label')).toHaveTextContent(/hotel/i);
  });

  it('surfaces empty analyze outcome instead of silence', async () => {
    const { default: userEvent } = await import('@testing-library/user-event');
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: /Analyze Telemetry/i }));
    expect(await screen.findByTestId('advisor-analysis-outcome')).toHaveTextContent(
      /No experiments queued/i
    );
  });

  it('renders Evidence timeline graph after analyze review payload', async () => {
    const { default: userEvent } = await import('@testing-library/user-event');
    const user = userEvent.setup();
    vi.mocked(api.analyzeTelemetry).mockResolvedValue({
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
    await user.click(await screen.findByRole('button', { name: /Analyze Telemetry/i }));
    expect(await screen.findByTestId('telemetry-review-panel')).toBeInTheDocument();
    expect(screen.getByTestId('anomaly-timeline-graph')).toBeInTheDocument();
    expect(screen.getByTestId('review-anomaly-0')).toHaveTextContent(/frontend/i);
    expect(screen.getByTestId('review-anomaly-1')).toHaveTextContent(/System-wide \/ unattributed/i);
    await user.click(screen.getByTestId('review-anomaly-1'));
    expect(screen.getByTestId('telemetry-review-panel')).toHaveTextContent(/other__\* pools discovered metrics/i);
    await user.click(screen.getByTestId('review-tab-triage'));
    expect(screen.getByTestId('review-triage')).toBeInTheDocument();
  });

  it('Custom ingest mode requires Check connection then shows golden signals', async () => {
    const { default: userEvent } = await import('@testing-library/user-event');
    const user = userEvent.setup();
    renderPage();
    expect(await screen.findByTestId('guided-signals-panel')).toBeInTheDocument();
    expect(screen.getByTestId('ingest-mode-select')).toBeDisabled();
    expect(screen.queryByTestId('guided-custom-panel')).toBeNull();

    await user.click(screen.getByTestId('telemetry-check-connection-btn'));
    expect(await screen.findByTestId('telemetry-check-status')).toHaveTextContent(/prometheus: OK/i);
    expect(api.checkTelemetry).toHaveBeenCalled();
    expect(api.guidedDiscover).toHaveBeenCalled();
    expect(screen.getByTestId('ingest-mode-select')).toBeEnabled();

    await user.selectOptions(screen.getByTestId('ingest-mode-select'), 'custom');
    expect(await screen.findByTestId('guided-custom-panel')).toBeInTheDocument();
    expect(await screen.findByTestId('guided-bucket-traffic')).toBeInTheDocument();
    expect(screen.getByTestId('guided-catalog-summary')).toHaveTextContent(/2 candidates/i);
    expect(screen.getByText(/query previews use generated templates/i)).toBeInTheDocument();
    // MODIFIED: Custom starts collapsed; expanding a group reveals its query preview.
    const traffic = screen.getByRole('button', { name: /Traffic \(1\)/i });
    expect(traffic).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByTestId('guided-signal-traffic:http_requests_total')).toBeNull();
    await user.click(traffic);
    expect(traffic).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByTestId('guided-signal-traffic:http_requests_total')).toBeInTheDocument();
    await user.selectOptions(screen.getByTestId('ingest-mode-select'), 'default');
    await user.selectOptions(screen.getByTestId('ingest-mode-select'), 'custom');
    expect(screen.getByRole('button', { name: /Traffic \(1\)/i })).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByTestId('guided-signal-traffic:http_requests_total')).toBeNull();
    expect(screen.getByTestId('analyze-telemetry-btn')).toBeEnabled();
    await user.click(screen.getByTestId('analyze-telemetry-btn'));
    expect(api.analyzeTelemetry).toHaveBeenCalledWith(
      expect.objectContaining({
        ingest_mode: 'custom',
        custom_queries: expect.arrayContaining([
          expect.objectContaining({ id: 'traffic:http_requests_total' }),
        ]),
        generate_scenarios: true,
        skip_gatekeeper: false,
      })
    );
  });

  it('keeps saved capture outside live tools and shows live options and OUTPUT log dock', async () => {
    const { default: userEvent } = await import('@testing-library/user-event');
    const user = userEvent.setup();
    vi.mocked(api.getMlModels).mockResolvedValueOnce({ default_model_configured: false, models: [
      { path: 'legacy.joblib', label: 'Legacy', group: 'research', reason: 'Incompatible feature contract' },
      { path: 'unreviewed.joblib', label: 'Unreviewed' },
      { path: 'reviewed.joblib', label: 'Reviewed', group: 'candidate' },
    ] });
    renderPage();
    const captures = screen.getAllByRole('heading', { name: 'Analyze a synthetic lab capture', hidden: true });
    expect(captures).toHaveLength(1);
    expect(captures[0].closest('#live-tools')).toBeNull();
    expect(await screen.findByTestId('telemetry-analysis-options')).toBeInTheDocument();
    expect(screen.getByTestId('opt-generate-scenarios')).toBeChecked();
    expect(screen.getByTestId('opt-skip-gatekeeper')).not.toBeChecked();
    expect(screen.queryByTestId('opt-ml-model')).not.toBeInTheDocument();
    expect(screen.getByTestId('telemetry-output-log')).toBeInTheDocument();
    expect(screen.getByText(/No output yet/i)).toBeInTheDocument();

    await user.click(screen.getByTestId('opt-show-advanced'));
    expect(screen.getByTestId('opt-advanced-panel')).toBeInTheDocument();
    expect(screen.queryByTestId('opt-ml-model')).not.toBeInTheDocument();
    expect(api.getMlModels).not.toHaveBeenCalled();
    await user.selectOptions(screen.getByLabelText('Live analysis mode'), 'fit');
    await user.click(screen.getByTestId('opt-skip-gatekeeper'));
    await user.click(await screen.findByRole('button', { name: /Analyze Telemetry/i }));
    expect(api.analyzeTelemetry).toHaveBeenCalledWith(
      expect.objectContaining({ skip_gatekeeper: true, generate_scenarios: true, live_model_mode: 'fit' })
    );
  });

  it('keeps Analyzing state across route remount (shared QueryClient)', async () => {
    const { default: userEvent } = await import('@testing-library/user-event');
    const user = userEvent.setup();
    // MODIFIED: pin Promise<unknown> so resolve matches (value: unknown) => void.
    let resolveAnalyze!: (value: unknown) => void;
    vi.mocked(api.analyzeTelemetry).mockReturnValue(
      new Promise<unknown>((resolve) => {
        resolveAnalyze = resolve;
      }) as ReturnType<typeof api.analyzeTelemetry>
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
    await user.click(await screen.findByTestId('analyze-telemetry-btn'));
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
    expect(await screen.findByTestId('advisor-analysis-outcome')).toHaveTextContent(/Queued 1/i);
  });
});

describe('TelemetryAdvisorPage Arm readiness gate', () => {
  beforeEach(() => {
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
    vi.mocked(api.analyzeTelemetry).mockResolvedValue({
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
      count: 2,
      active_infra_id: 'connect-kubernetes:hotelbbbbbbbb',
      pending: [
        {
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
      ],
    });
    renderPage(undefined, true);
    const readyBtn = await screen.findByTestId('arm-approve-0');
    const blockedBtn = await screen.findByTestId('arm-approve-1');
    expect(readyBtn).not.toBeDisabled();
    expect(blockedBtn).toBeDisabled();
    expect(screen.getByText('requires_setup')).toBeInTheDocument();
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
    vi.mocked(api.approvePending).mockResolvedValue({
      ran: false,
      reason: driftReason,
      outcome: 'BLOCKED',
    });

    renderPage(undefined, true);
    const armBtn = await screen.findByTestId('arm-approve-0');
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
    expect(api.approvePending).toHaveBeenCalledTimes(1);
  });
});

it('uses the frozen live endpoint by default when enabled, without updating settings or choosing a bundle path', async () => {
  vi.clearAllMocks();
  vi.mocked(api.getFrozenPilotStatus).mockResolvedValue({ enabled: true, live_enabled: true });
  vi.mocked(api.analyzeFrozenWindow).mockResolvedValue({ analyzed: true, analysis_mode: 'frozen', metric_series: 28, log_streams: 0, anomalies_found: 0, generated_experiments_count: 0, replaced_unapproved_count: 0 });
  vi.mocked(api.getSettings).mockResolvedValue({settings: {}});
  vi.mocked(api.getPending).mockResolvedValue({pending: [], state: 'idle'} as any);
  renderPage();
  await waitFor(() => expect(screen.getByLabelText('Live analysis mode')).toHaveValue('frozen'));
  await userEvent.click(screen.getByTestId('analyze-telemetry-btn'));
  await waitFor(() => expect(api.analyzeFrozenWindow).toHaveBeenCalled());
  expect(api.analyzeTelemetry).not.toHaveBeenCalled();
  expect(api.updateSettings).not.toHaveBeenCalled();
});
