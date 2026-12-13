import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { api } from '../lib/api';
import { EvidenceCapturePanel, EvidenceResults } from './EvidenceCapturePanel';
import { impactPeak } from './EvidenceResults';
import type { EvidenceResult, EvidenceStrength } from '../lib/analyzeEvidence';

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
  await screen.findByText(/^Model inspection was partial\. See each service for its status\. 1 model calls, 4,608 tokens reserved\.$/);
  expect(analyze).toHaveBeenCalledWith([observed], [baseline], true);
  const row = screen.getByRole('button', { name: 'adservice' }).closest('tr')!;
  expect(row).toHaveTextContent('TRANSIENT · needs review');
  expect(row).toHaveTextContent('memory working set');
  expect(row).toHaveTextContent('Assessment rejected');
  expect(screen.getByText('1 needs review.')).toBeVisible();
  expect(screen.getByText('A deviation needs review. Service impact is unverified.')).toBeVisible();
  expect(screen.getByText('Baseline deviations')).toBeVisible();
  expect(screen.getByText('Rejected assessment for review')).toBeVisible();
  expect(screen.getByText(/110 B at .*inside historical range/)).toBeVisible();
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
        windows: [window], workload: { status: 'comparable' },
        baseline_over_slo: [{ service: 'frontend', signal: 'latency_p95', minutes: 50, of: 60, slo: 0.5 }] },
      services: [{ namespace: 'default', service: 'adservice', triage: {
        verdict: 'real', reason: 'deviation_with_user_impact', baseline_pod_binding: 'same_pod',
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
  await screen.findByText(/Entry-point server errors \(5xx\), client errors \(4xx\) and latency were compared with the reference\. Workload: comparable\./);
  expect(screen.getAllByText('REAL · eligible to draft')).toHaveLength(2);
  expect(screen.getByTestId('baseline-over-slo').textContent).toContain('The baseline itself broke the SLO: frontend');
  expect(screen.getByText(/Eligible to draft only/)).toBeVisible();
  expect(screen.getByText(/Overlap in time only/)).toBeVisible();
  expect(screen.getByText(/frontend error rate: 2 min above its limit from 01:07 UTC, peak 0.6/)).toBeVisible();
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
  expect(screen.getByText('This deviation appeared on many services together.')).toBeVisible();
});

const signal = (series: [number, number | null][], outside: number) => ({
  unit: 'bytes', usable_minutes: series.filter(([, v]) => v !== null).length, expected_minutes: series.length, median: 100,
  minimum: { value: 100, minute_end: series[0][0] }, peak: { value: 200, minute_end: series[2][0] },
  baseline_comparison: { status: 'historical_reference', p05: 95, p95: 105, reference_high: 125, outside_minutes: outside },
  series: { bucket_minutes: 1, aggregation: 'max' as const, points: series },
});

it('lists the most urgent service first, charts its deviating signal and switches service and signal', () => {
  type Triage = NonNullable<EvidenceResult['report']['services'][number]['triage']>;
  const quiet: Triage = { verdict: 'noise', reason: 'comparable_samples_within_range', baseline_pod_binding: 'same_pod',
    workload_match: 'unverified', impact: 'unknown', experiment_eligible: false, deviations: [] };
  const flagged: Triage = { ...quiet, verdict: 'transient', reason: 'deviation_needs_corroboration',
    deviations: [{ signal: 'memory_working_set', outside_minutes: 2, episodes: 1, longest_episode_minutes: 2,
      below_p05_by: 0, above_p95_by: 95, unit: 'bytes' }] };
  const points = (peak: number): [number, number | null][] => [[60, 100], [120, 100], [180, peak], [240, null], [300, peak]];
  const result: EvidenceResult = { analysis_mode: 'evidence', inspection_status: 'not_requested', inspection: null,
    report: { observation_start: 0, observation_end: 300, baseline_capture_sha256: ['b'], unavailable_inputs: ['logs'],
      services: [
        { namespace: 'default', service: 'adservice', triage: quiet, signals: { cpu_usage_total: { ...signal(points(101), 0), unit: 'cores' } } },
        { namespace: 'default', service: 'cartservice', triage: flagged, signals: {
          cpu_usage_total: { ...signal(points(101), 0), unit: 'cores' }, memory_working_set: signal(points(200), 2) } },
      ] } };
  render(<EvidenceResults result={result} />);
  const names = screen.getAllByRole('row').map(row => row.querySelector('th button')?.textContent).filter(Boolean);
  expect(names.slice(0, 2)).toEqual(['cartservice', 'adservice']);
  expect(screen.getByText('1 needs review, 1 within range.')).toBeVisible();
  expect(screen.getByRole('heading', { name: 'cartservice' })).toBeVisible();
  expect(screen.getByRole('button', { name: 'memory working set' })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByRole('img', { name: 'memory working set timeline' })).toBeInTheDocument();
  expect(document.querySelectorAll('.evidence-chart-flag')).toHaveLength(2);
  expect(document.querySelector('.evidence-chart-line')?.getAttribute('d')?.match(/M/g)).toHaveLength(2);
  expect(screen.getByText('Above the threshold')).toBeVisible();
  const chart = screen.getByRole('group', { name: /memory working set over the observation window/ });
  fireEvent.keyDown(chart, { key: 'ArrowRight' });
  fireEvent.keyDown(chart, { key: 'ArrowRight' });
  fireEvent.keyDown(chart, { key: 'ArrowRight' });
  expect(chart.parentElement).toHaveTextContent('200 B at 00:03 UTC');
  fireEvent.click(screen.getByRole('button', { name: 'cpu usage total' }));
  expect(screen.getByRole('img', { name: 'cpu usage total timeline' })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'adservice' }));
  expect(screen.getByRole('heading', { name: 'adservice' })).toBeVisible();
  expect(screen.getByRole('button', { name: 'adservice' })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.queryByRole('group', { name: 'Signal' })).not.toBeInTheDocument();
});

it('keeps results saved before the chart existed readable', () => {
  const legacy = { ...signal([[60, 1], [120, 1], [180, 1]], 0) } as Record<string, unknown>;
  delete legacy.series;
  const result = { analysis_mode: 'evidence', inspection_status: 'not_requested', inspection: null,
    report: { observation_start: 0, observation_end: 180, baseline_capture_sha256: [], unavailable_inputs: [],
      services: [{ namespace: 'default', service: 'adservice', signals: { memory_working_set: legacy } }] } } as unknown as EvidenceResult;
  render(<EvidenceResults result={result} />);
  expect(screen.getByRole('heading', { name: 'adservice' })).toBeVisible();
  expect(screen.queryByRole('img')).not.toBeInTheDocument();
  expect(screen.getByText('No historical baseline supplied.')).toBeVisible();
  expect(screen.getByText('1 not triaged.')).toBeVisible();
});

it('orders eligible services by the backend evidence ranking and states each one’s strength', () => {
  const window = { service: 'frontend', signal: 'latency_p95', first_minute_end: 4080, last_minute_end: 4140,
    minutes: 2, peak: 0.09, baseline_p95: 0.024, material_limit: 0.045 };
  const eligible = (service: string, strength: EvidenceStrength) => ({ namespace: 'default', service, signals: {}, triage: {
    verdict: 'eligible' as const, reason: 'deviation_with_user_impact' as const, baseline_pod_binding: 'same_pod' as const,
    workload_match: 'comparable' as const, impact: 'observed' as const, experiment_eligible: true,
    corroborating_impact: [window], deviations: [], evidence_strength: strength } });
  const weak = { days: 1, incidents: 1, impact_overshoot: 2, lifecycle_events: 0, resource_overshoot: 1.3 };
  const strong = { days: 2, incidents: 3, impact_overshoot: 2, lifecycle_events: 1, resource_overshoot: null };
  const result: EvidenceResult = { analysis_mode: 'evidence', inspection_status: 'not_requested', inspection: null,
    report: { observation_start: 3960, observation_end: 4260, baseline_capture_sha256: ['baseline'], unavailable_inputs: [],
      services: [eligible('adservice', weak), eligible('cartservice', strong)],
      eligible_ranking: [{ rank: 1, namespace: 'default', service: 'cartservice', common_cause_suspected: false, ...strong },
        { rank: 2, namespace: 'default', service: 'adservice', common_cause_suspected: false, ...weak }] } };
  render(<EvidenceResults result={result} />);
  const names = screen.getAllByRole('row').map(row => row.querySelector('th button')?.textContent).filter(Boolean);
  expect(names).toEqual(['cartservice', 'adservice']);
  expect(screen.getByText('#1 by evidence')).toBeVisible();
  expect(screen.getByTestId('evidence-strength')).toHaveTextContent(
    'Seen on 2 days in 3 impact incidents; user impact peaked at 2.0x the material limit; 1 pod event.');
  fireEvent.click(screen.getByRole('button', { name: 'adservice' }));
  expect(screen.getByTestId('evidence-strength')).toHaveTextContent('resource peak 1.3x its reference limit');
});

it('shows impact peaks in their units instead of raw floats', () => {
  expect(impactPeak('latency_p95', 0.09000000000000002)).toBe('90 ms');
  expect(impactPeak('latency_p95', 0.09897540983606558)).toBe('99 ms');
  expect(impactPeak('error_rate', 0.6)).toBe('0.6/s');
  expect(impactPeak('client_error_rate', 1 / 3)).toBe('0.333/s');
});

it('drafts an eligible service into the Run builder without checking or queueing it', () => {
  sessionStorage.clear();
  const window = { service: 'frontend', signal: 'latency_p95', first_minute_end: 4080, last_minute_end: 4140,
    minutes: 2, peak: 0.09, baseline_p95: 0.024, material_limit: 0.045 };
  const row = (scope: string): EvidenceResult => ({ analysis_mode: 'evidence', inspection_status: 'not_requested', inspection: null,
    report: { observation_start: 3960, observation_end: 4260, resource_scope: scope, baseline_capture_sha256: [], unavailable_inputs: [],
      services: [{ namespace: 'default', service: 'productcatalogservice', signals: {}, triage: {
        verdict: 'eligible', reason: 'deviation_with_user_impact', baseline_pod_binding: 'same_pod',
        workload_match: 'comparable', impact: 'observed', experiment_eligible: true, corroborating_impact: [window],
        deviations: [{ signal: 'cpu_usage_total', outside_minutes: 3, episodes: 1, longest_episode_minutes: 3,
          below_p05_by: 0, above_p95_by: 0.19, unit: 'cores' }] } }] } });
  const onDrafted = vi.fn();
  const check = vi.spyOn(api, 'checkBatch');
  const { unmount } = render(<EvidenceResults result={row('pod')} onDrafted={onDrafted} />);
  expect(screen.getByText(/Adds CPU stress on productcatalogservice for 120s/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Draft fault' }));
  expect(onDrafted).toHaveBeenCalledOnce();
  expect(check).not.toHaveBeenCalled();
  const draft = JSON.parse(sessionStorage.getItem('chaosgen.run-draft')!);
  expect(draft.stages).toHaveLength(1);
  expect(draft.stages[0].steps[0]).toMatchObject(
    { target: 'productcatalogservice', namespace: 'default', fault: 'resource_exhaustion', cpu: '10', duration: '120s' });
  unmount();
});

it('drafts an eligible host unit into the Bare Metal fault panel, never checking or queueing it', async () => {
  sessionStorage.clear();
  vi.spyOn(api, 'getSettings').mockResolvedValue({ settings: { connect: { host_profiles: [{ profile_id: 'p12', telemetry: {
    max_fault_seconds: 120, units: [{ name: 'backend-jvm', resources: 'jvm_actuator', job: 'app', instance: '', role: 'target',
      allowed_faults: ['cpu', 'kill'] }, { name: 'backend-host', resources: 'node_exporter', job: 'node', instance: '',
      role: 'protected', allowed_faults: [] }] } }] } } });
  const plan = vi.spyOn(api, 'planHostFault');
  const triage = (signal: string) => ({ verdict: 'eligible' as const, reason: 'deviation_with_user_impact' as const,
    baseline_pod_binding: 'same_pod' as const, workload_match: 'comparable' as const, impact: 'observed' as const,
    experiment_eligible: true, corroborating_impact: [], deviations: [{ signal, outside_minutes: 3, episodes: 1,
      longest_episode_minutes: 3, below_p05_by: 0, above_p95_by: 0.2, unit: 'cores' }] });
  const result = (service: string, signal: string): EvidenceResult => ({ analysis_mode: 'evidence', inspection_status: 'not_requested',
    inspection: null, report: { observation_start: 3960, observation_end: 4260, resource_scope: 'host', baseline_capture_sha256: [],
      unavailable_inputs: [], services: [{ namespace: 'p12', service, signals: {}, triage: triage(signal) }] } });
  const onDrafted = vi.fn();
  const { unmount } = render(<EvidenceResults result={result('backend-jvm', 'jvm_cpu')} onDrafted={onDrafted} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Draft fault' }));
  expect(onDrafted).toHaveBeenCalledOnce();
  expect(plan).not.toHaveBeenCalled();
  expect(JSON.parse(sessionStorage.getItem('chaosgen.host-fault-draft')!)).toEqual(
    { profile_id: 'p12', request: { unit: 'backend-jvm', fault: 'cpu', dose: 10, seconds: 60 }, reason: 'jvm_cpu' });
  unmount();
  render(<EvidenceResults result={result('backend-host', 'host_cpu_busy')} onDrafted={onDrafted} />);
  expect(await screen.findByText(/No allowed Bare Metal fault on backend-host/)).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Draft fault' })).toBeNull();
});
