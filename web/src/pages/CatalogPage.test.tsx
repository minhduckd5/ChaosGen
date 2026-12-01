import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
const user_click = (element: Element) => userEvent.setup().click(element);
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { CatalogPage } from './CatalogPage';

vi.mock('../lib/api', () => ({
  api: {
    getCatalog: vi.fn(),
    queueCatalog: vi.fn(),
    listBatchTemplates: vi.fn(),
    deleteBatchTemplate: vi.fn(),
    getSettings: vi.fn(),
    getTargetInventory: vi.fn(),
    setUpTarget: vi.fn(),
    listScenarioTemplates: vi.fn(),
    deleteScenarioTemplate: vi.fn(),
  },
}));

import { api } from '../lib/api';
import { loadDraft } from '../lib/runDraft';

beforeEach(() => {
  sessionStorage.clear();
  vi.mocked(api.listBatchTemplates).mockResolvedValue({ count: 0, templates: [] });
  vi.mocked(api.listScenarioTemplates).mockResolvedValue({ count: 0, templates: [] });
});

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <CatalogPage />
    </QueryClientProvider>
  );
}

describe('CatalogPage filter/sort', () => {
  beforeEach(() => {
    vi.mocked(api.getSettings).mockResolvedValue({ settings: {} } as any);
    vi.mocked(api.getCatalog).mockResolvedValue({
      count: 2,
      scenarios: [
        {
          name: 'zeta-kill',
          description: 'z',
          architecture: 'microservices',
          fault_type: 'process_kill',
          tags: ['k8s'],
          source: 'builtin',
        },
        {
          name: 'alpha-latency',
          description: 'a',
          architecture: 'monolith',
          fault_type: 'network_latency',
          tags: ['docker'],
          source: 'builtin',
        },
      ],
    });
  });

  it('filters by fault and sorts by name', async () => {
    const user = userEvent.setup();
    renderPage();
    expect(await screen.findByText('zeta-kill')).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText(/Filter fault type/i), 'network_latency');
    expect(screen.queryByText('zeta-kill')).toBeNull();
    expect(screen.getByText('alpha-latency')).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText(/Filter fault type/i), 'all');
    await user.selectOptions(screen.getByLabelText(/Sort catalog/i), 'name');
    const cards = screen.getAllByRole('heading', { level: 3 });
    expect(cards[0]).toHaveTextContent('alpha-latency');
    expect(cards[1]).toHaveTextContent('zeta-kill');
  });
});

describe('CatalogPage configuration', () => {
  const profile = (id: string) => ({ profile_id: id, profile_name: id, kubeconfig: '/fake', context: id });
  beforeEach(() => {
    vi.mocked(api.queueCatalog).mockReset().mockResolvedValue({ queued: true, name: 'x' });
    vi.mocked(api.getTargetInventory).mockReset().mockResolvedValue({
      profile: 'connect-kubernetes:aaaa', default_namespace: 'default', scope: 'cluster',
      namespaces: {
        default: [{ name: 'cartservice', role: 'application', blocked: false, has_check: true, has_abort: true },
          { name: 'loadgenerator', role: 'traffic_source', blocked: true, has_check: false, has_abort: false }],
        shop: [{ name: 'orders', role: null, blocked: false, has_check: false, has_abort: false }],
      },
    });
    vi.mocked(api.getSettings).mockResolvedValue({ settings: { hints: { environment: 'kubernetes' }, connect: {
      kubernetes_profiles: [profile('aaaa'), profile('bbbb')], active_kubernetes_profile_id: 'aaaa',
    } } } as any);
    vi.mocked(api.getCatalog).mockResolvedValue({ count: 1, scenarios: [{
      name: 'latency', description: 'd', architecture: 'microservices', fault_type: 'network_latency', tags: [], source: 'builtin',
      defaults: { name: 'latency', description: 'd', duration: '30s', params: { latency: '100ms' } },
    }] });
  });

  it('loads targets on one click and adds the configured script to the Run draft without queueing', async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByRole('option', { name: /aaaa.*execution profile/ });
    expect(api.getTargetInventory).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: /Refresh namespaces and services/ }));
    expect(await screen.findByRole('option', { name: /loadgenerator/ })).toBeDisabled();
    expect(api.getTargetInventory).toHaveBeenCalledWith('connect-kubernetes:aaaa');
    const stage = screen.getByRole('button', { name: /Add to run/ });
    await user.selectOptions(screen.getByLabelText(/^Namespace/), 'shop');
    await user.selectOptions(screen.getByLabelText(/^Target Service/), 'orders');
    expect(screen.getByText(/Approval stays locked/)).toBeInTheDocument();
    await user.click(screen.getByText('Configure script'));
    const latency = screen.getByLabelText('Latency');
    await user.clear(latency);
    await user.type(latency, '250ms');
    await user.click(stage);
    expect(api.queueCatalog).not.toHaveBeenCalled();
    const step = loadDraft().stages[0].steps[0];
    expect([step.target, step.namespace, step.fault, step.latency, step.duration]).toEqual(['orders', 'shop', 'network_latency', '250ms', '30s']);
  });

  it('sets the role and success check without an extra cluster read', async () => {
    vi.mocked(api.setUpTarget).mockResolvedValue({ saved: true, role: 'application', has_check: true, has_abort: true });
    const user = userEvent.setup();
    renderPage();
    await screen.findByRole('option', { name: /aaaa/ });
    await user.click(screen.getByRole('button', { name: /Refresh namespaces/ }));
    await screen.findByRole('option', { name: /loadgenerator/ });
    await user.selectOptions(screen.getByLabelText(/^Namespace/), 'shop');
    await user.selectOptions(screen.getByLabelText(/^Target Service/), 'orders');
    await user.click(screen.getByText(/Set up target/));
    const save = screen.getByRole('button', { name: 'Save target setup' });
    expect(save).toBeDisabled();
    await user.selectOptions(screen.getByLabelText(/^Role/), 'application');
    await user.click(save);
    expect(await screen.findByText('Role, success check and automatic abort set')).toBeInTheDocument();
    expect(api.setUpTarget).toHaveBeenCalledWith({
      profile: 'connect-kubernetes:aaaa', namespace: 'shop', name: 'orders', role: 'application', min_ready: 1, within_seconds: 60,
    });
    expect(api.getTargetInventory).toHaveBeenCalledTimes(1);
  });

  it('appends each added script as a new stage and refuses faults the builder lacks', async () => {
    vi.mocked(api.getCatalog).mockResolvedValue({ count: 2, scenarios: [
      { name: 'latency', description: 'd', architecture: 'microservices', fault_type: 'network_latency', tags: [], source: 'builtin',
        defaults: { name: 'latency', description: 'd', duration: '30s', params: { latency: '100ms' } } },
      { name: 'node', description: 'n', architecture: 'microservices', fault_type: 'node_failure', tags: [], source: 'builtin',
        defaults: { name: 'node', description: 'n', duration: '30s', params: {} } }] });
    const user = userEvent.setup();
    renderPage();
    const [latency, node] = await screen.findAllByRole('button', { name: /Add to run/ });
    expect(node).toBeDisabled();
    expect(screen.getByText(/no node_failure fault yet/)).toBeInTheDocument();
    await user.click(latency);
    await user.click(latency);
    expect(loadDraft().stages).toHaveLength(2);
  });

  it('loads a saved batch into the Run draft, asking before it replaces one', async () => {
    vi.mocked(api.listBatchTemplates).mockResolvedValue({ count: 1, templates: [{ name: 'chain', saved_by: 'op', saved_at: 't',
      checked_content_id: 'a'.repeat(64), batch: { name: 'chain', gap_seconds: 45, stages: [
        { steps: [{ name: 'a', target: { name: 'cart', namespace: 'shop' }, faults: [{ fault_type: 'packet_loss', duration: '20s', loss_percentage: 30 }] }] }] } }] });
    const onAdded = vi.fn();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><CatalogPage onAdded={onAdded} /></QueryClientProvider>);
    await user_click(await screen.findByRole('button', { name: 'Load into run' }));
    const draft = loadDraft();
    expect([draft.name, draft.gap, draft.stages[0].steps[0].fault, draft.stages[0].steps[0].loss]).toEqual(['chain', 45, 'packet_loss', '30']);
    expect(onAdded).toHaveBeenCalledOnce();
    await user_click(screen.getByRole('button', { name: 'Load into run' }));
    expect(await screen.findByRole('alertdialog')).toHaveTextContent('already has a draft');
  });

  it('keeps typed targets when the inventory fails', async () => {
    vi.mocked(api.getTargetInventory).mockRejectedValue(new Error('unreachable'));
    const user = userEvent.setup();
    renderPage();
    await screen.findByRole('option', { name: /aaaa/ });
    await user.click(screen.getByRole('button', { name: /Refresh namespaces/ }));
    expect(await screen.findByText(/Typed targets are not verified/)).toBeInTheDocument();
    expect(screen.getByLabelText(/^Target Service/)).toHaveAttribute('type', 'text');
  });
});

describe('CatalogPage: one catalog of single faults and batches', () => {
  beforeEach(() => {
    vi.mocked(api.getSettings).mockResolvedValue({ settings: {} } as any);
    vi.mocked(api.getCatalog).mockResolvedValue({ count: 1, scenarios: [{
      name: 'Memory pressure', description: 'oom', architecture: 'microservices', fault_type: 'resource_exhaustion',
      tags: ['memory'], source: 'builtin', hypothesis: 'restarts within 60 s',
      defaults: { name: 'memory-oom', description: 'm', duration: '45s', params: { memory_bytes: '512Mi' }, builder_fault: 'memory_stress' } }] });
    vi.mocked(api.listBatchTemplates).mockResolvedValue({ count: 1, templates: [{ name: 'shop-chain', saved_by: 'op', saved_at: 't',
      checked_content_id: 'a'.repeat(64), architecture: 'monolith', tags: ['autoscaling'], hypothesis: 'checkout survives',
      batch: { name: 'shop-chain', stages: [{ steps: [
        { name: 'a', target: { name: 'cart' }, faults: [{ fault_type: 'process_kill', duration: '30s' }] },
        { name: 'b', target: { name: 'email' }, faults: [{ fault_type: 'network_latency', duration: '60s' }] }] }] } }] });
  });

  it('shows saved batches as catalog cards that the same filters and search apply to', async () => {
    const user = userEvent.setup();
    renderPage();
    const card = await screen.findByTestId('batch-template-shop-chain');
    expect(card).toHaveTextContent('batch · 1 stage');
    const stage = within(card).getByTestId('template-stage-1');
    expect(stage).toHaveTextContent('starts · 2 together');
    expect(within(stage).getAllByRole('listitem').map(li => li.textContent)).toEqual(['Pod killoncart30s', 'Network latencyonemail60s']);
    expect(card).toHaveTextContent('Expect: checkout survives');
    expect(screen.getByText('restarts within 60 s').parentElement).toHaveTextContent('Expect: restarts within 60 s');
    await user.selectOptions(screen.getByLabelText('Filter kind'), 'batch');
    expect(screen.queryByText('Memory pressure')).toBeNull();
    await user.selectOptions(screen.getByLabelText('Filter kind'), 'all');
    await user.selectOptions(screen.getByLabelText(/Filter fault type/), 'network_latency');  // a fault inside the batch
    expect(screen.getByTestId('batch-template-shop-chain')).toBeInTheDocument();
    expect(screen.queryByText('Memory pressure')).toBeNull();
    await user.selectOptions(screen.getByLabelText(/Filter fault type/), 'all');
    await user.type(screen.getByPlaceholderText(/Search/), 'autoscal');
    expect(screen.getByTestId('batch-template-shop-chain')).toBeInTheDocument();
    expect(screen.queryByText('Memory pressure')).toBeNull();
  });

  it('adds a memory template to the run as memory stress with its size, not CPU stress', async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: /Add to run/ }));
    const step = loadDraft().stages[0].steps[0];
    expect([step.fault, step.memory, step.duration]).toEqual(['memory_stress', '512Mi', '45s']);
  });

  it('loads a batch with its filing, so saving it again keeps the architecture and tags', async () => {
    renderPage();
    await user_click(await screen.findByRole('button', { name: 'Load into run' }));
    expect(loadDraft().filing).toEqual({ architecture: 'monolith', tags: ['autoscaling'], hypothesis: 'checkout survives' });
  });
});

describe('CatalogPage with a host profile', () => {
  beforeEach(() => {
    vi.mocked(api.getTargetInventory).mockReset();
    vi.mocked(api.getSettings).mockResolvedValue({ settings: { connect: { host_profiles: [{ profile_id: 'p12', name: 'plan12',
      hostname: '10.50.1.230', telemetry: { max_fault_seconds: 120, units: [
        { name: 'backend-jvm', role: 'target', ssh_host: '10.50.1.231', service: 'petclinic.service', allowed_faults: ['latency', 'kill'] },
        { name: 'observer', role: 'protected', ssh_host: '10.50.1.232', service: 'prometheus.service', allowed_faults: [] }] } }] } } } as any);
    vi.mocked(api.getCatalog).mockResolvedValue({ count: 2, scenarios: [
      { name: 'latency', description: 'd', architecture: 'microservices', fault_type: 'network_latency', tags: [], source: 'builtin',
        defaults: { name: 'latency', description: 'd', duration: '30s', params: { latency: '150ms' } } },
      { name: 'corrupt', description: 'd', architecture: 'microservices', fault_type: 'packet_corrupt', tags: [], source: 'builtin',
        defaults: { name: 'corrupt', description: 'd', duration: '30s', params: { corrupt_percentage: 10 } } }] });
  });

  it('fills the host profile Run builder draft from a template on an allowed unit, without reading a cluster', async () => {
    const user = userEvent.setup();
    const onAdded = vi.fn();
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <CatalogPage onAdded={onAdded} /></QueryClientProvider>);
    expect(await screen.findByRole('option', { name: /plan12 · Bare Metal/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Refresh namespaces and services/ })).toBeDisabled();
    expect(screen.getByLabelText('corrupt unit')).toBeInTheDocument();
    expect(screen.getByText('No Bare Metal fault does what packet_corrupt does.')).toBeInTheDocument();
    expect(within(screen.getByLabelText('latency unit')).queryByRole('option', { name: /observer/ })).toBeNull();
    await user.selectOptions(screen.getByLabelText('latency unit'), 'backend-jvm');
    const enabled = screen.getAllByRole('button', { name: /Add to run/ }).filter(b => !(b as HTMLButtonElement).disabled);
    expect(enabled).toHaveLength(1);  // corrupt has no host fault
    await user.click(enabled[0]);
    expect(onAdded).toHaveBeenCalledOnce();
    const draft = JSON.parse(sessionStorage.getItem('chaosgen.host-scenario.p12')!);
    expect(draft.stages.at(-1).steps[0]).toMatchObject({ unit: 'backend-jvm', fault: 'latency', dose: 150, seconds: 30 });
    expect(sessionStorage.getItem('chaosgen.host-open')).toBe('p12');
    expect(api.getTargetInventory).not.toHaveBeenCalled();
  });
});

describe('CatalogPage scenario templates', () => {
  const template = { name: 'crash-under-load', environment: 'host' as const, architecture: 'client_server', description: 'restart under load',
    saved_by: 'operator', saved_at: '2026-12-01T15:00:00Z', checked_content_id: 'c'.repeat(64), source_profile: 'p12',
    scenario: { name: 'crash-under-load', gap_seconds: 30, stages: [
      { steps: [{ unit: 'backend-jvm', fault: 'cpu' as const, dose: 10, seconds: 60 }] },
      { steps: [{ unit: 'backend-jvm', fault: 'kill' as const, dose: 0, seconds: 30 }] }] } };
  beforeEach(() => {
    vi.mocked(api.getCatalog).mockResolvedValue({ count: 0, scenarios: [] });
    vi.mocked(api.listScenarioTemplates).mockResolvedValue({ count: 1, templates: [template] });
  });

  it('loads a multi-stage template into a Bare Metal profile draft', async () => {
    vi.mocked(api.getSettings).mockResolvedValue({ settings: { connect: { host_profiles: [{ profile_id: 'p12', name: 'plan12',
      hostname: '10.50.1.230', telemetry: { units: [] } }] } } } as any);
    const onAdded = vi.fn();
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <CatalogPage onAdded={onAdded} /></QueryClientProvider>);
    const card = await screen.findByTestId('scenario-template-crash-under-load');
    expect(card).toHaveTextContent('scenario · 2 stages');
    expect(within(card).getByTestId('scenario-template-stage-2')).toHaveTextContent('kill on backend-jvm, 30s');
    await user_click(within(card).getByRole('button', { name: 'Load into run' }));
    expect(onAdded).toHaveBeenCalledOnce();
    expect(JSON.parse(sessionStorage.getItem('chaosgen.host-scenario.p12')!).stages).toHaveLength(2);
    expect(sessionStorage.getItem('chaosgen.host-open')).toBe('p12');
  });

  it('keeps the template in place with the reason on a Kubernetes profile', async () => {
    vi.mocked(api.getSettings).mockResolvedValue({ settings: { connect: { kubernetes_profiles: [{ profile_id: 'aaaa', profile_name: 'aaaa', kubeconfig: '/fake', context: 'aaaa' }],
      active_kubernetes_profile_id: 'aaaa' } } } as any);
    renderPage();
    const card = await screen.findByTestId('scenario-template-crash-under-load');
    expect(within(card).getByRole('button', { name: 'Load into run' })).toBeDisabled();
    expect(card).toHaveTextContent('Not available for Kubernetes yet');
  });
});
