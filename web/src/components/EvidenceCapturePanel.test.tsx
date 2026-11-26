import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { api } from '../lib/api';
import { EvidenceCapturePanel } from './EvidenceCapturePanel';
import type { EvidenceResult } from '../lib/analyzeEvidence';

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it('requires synthetic provenance and displays the baseline deviation beside rejected citations', async () => {
  const identity = { namespace: 'default', service: 'adservice' };
  const result: EvidenceResult = { analysis_mode: 'evidence', inspection_status: 'partial',
    report: { observation_start: 3960, observation_end: 4260, baseline_capture_sha256: ['baseline'],
      unavailable_inputs: ['logs'], services: [{ ...identity, triage: {
        verdict: 'transient', reason: 'deviation_needs_corroboration', baseline_pod_binding: 'same_pod',
        workload_match: 'unverified', impact: 'unknown', experiment_eligible: false,
        deviations: [{ signal: 'memory_working_set', outside_minutes: 2, episodes: 1,
          longest_episode_minutes: 2, below_p05_by: 0, above_p95_by: 12, unit: 'bytes' }],
      }, signals: { memory_working_set: {
        unit: 'bytes', usable_minutes: 5, expected_minutes: 5, median: 110,
        minimum: { value: 110, minute_end: 4020 }, peak: { value: 122, minute_end: 4080 },
        baseline_comparison: { status: 'historical_reference', p05: 110, p95: 110, outside_minutes: 2 },
      } } }] },
    inspection: { usage: { requests: 1, reserved_tokens: 4608 }, services: [{ ...identity,
      status: 'invalid_output', reason: 'assessment_evidence',
      baseline_deviations: [{ signal: 'memory_working_set', value: 122, unit: 'bytes', minute_end: 4080,
        evidence_id: 'confirmed-peak', historical_position: 'above' }],
      rejected_assessment: { assessment: 'unusual', reason: 'no_cited_historical_deviation', evidence: [
        { signal: 'memory_working_set', value: 110, unit: 'bytes', minute_end: 4020,
          evidence_id: 'rejected-citation', historical_position: 'inside' },
      ] },
    }] },
  };
  const analyze = vi.spyOn(api, 'analyzeEvidence').mockResolvedValue(result);
  const client = new QueryClient();
  render(<QueryClientProvider client={client}><EvidenceCapturePanel /></QueryClientProvider>);
  expect(screen.getByRole('heading', { name: 'Offline analysis' })).toBeVisible();
  const observed = new File(['{}'], 'observed.json');
  const baseline = new File(['{}'], 'baseline.json');
  fireEvent.change(screen.getByLabelText('Observation captures (JSON)'), { target: { files: [observed] } });
  fireEvent.change(screen.getByLabelText('Historical baseline captures (optional)'), { target: { files: [baseline] } });
  const submit = screen.getByRole('button', { name: 'Analyze evidence' });
  expect(submit).toBeDisabled();
  fireEvent.click(screen.getByLabelText('These files contain synthetic lab aggregates only.'));
  fireEvent.click(screen.getByLabelText('Also send flagged services to the configured model for review.'));
  fireEvent.click(submit);
  await screen.findByText('Model inspection was partial. See each service for its status.');
  expect(analyze).toHaveBeenCalledWith([observed], [baseline], true);
  fireEvent.click(screen.getByText('default/adservice · Outside historical range · Triage TRANSIENT · Model assessment rejected'));
  expect(screen.getByText('A deviation needs review. Service impact is unverified.')).toBeVisible();
  expect(screen.getByText('Baseline deviations')).toBeVisible();
  expect(screen.getByText('Rejected assessment for review')).toBeVisible();
  expect(screen.getByText(/110 bytes.*inside historical range/)).toBeVisible();
  const createObjectURL = vi.fn((_blob: Blob) => 'blob:evidence-test');
  const revokeObjectURL = vi.fn();
  vi.stubGlobal('URL', class extends URL {
    static createObjectURL = createObjectURL;
    static revokeObjectURL = revokeObjectURL;
  });
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  fireEvent.click(screen.getByRole('button', { name: 'Download evidence JSON' }));
  const body = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = reject;
    reader.readAsText(createObjectURL.mock.calls[0][0]);
  });
  expect(JSON.parse(body)).toEqual(result);
  await waitFor(() => expect(revokeObjectURL).toHaveBeenCalledWith('blob:evidence-test'));
});

it('shows an eligible verdict with its overlapping impact and the approval reminder', async () => {
  const window = { service: 'frontend', signal: 'error_rate', first_minute_end: 4080, last_minute_end: 4140,
    minutes: 2, peak: 0.6, baseline_p95: 0, material_limit: 0.1667 };
  const result: EvidenceResult = { analysis_mode: 'evidence', inspection_status: 'not_requested', inspection: null,
    report: { observation_start: 3960, observation_end: 4260, baseline_capture_sha256: ['baseline'],
      unavailable_inputs: ['logs', 'traces'],
      user_impact: { status: 'evaluated', evaluated_signals: ['frontend:error_rate'], unobserved_signals: [],
        windows: [window], workload: { status: 'comparable' } },
      services: [{ namespace: 'default', service: 'adservice', triage: {
        verdict: 'eligible', reason: 'deviation_with_user_impact', baseline_pod_binding: 'same_pod',
        workload_match: 'comparable', impact: 'observed', experiment_eligible: true,
        attribution: 'temporal_overlap_only', corroborating_impact: [window],
        deviations: [{ signal: 'memory_working_set', outside_minutes: 2, episodes: 1,
          longest_episode_minutes: 2, below_p05_by: 0, above_p95_by: 12, unit: 'bytes' }],
      }, signals: {} }] } };
  vi.spyOn(api, 'analyzeEvidence').mockResolvedValue(result);
  render(<QueryClientProvider client={new QueryClient()}><EvidenceCapturePanel /></QueryClientProvider>);
  expect(screen.getByRole('heading', { name: 'Offline analysis' })).toBeVisible();
  fireEvent.change(screen.getByLabelText('Observation captures (JSON)'), { target: { files: [new File(['{}'], 'o.json')] } });
  fireEvent.click(screen.getByLabelText('These files contain synthetic lab aggregates only.'));
  fireEvent.click(screen.getByRole('button', { name: 'Analyze evidence' }));
  await screen.findByText(/Entry-point errors and latency were compared with the reference\. Workload: comparable\./);
  fireEvent.click(screen.getByText(/Triage ELIGIBLE/));
  expect(screen.getByText(/Eligible to draft only/)).toBeVisible();
  expect(screen.getByText(/Overlap in time only/)).toBeVisible();
  expect(screen.getByText(/frontend error rate · 2 min above range/)).toBeVisible();
});

it('requires the observation entry-point file before an earlier entry-point file is used', () => {
  render(<QueryClientProvider client={new QueryClient()}><EvidenceCapturePanel /></QueryClientProvider>);
  expect(screen.getByRole('heading', { name: 'Offline analysis' })).toBeVisible();
  fireEvent.change(screen.getByLabelText('Observation captures (JSON)'), { target: { files: [new File(['{}'], 'o.json')] } });
  fireEvent.change(screen.getByLabelText('Earlier entry-point evidence (optional)'), { target: { files: [new File(['{}'], 'e.json')] } });
  fireEvent.click(screen.getByLabelText('These files contain synthetic lab aggregates only.'));
  expect(screen.getByRole('alert')).toHaveTextContent('needs the entry-point evidence for the observation');
  expect(screen.getByRole('button', { name: 'Analyze evidence' })).toBeDisabled();
});

it('flags a deviation shared by many services as one suspected event', async () => {
  const triage = { verdict: 'transient', reason: 'deviation_needs_corroboration', baseline_pod_binding: 'same_pod',
    workload_match: 'comparable', impact: 'none_observed', experiment_eligible: false, common_cause_suspected: true,
    deviations: [{ signal: 'memory_working_set', outside_minutes: 5, episodes: 1, longest_episode_minutes: 5,
      below_p05_by: 0, above_p95_by: 9, unit: 'bytes' }] } as const;
  const result = { analysis_mode: 'evidence', inspection_status: 'not_requested', inspection: null,
    report: { observation_start: 3960, observation_end: 4260, baseline_capture_sha256: ['b'], unavailable_inputs: ['logs'],
      correlated_deviations: { memory_working_set: { services: ['a', 'b', 'c', 'd'], of: 5 } },
      services: [{ namespace: 'default', service: 'a', triage, signals: {} }] } } as unknown as EvidenceResult;
  vi.spyOn(api, 'analyzeEvidence').mockResolvedValue(result);
  render(<QueryClientProvider client={new QueryClient()}><EvidenceCapturePanel /></QueryClientProvider>);
  expect(screen.getByRole('heading', { name: 'Offline analysis' })).toBeVisible();
  fireEvent.change(screen.getByLabelText('Observation captures (JSON)'), { target: { files: [new File(['{}'], 'o.json')] } });
  fireEvent.click(screen.getByLabelText('These files contain synthetic lab aggregates only.'));
  fireEvent.click(screen.getByRole('button', { name: 'Analyze evidence' }));
  expect(await screen.findByText(/Shared cause suspected: memory working set deviated on 4 of 5 services at once/)).toBeVisible();
  fireEvent.click(screen.getByText(/Triage TRANSIENT/));
  expect(screen.getByText('This deviation appeared on many services together.')).toBeVisible();
});
