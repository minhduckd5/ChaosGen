import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { CatalogPage } from './CatalogPage';
import type { CatalogTemplate } from '../types';

const click = (element: Element) => userEvent.setup().click(element);

vi.mock('../lib/api', () => ({
  api: {
    listTemplates: vi.fn(),
    deleteTemplate: vi.fn(),
    restoreBuiltinTemplates: vi.fn(),
    listBatchTemplates: vi.fn(),
    deleteBatchTemplate: vi.fn(),
    getSettings: vi.fn(),
  },
}));

import { api } from '../lib/api';
import { loadDraft } from '../lib/runDraft';

const KUBE = { settings: { connect: { kubernetes_profiles: [{ profile_id: 'aaaa', profile_name: 'aaaa', kubeconfig: '/fake', context: 'aaaa' }],
  active_kubernetes_profile_id: 'aaaa' } } };
const HOST = { settings: { batch: { max_stages: 5 }, connect: { host_profiles: [{ profile_id: 'p12', name: 'plan12', hostname: '10.50.1.230',
  telemetry: { max_fault_seconds: 120, units: [] } }] } } };

const template = (patch: Partial<CatalogTemplate> & { name: string }): CatalogTemplate => ({
  description: null, hypothesis: null, architecture: 'microservices', tags: [], source: 'builtin', environment: 'kubernetes',
  unavailable_reason: null, gap_seconds: 30, stages: [], saved_by: null, saved_at: null, ...patch });

const latency = template({ name: 'Upstream dependency timeout cascade', tags: ['latency'], hypothesis: 'callers fail fast',
  stages: [{ steps: [{ slot: 'A', faults: [{ fault_type: 'network_latency', duration: '60s', latency: '2000ms', jitter: '200ms' }] }] }] });
const memory = template({ name: 'Memory pressure', architecture: 'monolith',
  stages: [{ steps: [{ slot: 'A', faults: [{ fault_type: 'resource_exhaustion', duration: '45s', memory_bytes: '512Mi' }] }] }] });
const chain = template({ name: 'cpu-then-kill', source: 'saved', saved_by: 'operator', gap_seconds: 20, stages: [
  { steps: [{ slot: 'A', faults: [{ fault_type: 'resource_exhaustion', duration: '30s', cpu_percent: 50 }] },
    { slot: 'B', faults: [{ fault_type: 'resource_exhaustion', duration: '30s', cpu_percent: 50 }] }] },
  { steps: [{ slot: 'A', faults: [{ fault_type: 'process_kill', duration: '30s' }] }] }] });
const dbChain = template({ name: 'db-restart', environment: 'host', source: 'saved', architecture: 'client_server', gap_seconds: 60, stages: [
  { steps: [{ slot: 'A', fault: 'db_block', dose: 0, seconds: 20 }] }, { steps: [{ slot: 'A', fault: 'db_stop', dose: 0, seconds: 15 }] }] });
const dns = template({ name: 'DNS failure', unavailable_reason: 'DNS failure is unavailable: no DNS actuator.',
  stages: [{ steps: [{ slot: 'A', faults: [{ fault_type: 'network_latency', duration: '30s' }] }] }] });
const kubeBatch = { name: 'chain', saved_by: 'op', saved_at: 't', checked_content_id: 'a'.repeat(64), architecture: 'microservices', batch: {
  name: 'chain', gap_seconds: 45, stages: [{ steps: [{ name: 'a', target: { name: 'cart', namespace: 'shop' },
    faults: [{ fault_type: 'packet_loss', duration: '20s', loss_percentage: 30 }] }] }] } };

beforeEach(() => {
  sessionStorage.clear();
  vi.mocked(api.listTemplates).mockResolvedValue({ count: 5, templates: [latency, memory, chain, dbChain, dns] });
  vi.mocked(api.listBatchTemplates).mockResolvedValue({ count: 1, templates: [kubeBatch] });
  vi.mocked(api.getSettings).mockResolvedValue(KUBE as never);
});

function renderPage(onOpenRun = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><CatalogPage onOpenRun={onOpenRun} /></QueryClientProvider>);
  return onOpenRun;
}
const load = async (name: string, kind = 'template') =>
  click(within(await screen.findByTestId(`${kind}-card-${name}`)).getByRole('button', { name: 'Load into run' }));

describe('CatalogPage: templates and batches as one kind of card', () => {
  it('shows both kinds alike and filters by kind, fault and search', async () => {
    renderPage();
    const card = await screen.findByTestId('template-card-cpu-then-kill');
    expect(card).toHaveTextContent('template · 2 stages');
    expect(within(card).getByTestId('template-stage-1')).toHaveTextContent(/2 together/);
    expect(within(card).getByTestId('template-stage-2')).toHaveTextContent(/then \(\+20s\).*Pod kill.*target A/);
    expect(screen.getByTestId('batch-card-chain')).toHaveTextContent('batch · 1 stage');
    expect(screen.queryByRole('textbox', { name: /unit|target/i })).toBeNull();          // cards hold no target fields

    await userEvent.selectOptions(screen.getByLabelText('Filter kind'), 'batch');
    expect(screen.queryByTestId('template-card-cpu-then-kill')).toBeNull();
    expect(screen.getByTestId('batch-card-chain')).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText('Filter kind'), 'template');
    await userEvent.selectOptions(screen.getByLabelText('Filter fault type'), 'network_latency');
    expect(screen.getAllByTestId(/-card-/).map(c => c.dataset.testid)).toEqual(
      ['template-card-DNS failure', 'template-card-Upstream dependency timeout cascade']);
    await userEvent.selectOptions(screen.getByLabelText('Filter fault type'), 'all');
    await userEvent.type(screen.getByPlaceholderText('Search scenarios or tags...'), 'latency');
    expect(screen.getAllByTestId(/-card-/)).toHaveLength(1);
  });

  it('marks a KNOWN entry as available in the knowledge base and every other one DESCRIBED, and filters by state', async () => {
    const knowledge = { state: 'KNOWN', signature: { environment: 'kubernetes', architecture: 'microservices', signals: [],
      anomaly_ids: [], units: [], recorded: false }, run_result: { run_id: 'a'.repeat(12), environment: 'kubernetes',
      profile: 'aaaa', finished_at: 't', expectation_verdict: 'FAIL', resilience: 'collapsed', resilience_reason: null,
      residual_risk: null }, origin: { kind: 'operator', approved_by: 'op', added_by: 'op', source_template: null,
      proposal_id: null, source_incident: null } } as const;
    vi.mocked(api.listBatchTemplates).mockResolvedValue({ count: 1, templates: [{ ...kubeBatch, knowledge }] as never });
    renderPage();
    const known = await screen.findByTestId('batch-card-chain');
    expect(within(known).getByTestId('known-badge')).toBeInTheDocument();
    expect(within(known).getByTestId('in-knowledge-base')).toHaveTextContent('Available in knowledge base');
    expect(within(known).getByTestId('knowledge-summary')).toHaveTextContent('Known from run');
    const described = screen.getByTestId('template-card-cpu-then-kill');
    expect(within(described).getByTestId('described-badge')).toBeInTheDocument();
    expect(within(described).queryByTestId('in-knowledge-base')).toBeNull();
    await userEvent.selectOptions(screen.getByLabelText('Filter state'), 'known');
    expect(screen.getAllByTestId(/-card-/).map(c => c.dataset.testid)).toEqual(['batch-card-chain']);
    await userEvent.selectOptions(screen.getByLabelText('Filter state'), 'described');
    expect(screen.queryByTestId('batch-card-chain')).toBeNull();
  });

  it('keeps an unavailable template visible with its reason', async () => {
    renderPage();
    const card = await screen.findByTestId('template-card-DNS failure');
    expect(card).toHaveTextContent('no DNS actuator');
    expect(within(card).getByRole('button', { name: 'Load into run' })).toBeDisabled();
  });
});

describe('Loading into the Kubernetes Run builder', () => {
  it('fills a draft with the template faults and empty targets in shared slots, stays here and says so', async () => {
    const onOpenRun = renderPage();
    await load('cpu-then-kill');
    const draft = loadDraft();
    expect(screen.getByTestId('added-notice')).toHaveTextContent('Added cpu-then-kill to the Run builder of aaaa as stages 1–2.');
    expect(onOpenRun).not.toHaveBeenCalled();
    await click(screen.getByRole('button', { name: 'Open the Run builder' }));
    expect(onOpenRun).toHaveBeenCalledOnce();
    expect([draft.name, draft.gap, draft.source]).toEqual(['cpu-then-kill', 20, 'cpu-then-kill']);   // its runs are listed there
    expect(draft.stages.map(s => s.steps.map(st => [st.fault, st.target, st.slot, st.cpu]))).toEqual([
      [['resource_exhaustion', '', 'A', '50'], ['resource_exhaustion', '', 'B', '50']], [['process_kill', '', 'A', '20']]]);
  });

  it('loads a memory template as memory stress with its size, and a built-in title as a builder name', async () => {
    renderPage();
    await click(within(await screen.findByTestId('template-card-Memory pressure')).getByRole('button', { name: 'Load into run' }));
    const [step] = loadDraft().stages[0].steps;
    expect([loadDraft().name, step.fault, step.memory, step.duration]).toEqual(['memory-pressure', 'memory_stress', '512Mi', '45s']);
  });

  it('adds each later entry after the draft, keeping its name and giving new templates unused target letters', async () => {
    renderPage();
    await load('chain', 'batch');
    let draft = loadDraft();
    expect([draft.name, draft.gap, draft.stages[0].steps[0].target, draft.stages[0].steps[0].loss]).toEqual(['chain', 45, 'cart', '30']);
    expect(draft.filing?.architecture).toBe('microservices');
    await load('cpu-then-kill');
    await load('cpu-then-kill');
    draft = loadDraft();
    expect([draft.name, draft.gap, draft.stages.length]).toEqual(['chain', 45, 5]);
    expect(draft.stages.map(s => s.steps.map(st => st.slot ?? '-'))).toEqual([['-'], ['A', 'B'], ['A'], ['C', 'D'], ['C']]);
    expect(screen.getByTestId('added-notice')).toHaveTextContent('as stages 4–5');
    expect(screen.queryByRole('alertdialog')).toBeNull();
  });

  it('refuses a Bare Metal template on a Kubernetes profile, with the reason', async () => {
    renderPage();
    const card = await screen.findByTestId('template-card-db-restart');
    expect(card).toHaveTextContent('bare metal');
    expect(card).toHaveTextContent('Choose a Bare Metal profile');
    expect(within(card).getByRole('button', { name: 'Load into run' })).toBeDisabled();
  });
});

describe('Loading into the Bare Metal Run builder', () => {
  beforeEach(() => { vi.mocked(api.getSettings).mockResolvedValue(HOST as never); });

  it('maps a Kubernetes template onto host faults with empty units in shared slots', async () => {
    renderPage();
    await load('cpu-then-kill');
    const saved = JSON.parse(sessionStorage.getItem('chaosgen.host-scenario.p12')!);
    expect(saved.stages.map((s: { steps: { unit: string; slot: string; fault: string; dose: number }[] }) =>
      s.steps.map(st => [st.unit, st.slot, st.fault, st.dose]))).toEqual([[['', 'A', 'cpu', 50], ['', 'B', 'cpu', 50]], [['', 'A', 'kill', 0]]]);
    expect(sessionStorage.getItem('chaosgen.host-open')).toBe('p12');
    expect(saved.source).toBe('cpu-then-kill');
    expect(screen.getByTestId('added-notice')).toHaveTextContent('Added cpu-then-kill to the Run builder of plan12 as stages 1–2.');
  });

  it('refuses an entry that would take the draft over the Settings stage limit, and leaves the draft alone', async () => {
    renderPage();
    await load('db-restart');
    await load('db-restart');
    const before = sessionStorage.getItem('chaosgen.host-scenario.p12');
    expect(JSON.parse(before!).stages.map((s: { steps: { slot: string }[] }) => s.steps[0].slot)).toEqual(['A', 'A', 'B', 'B']);
    await load('db-restart');
    expect(screen.getByRole('status')).toHaveTextContent('makes 6, over the limit of 5');
    expect(screen.queryByTestId('added-notice')).toBeNull();
    expect(sessionStorage.getItem('chaosgen.host-scenario.p12')).toBe(before);
  });

  it('loads a Bare Metal template as it is, and says why a Kubernetes batch cannot load', async () => {
    renderPage();
    await click(within(await screen.findByTestId('template-card-db-restart')).getByRole('button', { name: 'Load into run' }));
    const saved = JSON.parse(sessionStorage.getItem('chaosgen.host-scenario.p12')!);
    expect([saved.gap, saved.filing.architecture, saved.stages[1].steps[0].fault, saved.stages[1].steps[0].slot]).toEqual([60, 'client_server', 'db_stop', 'A']);
    const batch = screen.getByTestId('batch-card-chain');
    expect(batch).toHaveTextContent('this batch holds Kubernetes faults');
    expect(within(batch).getByRole('button', { name: 'Load into run' })).toBeDisabled();
  });
});

describe('Deleting and restoring', () => {
  it('deletes a built-in template after confirmation and says it can be restored', async () => {
    vi.mocked(api.deleteTemplate).mockResolvedValue({ deleted: true, name: latency.name });
    renderPage();
    await click(within(await screen.findByTestId(`template-card-${latency.name}`)).getByRole('button', { name: 'Delete' }));
    const dialog = await screen.findByRole('alertdialog');
    expect(dialog).toHaveTextContent('Restore built-in templates brings it back');
    await click(within(dialog).getByRole('checkbox'));
    await click(within(dialog).getByRole('button', { name: 'Delete' }));
    expect(api.deleteTemplate).toHaveBeenCalledWith(latency.name);
    expect(api.deleteBatchTemplate).not.toHaveBeenCalled();
  });

  it('deletes a batch through the batch store, and restores the built-ins on request', async () => {
    vi.mocked(api.deleteBatchTemplate).mockResolvedValue({ deleted: true } as never);
    vi.mocked(api.restoreBuiltinTemplates).mockResolvedValue({ restored: ['a', 'b'] });
    renderPage();
    await click(within(await screen.findByTestId('batch-card-chain')).getByRole('button', { name: 'Delete' }));
    const dialog = await screen.findByRole('alertdialog');
    await click(within(dialog).getByRole('checkbox'));
    await click(within(dialog).getByRole('button', { name: 'Delete' }));
    expect(api.deleteBatchTemplate).toHaveBeenCalledWith('chain');
    await click(screen.getByRole('button', { name: /Restore built-in templates/ }));
    expect(await screen.findByText('Restored 2 built-in template(s).')).toBeInTheDocument();
  });
});
