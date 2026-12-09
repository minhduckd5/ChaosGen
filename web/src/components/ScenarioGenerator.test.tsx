import { afterEach, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { api } from '../lib/api';
import { ScenarioGenerator } from './ScenarioGenerator';
import { takeOpenRequest } from './HostScenarioBuilder';
import type { GenerateResult } from '../lib/hostFaults';

afterEach(() => { vi.restoreAllMocks(); sessionStorage.clear(); });

const window = { observation_start: 1796054700, observation_end: 1796055300, baseline_start: 1796047500, baseline_end: 1796054700,
  source: 'p', mode: 'read-only', window_kind: 'specific', baseline_kind: 'fixed' } as never;
const result: GenerateResult = { status: 'generated', source: 'model', model: 'openai / openclaw-full', mode: 'mix', note: null,
  anomalies: [{ id: 'deviation:backend-jvm:restarts', kind: 'deviation' }, { id: 'impact:backend-api:latency_p95:1', kind: 'user_impact' }],
  groups: [{ id: 'group-1', anomalies: ['deviation:backend-jvm:restarts', 'impact:backend-api:latency_p95:1'], evidence: ['deviation during the user impact'] }],
  scenarios: [{ name: 'crash-under-load', mode: 'combined', group_id: 'group-1', why: 'restart caused the latency',
    explains: ['deviation:backend-jvm:restarts', 'impact:backend-api:latency_p95:1'], content_id: 'c'.repeat(64), estimated_seconds: 30,
    adjustments: ['dose lowered to the first rung: stage 1: cpu on backend-jvm 50 -> 10'],
    request: { name: 'crash-under-load', gap_seconds: 30, stages: [{ steps: [{ unit: 'backend-jvm', fault: 'kill', dose: 0, seconds: 30 }] }] } }],
  rejected: [{ scenario: { name: 'cross' }, reason: 'combines anomalies without shared evidence' }] };

it('generates from the Analyze window without the model unless asked, and loads a proposal into the Run builder', async () => {
  const generate = vi.spyOn(api, 'generateHostScenarios').mockResolvedValue(result);
  const onLoaded = vi.fn();
  render(<QueryClientProvider client={new QueryClient()}><ScenarioGenerator profileId="p12" window={window} onLoaded={onLoaded} /></QueryClientProvider>);
  fireEvent.click(screen.getByLabelText('Use the configured model'));
  fireEvent.click(screen.getByRole('button', { name: 'Generate' }));
  await waitFor(() => expect(generate).toHaveBeenCalledWith('p12', { observation_start: 1796054700, observation_minutes: 10,
    baseline_end: 1796054700, baseline_hours: 2, mode: 'mix', use_model: true }));
  expect(await screen.findByTestId('generated-crash-under-load')).toHaveTextContent('combined · group-1');
  expect(screen.getByText(/Proposed by openai \/ openclaw-full/)).toBeInTheDocument();
  expect(screen.getByText('1 rejected')).toBeInTheDocument();
  expect(screen.getByTestId('generated-adjustments')).toHaveTextContent('50 -> 10');
  fireEvent.click(screen.getByRole('button', { name: 'Load into Run builder' }));
  expect(onLoaded).toHaveBeenCalledOnce();
  expect(JSON.parse(sessionStorage.getItem('chaosgen.host-scenario.p12')!).stages[0].steps[0]).toMatchObject({ unit: 'backend-jvm', fault: 'kill' });
  expect(takeOpenRequest()).toBe('p12');
  expect(takeOpenRequest()).toBeNull();
});

it('says when the automatic generation after an Analyze filed nothing, and why', async () => {
  const poll = vi.spyOn(api, 'getAutoGeneration').mockResolvedValue({ status: 'none_valid', started_at: 5, finished_at: 9,
    source: 'model', filed: 0, rejected: ['does not pass Check: s1 dose'] });
  render(<MemoryRouter><QueryClientProvider client={new QueryClient()}>
    <ScenarioGenerator profileId="p12" window={window} onLoaded={vi.fn()} auto={{ status: 'started', anomalies: 3, started_at: 5 }} />
  </QueryClientProvider></MemoryRouter>);
  expect(await screen.findByTestId('auto-generate-result')).toHaveTextContent(
    "Automatic generation filed nothing: every proposal broke the generator's rules (does not pass Check: s1 dose)");
  expect(poll).toHaveBeenCalledWith('p12');
});

it('ignores an automatic generation result from an older Analyze', async () => {
  vi.spyOn(api, 'getAutoGeneration').mockResolvedValue({ status: 'generated', started_at: 1, filed: 2, source: 'model' });
  render(<MemoryRouter><QueryClientProvider client={new QueryClient()}>
    <ScenarioGenerator profileId="p12" window={window} onLoaded={vi.fn()} auto={{ status: 'started', anomalies: 3, started_at: 5 }} />
  </QueryClientProvider></MemoryRouter>);
  await waitFor(() => expect(api.getAutoGeneration).toHaveBeenCalled());
  expect(screen.queryByTestId('auto-generate-result')).toBeNull();
});

const lookup = (state: 'known' | 'new') => ({ state, signals: ['user_impact:latency_p95'],
  match: state === 'known' ? { name: 'latency-known', kind: 'template' as const, expectation_verdict: 'PASS', resilience: 'resilient' } : null,
  others: [], described: state === 'new' ? [{ name: 'saved-once', kind: 'template' as const }] : [],
  related: state === 'new' ? [{ name: 'wide', kind: 'template' as const, relation: 'has_extra_faults' as const }] : [] });

it('reuses a KNOWN entry instead of generating, and generates anyway only when the operator asks', async () => {
  const generate = vi.spyOn(api, 'generateHostScenarios')
    .mockResolvedValueOnce({ ...result, status: 'known', scenarios: [], rejected: [], groups: [], catalog: lookup('known') })
    .mockResolvedValueOnce({ ...result, catalog: lookup('new') });
  render(<MemoryRouter><QueryClientProvider client={new QueryClient()}>
    <ScenarioGenerator profileId="p12" window={window} onLoaded={vi.fn()} /></QueryClientProvider></MemoryRouter>);
  fireEvent.click(screen.getByRole('button', { name: 'Generate' }));
  const match = await screen.findByTestId('catalog-match');
  expect(match).toHaveAttribute('data-state', 'known');
  expect(match).toHaveTextContent('Available in knowledge base: latency-known template');
  expect(screen.getByRole('link', { name: 'latency-known' })).toHaveAttribute('href', '/catalog?q=latency-known');
  expect(screen.getByTestId('generator-known')).toHaveTextContent('Nothing was generated');
  fireEvent.click(screen.getByRole('button', { name: 'Generate a new experiment anyway' }));
  await waitFor(() => expect(generate).toHaveBeenLastCalledWith('p12', expect.objectContaining({ generate_anyway: true })));
  expect(await screen.findByTestId('generated-crash-under-load')).toBeInTheDocument();
  expect(screen.getByTestId('catalog-match')).toHaveAttribute('data-state', 'new');
  expect(screen.getByTestId('catalog-described')).toHaveTextContent('saved-once');
  expect(screen.getByTestId('catalog-related')).toHaveTextContent('wide adds a fault this incident did not have');
});

it('says when automatic generation was skipped because the incident is KNOWN', () => {
  render(<MemoryRouter><QueryClientProvider client={new QueryClient()}>
    <ScenarioGenerator profileId="p12" window={window} onLoaded={vi.fn()} auto={{ status: 'known', anomalies: 1, catalog: lookup('known') }} />
  </QueryClientProvider></MemoryRouter>);
  expect(screen.getByTestId('auto-generate-known')).toHaveTextContent('no model was called');
  expect(screen.queryByTestId('auto-generate')).toBeNull();
});
