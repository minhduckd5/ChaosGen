/**
 * Settings retains AI configuration; frozen live analysis uses no LLM or legacy fitting path.
 */
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, cleanup, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { SettingsPage } from './SettingsPage';
import { TelemetryAdvisorPage } from './TelemetryAdvisorPage';
import { InfraProvider } from '../context/InfraContext';

vi.mock('../lib/api', () => ({
  api: {
    getSettings: vi.fn(),
    updateSettings: vi.fn(),
    getSecrets: vi.fn(),
    putSecrets: vi.fn(),
    checkAi: vi.fn(),
    checkTelemetry: vi.fn(),
    sweepOrphans: vi.fn(),
    testConnectKubernetes: vi.fn(),
    testConnectDocker: vi.fn(),
    testConnectBroker: vi.fn(),
    testConnectToxiproxy: vi.fn(),
    getPending: vi.fn(),
    approveScript: vi.fn(),
    rejectPending: vi.fn(),
    rejectAllPending: vi.fn(),
    analyzeTelemetry: vi.fn(),
    analyzeFrozenWindow: vi.fn(),
    getFrozenPilotStatus: vi.fn(),
    getLabMeshStatus: vi.fn(),
  },
  getStoredOperator: () => 'operator',
  getStoredGatewaySecret: () => '',
  setStoredOperator: vi.fn(),
  setStoredGatewaySecret: vi.fn(),
}));

import { api } from '../lib/api';

type SettingsDoc = Record<string, unknown>;

function emptySecrets() {
  return {
    secrets: [
      { key: 'OLLAMA_URL', is_set: false },
      { key: 'OPENAI_API_KEY', is_set: true },
      { key: 'OPENAI_BASE_URL', is_set: false },
      { key: 'ANTHROPIC_API_KEY', is_set: false },
      { key: 'GROQ_API_KEY', is_set: false },
    ],
  };
}

describe('MS-LLM SOT cross-page honesty', () => {
  let settingsStore: SettingsDoc;
  let queryClient: QueryClient;

  beforeEach(() => {
    cleanup();
    vi.stubEnv('VITE_CHAOSGEN_LEGACY_ANALYZE', '1');
    settingsStore = {
      operator_name: 'lead-sre',
      llm_provider: 'ollama',
      llm_model: 'llama3.2:3b',
      developer_mode: false,
      safety: { max_services_per_suite: 3, max_affected_nodes: 3, blocked_namespaces: [] },
      ingest: { telemetry_profile: 'boutique', extra_packs: [], scope_namespace: 'default' },
      hints: { architecture: 'microservices', environment: 'kubernetes', observability: [] },
      // MODIFIED: Analyze is disabled until a configured primary Connect exists.
      connect: {
        kubernetes_profiles: [
          {
            profile_id: 'boutiq01aaaa',
            name: 'kube boutique',
            kubeconfig: 'C:/k/b',
            context: 'boutique',
            is_legacy_singleton: true,
          },
        ],
        active_kubernetes_profile_id: 'boutiq01aaaa',
      },
    };
    queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });

    vi.mocked(api.getSettings).mockImplementation(async () => ({
      settings: { ...settingsStore },
    }));
    vi.mocked(api.updateSettings).mockImplementation(async (body) => {
      settingsStore = { ...settingsStore, ...body };
      return { saved: true, settings: { ...settingsStore } };
    });
    vi.mocked(api.getSecrets).mockResolvedValue(emptySecrets());
    vi.mocked(api.getPending).mockResolvedValue({
      state: 'idle',
      count: 0,
      pending: [],
      active_infra_id: null,
    } as never);
    vi.mocked(api.getFrozenPilotStatus).mockResolvedValue({ enabled: true, live_enabled: true });
    vi.mocked(api.getLabMeshStatus).mockResolvedValue({ state: 'absent', auto_approve: false, auto_inject: false });
    vi.mocked(api.analyzeFrozenWindow).mockResolvedValue({
      analyzed: true,
      metric_series: 0,
      log_streams: 0,
      anomalies_found: 0,
      generated_experiments_count: 0,
      replaced_unapproved_count: 0,
    });
  });

  function renderAt(path: string) {
    return render(
      <QueryClientProvider client={queryClient}>
        <InfraProvider>
          <MemoryRouter initialEntries={[path]}>
            <Routes>
              <Route path="/settings" element={<SettingsPage />} />
              <Route path="/telemetry" element={<TelemetryAdvisorPage />} />
            </Routes>
          </MemoryRouter>
        </InfraProvider>
      </QueryClientProvider>
    );
  }

  it('keeps saved OpenAI settings separate from frozen live analysis', async () => {
    const user = userEvent.setup();

    // --- Settings: select OpenAI, keep a typed model, save ---
    renderAt('/settings');
    await user.click(await screen.findByRole('button', { name: 'ai' }));
    expect(await screen.findByTestId('settings-ai-rail')).toBeInTheDocument();

    const provider = (await screen.findByLabelText(/LLM Provider/i)) as HTMLSelectElement;
    await user.selectOptions(provider, 'openai');
    const model = screen.getByLabelText(/Model Slug/i) as HTMLInputElement;
    fireEvent.change(model, { target: { value: 'gpt-4o-demo' } });
    await user.click(screen.getByRole('button', { name: /SAVE CONFIGURATION/i }));

    expect(api.updateSettings).toHaveBeenCalled();
    // MODIFIED: ES2020 lib has no Array.at; last call is length-1.
    const settingsCalls = vi.mocked(api.updateSettings).mock.calls;
    const saved = settingsCalls[settingsCalls.length - 1]?.[0] as SettingsDoc;
    expect(saved.llm_provider).toBe('openai');
    expect(saved.llm_model).toBe('gpt-4o-demo');
    expect(settingsStore.llm_provider).toBe('openai');
    expect(settingsStore.llm_model).toBe('gpt-4o-demo');

    cleanup();

    const settingsWrites = vi.mocked(api.updateSettings).mock.calls.length;
    renderAt('/telemetry');
    expect(screen.queryByTestId('telemetry-active-llm')).not.toBeInTheDocument();

    const analyzeBtn = await screen.findByTestId('analyze-frozen-btn');
    await waitFor(() => expect(analyzeBtn).toBeEnabled());
    await user.click(analyzeBtn);
    await waitFor(() => expect(api.analyzeFrozenWindow).toHaveBeenCalled());
    const calls = vi.mocked(api.analyzeFrozenWindow).mock.calls;
    const [start, end] = calls[calls.length - 1];
    expect(end - start).toBe(86400);
    expect(api.analyzeTelemetry).not.toHaveBeenCalled();
    expect(api.updateSettings).toHaveBeenCalledTimes(settingsWrites);
    expect(settingsStore.llm_model).toBe('gpt-4o-demo');
  });
});
