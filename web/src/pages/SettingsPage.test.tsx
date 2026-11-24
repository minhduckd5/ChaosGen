import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { SettingsPage } from './SettingsPage';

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
    testConnectHost: vi.fn(),
  },
  getStoredOperator: () => 'operator',
  getStoredGatewaySecret: () => '',
  setStoredOperator: vi.fn(),
  setStoredGatewaySecret: vi.fn(),
}));

import { api } from '../lib/api';

const prior = {
  operator_name: 'lead-sre',
  developer_mode: false,
  llm_provider: 'ollama',
  llm_model: 'qwen',
  safety: { max_services_per_suite: 3, max_affected_nodes: 3, blocked_namespaces: ['kube-system'] },
  ingest: { telemetry_profile: 'boutique', extra_packs: [], scope_namespace: 'default' },
  hints: { architecture: 'microservices', environment: 'kubernetes', observability: [] },
};

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <SettingsPage />
    </QueryClientProvider>
  );
}

describe('SettingsPage MS-A PUT regression', () => {
  beforeEach(() => {
    vi.mocked(api.getSettings).mockResolvedValue({ settings: prior });
    vi.mocked(api.updateSettings).mockResolvedValue({ saved: true, settings: prior });
    vi.mocked(api.getSecrets).mockResolvedValue({
      secrets: [
        { key: 'OLLAMA_URL', is_set: false },
        { key: 'OPENAI_API_KEY', is_set: false },
        { key: 'OPENAI_BASE_URL', is_set: false },
        { key: 'ANTHROPIC_API_KEY', is_set: false },
        { key: 'GROQ_API_KEY', is_set: false },
      ],
    });
  });

  it('Save still PUTs pre-rebuild fields and sweep control remains', async () => {
    const user = userEvent.setup();
    renderPage();

    await user.click(await screen.findByRole('button', { name: 'policy' }));
    const nodes = await screen.findByLabelText(/Max Affected Nodes/i);
    fireEvent.change(nodes, { target: { value: '4' } });
    await user.click(screen.getByRole('button', { name: /SAVE CONFIGURATION/i }));

    expect(api.updateSettings).toHaveBeenCalledTimes(1);
    const payload = vi.mocked(api.updateSettings).mock.calls[0][0] as Record<string, any>;
    expect(payload.operator_name).toBe('lead-sre');
    expect(payload.llm_provider).toBe('ollama');
    expect(payload.llm_model).toBe('qwen');
    expect(payload.developer_mode).toBe(false);
    expect(payload.safety.max_services_per_suite).toBe(3);
    expect(payload.safety.max_affected_nodes).toBe(4);
    expect(payload.safety.blocked_namespaces).toEqual(['kube-system']);

    await user.click(screen.getByRole('button', { name: 'maintenance' }));
    expect(screen.getByRole('button', { name: /Trigger Sweep/i })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'notifications' }));
    expect(screen.getByTestId('notifications-placeholder')).toHaveTextContent('Coming soon');
    expect(screen.getByTestId('notifications-placeholder').querySelector('input')).toBeNull();
  });

  it('saves profile-scoped application roles and rejects malformed role maps', async () => {
    // MODIFIED: operator role classification is editable through Settings.
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: 'policy' }));
    const roles = screen.getByLabelText('Workload roles for chaos targets');
    fireEvent.change(roles, { target: { value: '{bad json' } });
    await user.click(screen.getByRole('button', { name: /SAVE CONFIGURATION/i }));
    expect(api.updateSettings).not.toHaveBeenCalled();

    fireEvent.change(roles, { target: { value: JSON.stringify({
      'connect-kubernetes:profile-a|default/cartservice': 'application',
      'connect-kubernetes:profile-a|default/loadgenerator': 'traffic_source',
    }) } });
    await user.click(screen.getByRole('button', { name: /SAVE CONFIGURATION/i }));
    expect(api.updateSettings).toHaveBeenCalledTimes(1);
    const payload = vi.mocked(api.updateSettings).mock.calls[0][0] as Record<string, any>;
    expect(payload.safety.target_roles['connect-kubernetes:profile-a|default/cartservice']).toBe('application');
    expect(payload.safety.target_roles['connect-kubernetes:profile-a|default/loadgenerator']).toBe('traffic_source');
  });

  it('saves batch limits from the Batches section', async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: 'batches' }));
    const parallel = await screen.findByLabelText('Faults per parallel stage');
    expect(parallel).toHaveValue(3);
    fireEvent.change(parallel, { target: { value: '5' } });
    fireEvent.change(screen.getByLabelText('Largest memory stress (MiB)'), { target: { value: '1024' } });
    expect(screen.getByLabelText('Largest network latency (ms)')).toHaveValue(5000);
    fireEvent.change(screen.getByLabelText('Largest packet loss (%)'), { target: { value: '20' } });
    fireEvent.change(screen.getByLabelText('Largest CPU stress (%)'), { target: { value: '60' } });
    expect(screen.getByText(/Fixed: the orchestrator waits at most/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /SAVE CONFIGURATION/i }));
    const payload = vi.mocked(api.updateSettings).mock.calls[0][0] as Record<string, any>;
    expect(payload.batch).toMatchObject({ max_parallel_faults: 5, max_memory_mib: 1024, max_loss_percent: 20, max_cpu_percent: 60 });
    expect(payload.safety.max_affected_nodes).toBeDefined(); // other sections are still sent
  });

  it('saves the inject backend from the Policy section', async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: 'policy' }));
    const backend = await screen.findByLabelText('Inject backend');
    await user.selectOptions(backend, 'delete_pod');
    await user.selectOptions(backend, 'chaosmesh');
    await user.click(screen.getByRole('button', { name: /SAVE CONFIGURATION/i }));
    const payload = vi.mocked(api.updateSettings).mock.calls[0][0] as Record<string, any>;
    expect(payload.inject.chaos_backend).toBe('chaosmesh');
  });

  it('Connect per-profile Test activates, Saves, then probes', async () => {
    const user = userEvent.setup();
    vi.mocked(api.testConnectDocker).mockResolvedValue({
      ok: false,
      target: 'saved-docker-host',
      message: 'unreachable',
    });
    renderPage();

    await user.click(await screen.findByRole('button', { name: 'connect' }));
    expect(screen.getByTestId('connect-forms')).toHaveTextContent(/named profiles/i);
    expect(screen.getByTestId('connect-forms')).toHaveTextContent(/G2=A/i);
    expect(screen.queryByLabelText(/bastion/i)).toBeNull();

    await user.click(screen.getByRole('button', { name: /^Add profile$/i }));
    expect(screen.getByRole('button', { name: /^Test$/i })).toBeEnabled();
    expect(screen.getByRole('button', { name: /^Remove$/i })).toBeEnabled();

    await user.click(screen.getByTestId('connect-tab-docker'));
    await user.click(screen.getByRole('button', { name: /^Add profile$/i }));
    await user.click(screen.getByRole('button', { name: /^Test$/i }));

    expect(api.updateSettings).toHaveBeenCalled();
    expect(api.testConnectDocker).toHaveBeenCalledTimes(1);
    expect(await screen.findByTestId('connect-probe-result')).toHaveTextContent(/unreachable/i);
  });

  it('Remove deletes the last Connect profile without resurrecting', async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: 'connect' }));
    await user.click(screen.getByRole('button', { name: /^Add profile$/i }));
    expect(screen.getByTestId('kubernetes-profiles').querySelectorAll('[data-testid^=k8s-profile-]').length).toBe(1);
    await user.click(screen.getByRole('button', { name: /^Remove$/i }));
    expect(screen.getByTestId('kubernetes-profiles').querySelectorAll('[data-testid^=k8s-profile-]').length).toBe(0);
  });
});

describe('SettingsPage MS-G4 serverless honesty', () => {
  beforeEach(() => {
    vi.mocked(api.getSettings).mockResolvedValue({ settings: prior });
    vi.mocked(api.updateSettings).mockResolvedValue({ saved: true, settings: prior });
    vi.mocked(api.getSecrets).mockResolvedValue({ secrets: [] });
  });

  it('Lab Profile uses Primary Connect; Environment dropdown removed', async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: 'profile' }));
    expect(await screen.findByLabelText(/Execution profile/i)).toBeInTheDocument();
    expect(screen.queryByLabelText(/^Environment$/i)).toBeNull();
  });

  it('Bare Metal and Broker expose Add profile', async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: 'connect' }));
    await user.click(await screen.findByTestId('connect-tab-bare_metal'));
    expect(await screen.findByTestId('host-add-profile')).toBeInTheDocument();
    await user.click(screen.getByTestId('host-add-profile'));
    expect(
      screen.getByTestId('host-profiles').querySelectorAll('[data-testid^=host-profile-]').length
    ).toBeGreaterThan(0);
    await user.click(await screen.findByTestId('connect-tab-broker'));
    expect(screen.getByRole('button', { name: /^Add profile$/i })).toBeInTheDocument();
  });

  it('Connect Serverless tab is Coming soon (MS-G4)', async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: 'connect' }));
    await user.click(await screen.findByTestId('connect-tab-serverless'));
    expect(await screen.findByTestId('connect-serverless-coming-soon')).toHaveTextContent(
      /Coming soon/i
    );
  });

  it('Connect profile Architecture options exclude serverless', async () => {
    const user = userEvent.setup();
    vi.mocked(api.getSettings).mockResolvedValue({
      settings: {
        ...prior,
        connect: {
          kubernetes_profiles: [
            {
              profile_id: 'k8s1',
              name: 'kube a',
              kubeconfig: 'C:/k',
              context: 'ctx',
              architecture: 'microservices',
            },
          ],
          active_kubernetes_profile_id: 'k8s1',
        },
      },
    });
    renderPage();
    await user.click(await screen.findByRole('button', { name: 'connect' }));
    const archSelect = await screen.findByLabelText(/Architecture k8s1/i);
    const values = Array.from(archSelect.querySelectorAll('option')).map((o) => o.value);
    expect(values).not.toContain('serverless');
  });
});

describe('SettingsPage MS-LLM AI rail', () => {
  beforeEach(() => {
    vi.mocked(api.getSettings).mockResolvedValue({
      settings: { ...prior, llm_provider: 'openai', llm_model: 'gpt-4o' },
    });
    vi.mocked(api.updateSettings).mockResolvedValue({ saved: true, settings: prior });
    vi.mocked(api.getSecrets).mockResolvedValue({
      secrets: [
        { key: 'OLLAMA_URL', is_set: true, value: 'http://127.0.0.1:11434' },
        { key: 'OPENAI_API_KEY', is_set: true },
        { key: 'OPENAI_BASE_URL', is_set: false },
        { key: 'ANTHROPIC_API_KEY', is_set: false },
        { key: 'GROQ_API_KEY', is_set: false },
      ],
    });
  });

  it('shows three AI sections and no DeepSeek option', async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: 'ai' }));
    expect(await screen.findByTestId('settings-ai-rail')).toBeInTheDocument();
    expect(screen.getByText(/Local Ollama/i)).toBeInTheDocument();
    expect(screen.getByText(/Cloud LLM Providers/i)).toBeInTheDocument();
    expect(screen.getByText(/Active AI Advisor/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Test connection/i })).toBeInTheDocument();
    const select = screen.getByLabelText(/LLM Provider/i) as HTMLSelectElement;
    const opts = Array.from(select.options).map((o) => o.value);
    expect(opts).toEqual(['ollama', 'openai', 'anthropic', 'groq']);
    expect(opts).not.toContain('deepseek');
    expect(screen.queryByText(/DeepSeek/i)).toBeNull();
  });

  it('changing provider does not clear typed model — only placeholder hint changes', async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: 'ai' }));
    const model = (await screen.findByLabelText(/Model Slug/i)) as HTMLInputElement;
    fireEvent.change(model, { target: { value: 'my-custom-claude-model' } });
    expect(model.value).toBe('my-custom-claude-model');

    const provider = screen.getByLabelText(/LLM Provider/i) as HTMLSelectElement;
    await user.selectOptions(provider, 'groq');
    expect(model.value).toBe('my-custom-claude-model');
    expect(model.placeholder.toLowerCase()).toMatch(/llama3-8b|groq/i);

    await user.selectOptions(provider, 'anthropic');
    expect(model.value).toBe('my-custom-claude-model');
    expect(model.placeholder.toLowerCase()).toMatch(/claude|haiku/i);
  });
});

describe('SettingsPage MS-Lab-Profile telemetry SOT', () => {
  beforeEach(() => {
    vi.mocked(api.getSettings).mockResolvedValue({
      settings: {
        ...prior,
        hints: {
          architecture: 'microservices',
          environment: 'kubernetes',
          observability: [{ tool: 'prometheus', url: 'http://prom:9090', auth: { auth_type: 'none' } }],
        },
      },
    });
    vi.mocked(api.updateSettings).mockResolvedValue({ saved: true, settings: prior });
    vi.mocked(api.getSecrets).mockResolvedValue({ secrets: [] });
    vi.mocked(api.checkTelemetry).mockResolvedValue({
      prometheus: { connected: true },
      loki: { connected: false },
    } as any);
  });

  it('Lab profile heading replaces Architecture profile', async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: 'profile' }));
    expect(await screen.findByTestId('settings-lab-profile')).toBeInTheDocument();
    expect(screen.getByText(/Lab profile/i)).toBeInTheDocument();
    expect(screen.queryByText(/Architecture profile/i)).toBeNull();
  });

  it('PROFILE can edit Prometheus URL and Save includes hints.observability', async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: 'profile' }));
    const prom = (await screen.findByLabelText(/Prometheus URL/i)) as HTMLInputElement;
    fireEvent.change(prom, { target: { value: 'http://lab-prom:9090' } });
    await user.click(screen.getByRole('button', { name: /SAVE CONFIGURATION/i }));
    expect(api.updateSettings).toHaveBeenCalledTimes(1);
    const payload = vi.mocked(api.updateSettings).mock.calls[0][0] as Record<string, any>;
    const obs = payload.hints?.observability || [];
    const hit = obs.find((h: any) => String(h?.tool || '').toLowerCase() === 'prometheus');
    expect(hit?.url).toBe('http://lab-prom:9090');
  });

  it('TELEMETRY rail has no editable Prom/Loki inputs', async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: 'telemetry' }));
    const rail = await screen.findByTestId('settings-telemetry-rail');
    expect(rail.querySelector('input')).toBeNull();
    expect(rail.querySelector('select')).toBeNull();
    expect(screen.queryByRole('button', { name: /Test telemetry/i })).toBeNull();
  });

  it('TELEMETRY Edit in Profile switches rail to profile', async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: 'telemetry' }));
    await user.click(await screen.findByRole('button', { name: /Edit in Profile/i }));
    expect(await screen.findByTestId('settings-lab-profile')).toBeInTheDocument();
    expect(screen.getByLabelText(/Prometheus URL/i)).toBeInTheDocument();
  });
});

describe('SettingsPage MS-Lab-Profile active Connect', () => {
  const twoK8s = {
    ...prior,
    connect: {
      kubernetes_profiles: [
        {
          profile_id: 'boutique',
          name: 'kube boutique',
          is_legacy_singleton: true,
          kubeconfig: 'C:/k/b',
          context: 'boutique',
          default_namespace: 'default',
        },
        {
          profile_id: 'hotel',
          name: 'kube hotel',
          is_legacy_singleton: false,
          kubeconfig: 'C:/k/h',
          context: 'hotel',
          default_namespace: 'hotel',
        },
      ],
      active_kubernetes_profile_id: 'boutique',
      kubernetes: {
        kubeconfig: 'C:/k/b',
        context: 'boutique',
        default_namespace: 'default',
      },
    },
  };

  beforeEach(() => {
    vi.mocked(api.getSettings).mockResolvedValue({ settings: twoK8s });
    vi.mocked(api.updateSettings).mockResolvedValue({ saved: true, settings: twoK8s });
    vi.mocked(api.getSecrets).mockResolvedValue({ secrets: [] });
  });

  it('PROFILE Active kubernetes selector updates active_kubernetes_profile_id on Save', async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: 'profile' }));
    const primary = (await screen.findByLabelText(/Execution profile/i)) as HTMLSelectElement;
    expect(primary.value).toBe('connect-kubernetes:boutique');
    await user.selectOptions(primary, 'connect-kubernetes:hotel');
    await user.click(screen.getByRole('button', { name: /SAVE CONFIGURATION/i }));
    const payload = vi.mocked(api.updateSettings).mock.calls[0][0] as Record<string, any>;
    expect(payload.connect?.active_kubernetes_profile_id).toBe('hotel');
  });

  it('PROFILE does not render kubeconfig inputs', async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: 'profile' }));
    const lab = await screen.findByTestId('settings-lab-profile');
    expect(lab.querySelector('input[value="C:/k/b"]')).toBeNull();
    expect(screen.queryByLabelText(/^Kubeconfig$/i)).toBeNull();
  });

  it('Manage Connect profiles switches to CONNECT with full editors', async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: 'profile' }));
    await user.click(await screen.findByRole('button', { name: /Manage Connect profiles/i }));
    expect(await screen.findByTestId('connect-forms')).toBeInTheDocument();
    // MODIFIED: CONNECT editors label the file as "Kubeconfig path", not a bare "Kubeconfig".
    expect(screen.getAllByLabelText(/^Kubeconfig path$/i).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByRole('button', { name: /Add profile/i }).length).toBeGreaterThanOrEqual(1);
  });
});
