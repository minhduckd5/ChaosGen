import { expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { api } from '../lib/api';
import { TelemetryReviewPanel } from './TelemetryReviewPanel';
import type { AnalyzeReview, FrozenAnalysis } from '../lib/analyzeReview';

it('renders the frozen decision, skip and overlap table and exports the same data', async () => {
  const names = ['isolation_forest', 'per_service_median_iqr', 'pooled_median_iqr'];
  const frozen: FrozenAnalysis = {
    stage: 'review', bundle: 'synthetic-bundle', primary_detector: names[2],
    reference_reason: 'OWNER_PILOT_REFERENCE', approval_sha256: 'synthetic-approval', manifest_sha256: 'synthetic-manifest',
    switching_status: 'NOT_ENABLED', coverage_ratio: 5 / 6, scoreable_rows: 5, unknown_rows: 1,
    limits: 'Synthetic fixture; delayed pilot indication.', selection_status: 'Owner pilot choice.',
    flagged_row_definition: 'One scoreable service-minute raw pooled exceedance.',
    scores: [2, null, 2, 2, 2, 0].map((score, index) => ({
      service: index === 5 ? 'paymentservice' : 'frontend',
      bin_start: 1793521800 + index * 60,
      cluster_id: null,
      detectors: { [names[2]]: { score, flagged: score === null ? null : score > 0 } },
    })),
    agreement: names.map((detector, i) => ({ detector, flagged: [2, 3, 4][i],
      overlap: Object.fromEntries(names.map((name, j) => [name, [[2, 1, 2], [1, 3, 2], [2, 2, 4]][i][j]])) })),
    clustering: { status: 'skipped', reason: 'Too few distinct flagged rows to cluster. Flags are shown below.', flagged_rows: 4, groups: [] },
  };
  const review: AnalyzeReview = {
    review_id: 'synthetic-review-id', analysis_mode: 'frozen', frozen_analysis: frozen,
    summary: { source_label: 'synthetic capture', lookback_hours: 1, window_start: null, window_end: null,
      metric_series: 4, total_samples: 24, log_streams: 0, feature_rows: 6,
      clustering_label: '', anomalies_found: 0, gatekeeper_line: '0 noise dropped', empty_help: null },
    anomalies: [], clusters: [], timeline: [], gatekeeper: [], descriptions: [], scenarios: [],
  };
  const blobs: BlobPart[][] = [];
  const NativeBlob = globalThis.Blob;
  vi.stubGlobal('Blob', class extends NativeBlob {
    constructor(parts: BlobPart[], options?: BlobPropertyBag) { super(parts, options); blobs.push(parts); }
  });
  const oldCreate = URL.createObjectURL;
  const oldRevoke = URL.revokeObjectURL;
  URL.createObjectURL = vi.fn(() => 'blob:synthetic');
  URL.revokeObjectURL = vi.fn();
  const gatekeeperLine = '1 candidate, 3 noise dropped';
  const gatekeeper = [{
    cluster: '0', service: 'frontend', verdict: 'TRANSIENT', frequency: '0.71',
    severity: '1.25', log: '—', describe: 'skipped', downstream: 'monitor only',
    rationale: 'Short, infrequent episode.',
  }];
  const generate = vi.spyOn(api, 'generateFrozenReviewScenarios')
    .mockRejectedValueOnce(new Error('Resolve pending approvals before generating scenarios.'))
    .mockResolvedValueOnce({ queued: 1, review: { ...review, gatekeeper,
      summary: { ...review.summary, gatekeeper_line: gatekeeperLine }, scenarios: [
      { index: 0, name: 'synthetic draft', target: 'frontend', sci: null, confidence: 0.5, fault_types: ['resource_exhaustion'] },
    ] } });
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  try {
    render(<QueryClientProvider client={new QueryClient()}><MemoryRouter><TelemetryReviewPanel review={review} /></MemoryRouter></QueryClientProvider>);
    expect(screen.getByRole('img', { name: 'Anomaly score timeline' })).toBeInTheDocument();
    expect(screen.getByLabelText('Service')).toHaveValue('frontend');
    screen.getByRole('group', { name: 'Inspect timeline with the arrow keys' }).focus();
    await userEvent.keyboard('{ArrowRight}');
    expect(screen.getByText('Score 2.000')).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText('Service'), 'paymentservice');
    expect(screen.queryByText('Score 2.000')).not.toBeInTheDocument();
    await userEvent.click(screen.getByTestId('review-tab-triage'));
    const gatekeeperSection = screen.getByRole('region', { name: 'Gatekeeper' });
    expect(screen.getByTestId('review-triage').firstElementChild).toBe(gatekeeperSection);
    expect(gatekeeperSection).toHaveTextContent('Gatekeeper not evaluated yet.');
    expect(screen.getByRole('heading', { name: 'Model decision' })).toBeInTheDocument();
    expect(screen.getByRole('table')).toHaveTextContent('Pooled median/IQR (primary)');
    expect(screen.getByRole('status')).toHaveTextContent('Clustering skipped');
    const services = screen.getByRole('heading', { name: 'Flags by service' }).closest('section')!;
    expect(within(services).getByText('frontend').closest('li')).toHaveTextContent('4 flagged · 1 unscored');
    await userEvent.click(screen.getByTestId('review-tab-scenarios'));
    expect(screen.getByText(/Frozen analysis does not stage scenarios/)).toBeInTheDocument();
    await userEvent.click(screen.getByTestId('review-export-btn'));
    expect(JSON.parse(String(blobs[0][0])).frozen_analysis).toEqual({ ...frozen,
      clustering: { ...frozen.clustering, label: 'Groups (k=2, exploratory)' } });
    expect(JSON.parse(String(blobs[0][0]))).not.toHaveProperty('review_id');
    const button = screen.getByRole('button', { name: 'Generate scenarios' });
    await userEvent.click(button);
    expect(await screen.findByRole('alert')).toHaveTextContent('Resolve pending approvals');
    await userEvent.click(button);
    expect(await screen.findByRole('link', { name: 'Pending approvals' })).toHaveAttribute('href', '/telemetry#approvals');
    const evaluated = screen.getByRole('region', { name: 'Gatekeeper' });
    expect(evaluated).toHaveTextContent(gatekeeperLine);
    const decision = within(evaluated).getByRole('row', { name: /frontend/ });
    expect(within(decision).getAllByRole('cell').map((cell) => cell.textContent)).toEqual([
      'frontend', 'TRANSIENT · monitor only', '0.71', '1.25', 'Short, infrequent episode.',
    ]);
    expect(generate.mock.calls.map(([id]) => id)).toEqual(['synthetic-review-id', 'synthetic-review-id']);
    await userEvent.click(screen.getByTestId('review-tab-scenarios'));
    expect(screen.getByText('Blocked draft · see Pending approvals')).toBeInTheDocument();
    expect(screen.getByText('unvalidated draft')).toBeInTheDocument();
    expect(screen.queryByText('0.50')).not.toBeInTheDocument();
    await userEvent.click(screen.getByText('synthetic draft'));
    expect(screen.getByTestId('review-detail')).toHaveTextContent('unvalidated draft');
    expect(screen.getByTestId('review-detail')).not.toHaveTextContent('Confidence:');
    await userEvent.click(screen.getByTestId('review-export-btn'));
    const exported = JSON.parse(String(blobs[1][0]));
    expect(exported.scenarios[0].confidence).toBe(0.5);
    expect(exported.summary.gatekeeper_line).toBe(gatekeeperLine);
    expect(exported.gatekeeper).toEqual(gatekeeper);
  } finally {
    click.mockRestore(); generate.mockRestore(); vi.unstubAllGlobals();
    URL.createObjectURL = oldCreate; URL.revokeObjectURL = oldRevoke;
  }
});

it('inspects group membership, service flags and detector overlap, then opens the selected timeline minute', async () => {
  const pooled = 'pooled_median_iqr';
  const forest = 'isolation_forest';
  const start = 1793521800;
  const scores = Array.from({ length: 29 }, (_, index) => ({
    service: index === 25 ? 'paymentservice' : 'frontend',
    bin_start: start + index * 60,
    cluster_id: index < 26 ? 0 : index < 28 ? 1 : null,
    detectors: {
      [pooled]: { score: index + 1, flagged: index < 28 },
      [forest]: { score: 0.4, flagged: [25, 26, 28].includes(index) },
    },
  }));
  const review: AnalyzeReview = {
    analysis_mode: 'frozen',
    frozen_analysis: {
      stage: 'review', bundle: 'synthetic', primary_detector: pooled, reference_reason: '',
      approval_sha256: '', manifest_sha256: '', switching_status: 'NOT_ENABLED',
      coverage_ratio: 1, scoreable_rows: 29, unknown_rows: 0, limits: '', selection_status: '',
      flagged_row_definition: 'Raw threshold exceedance.', scores,
      agreement: [
        { detector: pooled, flagged: 28, overlap: { [pooled]: 28, [forest]: 2 } },
        { detector: forest, flagged: 3, overlap: { [pooled]: 2, [forest]: 3 } },
      ],
      clustering: { status: 'grouped', reason: 'Synthetic groups.', flagged_rows: 28, groups: [
        { cluster_id: 0, rows: 26, services: ['frontend', 'paymentservice'] },
        { cluster_id: 1, rows: 2, services: ['frontend'] },
      ] },
    },
    summary: { source_label: 'synthetic capture', lookback_hours: 1, window_start: null, window_end: null,
      metric_series: 4, total_samples: 29, log_streams: 0, feature_rows: 29,
      clustering_label: '', anomalies_found: 2, gatekeeper_line: '', empty_help: null },
    anomalies: [], clusters: [], timeline: [], gatekeeper: [], descriptions: [], scenarios: [],
  };
  const user = userEvent.setup();
  render(<QueryClientProvider client={new QueryClient()}><MemoryRouter><TelemetryReviewPanel review={review} /></MemoryRouter></QueryClientProvider>);
  await user.click(screen.getByTestId('review-tab-triage'));
  const group = screen.getByRole('button', { name: 'Inspect Group 1, 26 flagged rows' });
  group.focus();
  await user.keyboard('{Enter}');
  const members = within(screen.getByRole('region', { name: 'Group 1 members' }));
  expect(members.getByRole('heading')).toHaveFocus();
  expect(members.getByRole('status')).toHaveTextContent('1–25 of 26 rows');
  await user.click(members.getByRole('button', { name: 'Next' }));
  expect(members.getByRole('status')).toHaveTextContent('26–26 of 26 rows');
  expect(members.getByRole('table')).toHaveTextContent('paymentservice');
  await user.click(members.getByRole('button', { name: 'Close details' }));
  expect(group).toHaveFocus();
  await user.click(screen.getByRole('button', { name: 'Inspect frontend, 27 flagged rows' }));
  const flags = within(screen.getByRole('region', { name: 'frontend primary flags' }));
  expect(flags.getByRole('status')).toHaveTextContent('1–25 of 27 rows');
  expect(flags.queryByText('paymentservice')).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Inspect Pooled median/IQR and Isolation Forest overlap, 2 rows' }));
  const overlap = within(screen.getByRole('region', { name: 'Pooled median/IQR and Isolation Forest overlap' }));
  expect(overlap.getByRole('status')).toHaveTextContent('1–2 of 2 rows');
  expect(overlap.getAllByText('0.400 · Flagged')).toHaveLength(2);
  const minute = new Date((start + 25 * 60) * 1000).toISOString().slice(0, 16).replace('T', ' ');
  await user.click(overlap.getByRole('button', { name: minute }));
  expect(screen.getByLabelText('Service')).toHaveValue('paymentservice');
  expect(screen.getByText('Score 26.000')).toBeInTheDocument();
  expect(screen.getByText(`${minute} UTC`)).toBeInTheDocument();
  expect(screen.getByRole('group', { name: 'Inspect timeline with the arrow keys' })).toHaveFocus();
});
