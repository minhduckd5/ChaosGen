import { afterEach, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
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
