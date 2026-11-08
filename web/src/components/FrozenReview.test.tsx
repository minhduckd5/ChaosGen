import { expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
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
    agreement: names.map((detector, i) => ({ detector, flagged: [2, 3, 4][i],
      overlap: Object.fromEntries(names.map((name, j) => [name, [[2, 1, 2], [1, 3, 2], [2, 2, 4]][i][j]])) })),
    clustering: { status: 'skipped', reason: 'Too few distinct flagged rows to cluster. Flags are shown below.', flagged_rows: 4, groups: [] },
  };
  const review: AnalyzeReview = {
    analysis_mode: 'frozen', frozen_analysis: frozen,
    summary: { source_label: 'synthetic capture', lookback_hours: 1, window_start: null, window_end: null,
      metric_series: 4, total_samples: 24, log_streams: 0, feature_rows: 6,
      clustering_label: '', anomalies_found: 0, gatekeeper_line: '', empty_help: null },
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
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  try {
    render(<TelemetryReviewPanel review={review} />);
    expect(screen.getByRole('heading', { name: 'Model decision' })).toBeInTheDocument();
    expect(screen.getByRole('table')).toHaveTextContent('Pooled median/IQR (primary)');
    expect(screen.getByRole('status')).toHaveTextContent('Clustering skipped');
    expect(screen.queryByTestId('review-tab-evidence')).not.toBeInTheDocument();
    await userEvent.click(screen.getByTestId('review-export-btn'));
    expect(screen.getByRole('heading', { name: 'Groups (k=2, exploratory)' })).toBeInTheDocument();
    expect(JSON.parse(String(blobs[0][0])).frozen_analysis).toEqual({ ...frozen,
      clustering: { ...frozen.clustering, label: 'Groups (k=2, exploratory)' } });
  } finally {
    click.mockRestore(); vi.unstubAllGlobals();
    URL.createObjectURL = oldCreate; URL.revokeObjectURL = oldRevoke;
  }
});
