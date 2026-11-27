import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { SettingsPage } from './SettingsPage';

vi.mock('../lib/api', () => ({
  api: {
    testSystemProfile: vi.fn(),
    putSystemPassword: vi.fn(),
    listSystemProfiles: vi.fn().mockResolvedValue({ default: 'boutique-lab', systems: [{
      id: 'client-server-plan12', status: 'ready', architecture: 'client_server', site: 'proxmox-local',
      calibration: 'provisional', units: ['frontend-host'], entry_points: [], baseline_hours: 2,
      retention_seconds: 604800, blind_spots: [] }] }),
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

  it('Connect holds the execution profile; Profile and Telemetry tabs are gone', async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: 'connect' }));
    expect(await screen.findByLabelText(/Execution profile/i)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'profile' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'telemetry' })).toBeNull();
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

  it('Bare Metal profile carries a telemetry form that saves with the profile', async () => {
    const user = userEvent.setup();
    vi.mocked(api.updateSettings).mockResolvedValue({ settings: {} } as any);
    renderPage();
    await user.click(await screen.findByRole('button', { name: 'connect' }));
    await user.click(await screen.findByTestId('connect-tab-bare_metal'));
    await user.click(await screen.findByTestId('host-add-profile'));
    const card = screen.getByTestId('host-profiles').querySelector('[data-testid^=host-telemetry-]') as HTMLElement;
    const id = card.dataset.testid!.replace('host-telemetry-', '');
    await user.click(screen.getByLabelText(`Use for live evidence analysis ${id}`));
    await user.click(screen.getByRole('button', { name: 'Add unit' }));
    await user.type(screen.getByLabelText('Unit name 0'), 'backend-jvm');
    await user.selectOptions(screen.getByLabelText('Unit metrics 0'), 'jvm_actuator');
    await user.type(screen.getByLabelText('Unit job 0'), 'petclinic');
    await user.type(screen.getByLabelText('Unit instance 0'), '10.50.1.231:9001');
    fireEvent.change(screen.getByLabelText(`Prometheus URL ${id}`), { target: { value: 'http://127.0.0.1:19090' } });
    await user.click(screen.getByRole('button', { name: /save configuration/i }));
    const calls = vi.mocked(api.updateSettings).mock.calls;
    const saved = calls[calls.length - 1][0] as any;
    const host = saved.connect.host_profiles.find((p: any) => p.profile_id === id);
    expect(host.prometheus_url).toBe('http://127.0.0.1:19090');
    expect(host.telemetry).toMatchObject({ enabled: true,
      units: [{ name: 'backend-jvm', resources: 'jvm_actuator', job: 'petclinic', instance: '10.50.1.231:9001' }] });
  });

  it('a saved, ready telemetry profile can be tested against Prometheus', async () => {
    const user = userEvent.setup();
    vi.mocked(api.getSettings).mockResolvedValue({ settings: { connect: { host_profiles: [{
      profile_id: 'client-server-plan12', name: 'plan12', environment: 'bare_metal', hostname: '', user: '', key_path: '',
      telemetry: { enabled: true, units: [] } }] } } } as any);
    vi.mocked(api.testSystemProfile).mockResolvedValue({ ok: false, targets: [
      { kind: 'unit', name: 'frontend-host', status: 'up' }, { kind: 'unit', name: 'backend-jvm', status: 'not_found' }] });
    renderPage();
    await user.click(await screen.findByRole('button', { name: 'connect' }));
    await user.click(await screen.findByTestId('connect-tab-bare_metal'));
    await user.click(await screen.findByTestId('host-telemetry-test-client-server-plan12'));
    expect(await screen.findByTestId('host-telemetry-test-result-client-server-plan12'))
      .toHaveTextContent('frontend-host: up · backend-jvm: not found');
    expect(api.testSystemProfile).toHaveBeenCalledWith('client-server-plan12');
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

  it('Connect execution profile selector updates active_kubernetes_profile_id on Save', async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: 'connect' }));
    const primary = (await screen.findByLabelText(/Execution profile/i)) as HTMLSelectElement;
    expect(primary.value).toBe('connect-kubernetes:boutique');
    await user.selectOptions(primary, 'connect-kubernetes:hotel');
    await user.click(screen.getByRole('button', { name: /SAVE CONFIGURATION/i }));
    const payload = vi.mocked(api.updateSettings).mock.calls[0][0] as Record<string, any>;
    expect(payload.connect?.active_kubernetes_profile_id).toBe('hotel');
  });

  it('each Kubernetes profile saves its own Prometheus URL; the old global one is only a placeholder', async () => {
    vi.mocked(api.getSettings).mockResolvedValue({ settings: { ...twoK8s,
      hints: { observability: [{ tool: 'prometheus', url: 'http://old-global:9090' }] } } });
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: 'connect' }));
    const hotel = (await screen.findByLabelText('Prometheus URL hotel')) as HTMLInputElement;
    expect(hotel.placeholder).toBe('http://old-global:9090');
    fireEvent.change(hotel, { target: { value: 'http://hotel-prom:9090' } });
    await user.click(screen.getByRole('button', { name: /SAVE CONFIGURATION/i }));
    const payload = vi.mocked(api.updateSettings).mock.calls[0][0] as Record<string, any>;
    const rows = Object.fromEntries(payload.connect.kubernetes_profiles.map((p: any) => [p.profile_id, p]));
    expect(rows.hotel.prometheus_url).toBe('http://hotel-prom:9090');
    expect(rows.boutique.prometheus_url || '').toBe('');
  });

  it('a school Kubernetes profile takes the gateway login and namespace units; the password is write-only', async () => {
    vi.mocked(api.putSystemPassword).mockResolvedValue({ saved: true });
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: 'connect' }));
    fireEvent.change(await screen.findByLabelText('Prometheus URL hotel'), { target: { value: 'https://127.0.0.1:19443' } });
    fireEvent.change(screen.getByLabelText('Prometheus username hotel'), { target: { value: 'aio-query' } });
    fireEvent.change(screen.getByLabelText('Prometheus TLS server name hotel'), { target: { value: 'prometheus-query.lab-obs-monolith.svc' } });
    fireEvent.change(screen.getByLabelText('Prometheus password hotel'), { target: { value: 's3cret' } });
    await user.click(screen.getByTestId('profile-password-save-hotel'));
    expect(api.putSystemPassword).toHaveBeenCalledWith('hotel', 's3cret');
    expect(await screen.findByTestId('profile-password-note-hotel')).toHaveTextContent('Password saved.');
    expect((screen.getByLabelText('Prometheus password hotel') as HTMLInputElement).value).toBe('');
    await user.click(screen.getByLabelText('Use for live evidence analysis hotel'));
    const card = screen.getByTestId('host-telemetry-hotel');
    await user.click(within(card).getByRole('button', { name: 'Add unit' }));
    fireEvent.change(within(card).getByLabelText('Unit name 0'), { target: { value: 'petclinic' } });
    fireEvent.change(within(card).getByLabelText('Unit namespace 0'), { target: { value: 'lab-monolith' } });
    fireEvent.change(within(card).getByLabelText('Unit job 0'), { target: { value: 'app' } });
    await user.click(screen.getByRole('button', { name: /SAVE CONFIGURATION/i }));
    const payload = vi.mocked(api.updateSettings).mock.calls[0][0] as Record<string, any>;
    const hotel = payload.connect.kubernetes_profiles.find((p: any) => p.profile_id === 'hotel');
    expect(hotel).toMatchObject({ prometheus_url: 'https://127.0.0.1:19443', prometheus_username: 'aio-query',
      prometheus_tls_server_name: 'prometheus-query.lab-obs-monolith.svc' });
    expect(hotel.telemetry.units).toEqual([expect.objectContaining({ name: 'petclinic', namespace: 'lab-monolith',
      job: 'app', resources: 'jvm_actuator' })]);
    expect(JSON.stringify(payload)).not.toContain('s3cret');
  });

  it('a Kubernetes profile behind two SSH hops saves its jump hosts in order', async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: 'connect' }));
    await user.click(await screen.findByLabelText('SSH tunnel hotel'));
    fireEvent.change(screen.getByLabelText('Bastion host hotel'), { target: { value: '10.8.102.53' } });
    fireEvent.change(screen.getByLabelText('Jump hosts hotel'), { target: { value: 'student@gateway.school:22, admin@10.8.102.10' } });
    await user.click(screen.getByRole('button', { name: /SAVE CONFIGURATION/i }));
    const payload = vi.mocked(api.updateSettings).mock.calls[0][0] as Record<string, any>;
    const hotel = payload.connect.kubernetes_profiles.find((p: any) => p.profile_id === 'hotel');
    expect(hotel.ssh_bastion).toMatchObject({ enabled: true, host: '10.8.102.53',
      jump_hosts: ['student@gateway.school:22', 'admin@10.8.102.10'] });
  });


});
