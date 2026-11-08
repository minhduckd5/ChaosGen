import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { CaptureAnalyzePanel } from './CaptureAnalyzePanel';
import { api } from '../lib/api';
import { MemoryRouter } from 'react-router-dom';

vi.mock('../lib/api', () => ({ api: { analyzeCapture: vi.fn(), getFrozenPilotStatus: vi.fn() } }));

function setup(client = new QueryClient()) {
  return render(<QueryClientProvider client={client}><MemoryRouter><CaptureAnalyzePanel /></MemoryRouter></QueryClientProvider>);
}

async function chooseCapture(mode: 'adaptive' | 'frozen' = 'adaptive') {
  const user = userEvent.setup();
  if (mode === 'adaptive') {
    await user.click(screen.getByText('Advanced'));
    await user.selectOptions(screen.getByLabelText('Analysis path'), 'adaptive');
  }
  const file = new File(['{"schema":"lab-candidate-numeric-capture/1"}'], 'synthetic.json', { type: 'application/json' });
  await user.upload(screen.getByLabelText(/Capture file/), file);
  await user.click(screen.getByRole('checkbox'));
  return { user, file };
}

describe('Capture Analyze flow', () => {
  beforeEach(() => { vi.clearAllMocks(); vi.mocked(api.getFrozenPilotStatus).mockResolvedValue({ enabled: true, live_enabled: false }); });

  it('keeps the frozen submit disabled while the server flag is off', async () => {
    vi.mocked(api.getFrozenPilotStatus).mockResolvedValue({ enabled: false, live_enabled: false });
    setup();
    await chooseCapture('frozen');
    expect(await screen.findByText(/Frozen pilot is OFF/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Analyze capture' })).toBeDisabled();
    expect(api.analyzeCapture).not.toHaveBeenCalled();
  });

  it('defaults to the frozen pilot and shows its admission refusal plainly', async () => {
    vi.mocked(api.analyzeCapture).mockRejectedValue(new Error('No eligible detector: approval missing. Ask the owner to restore it.'));
    setup();
    const { user, file } = await chooseCapture('frozen');
    await user.click(screen.getByRole('button', { name: 'Analyze capture' }));
    expect(api.analyzeCapture).toHaveBeenCalledWith(file, 'frozen');
    expect(await screen.findByText('No eligible detector')).toBeInTheDocument();
    expect(screen.getByText('approval missing. Ask the owner to restore it.')).toBeInTheDocument();
    expect(screen.queryByText('Run with current model')).not.toBeInTheDocument();
  });

  it('requires a capture and explicit synthetic-data confirmation', async () => {
    setup();
    expect(screen.getByRole('button', { name: 'Analyze capture' })).toBeDisabled();
    const user = userEvent.setup();
    await user.upload(screen.getByLabelText(/Capture file/), new File(['{}'], 'synthetic.json', { type: 'application/json' }));
    expect(screen.getByRole('button', { name: 'Analyze capture' })).toBeDisabled();
    await user.click(screen.getByRole('checkbox'));
    expect(screen.getByRole('button', { name: 'Analyze capture' })).toBeEnabled();
  });

  it('shows the real empty-registry refusal without presenting a winner', async () => {
    vi.mocked(api.analyzeCapture).mockRejectedValue(new Error('UNSUPPORTED_PROFILE: NO_REGISTERED_BUNDLES'));
    setup();
    const { user, file } = await chooseCapture();
    await user.click(screen.getByRole('button', { name: 'Analyze capture' }));
    expect(await screen.findByText('Automatic selection refused')).toBeInTheDocument();
    expect(screen.getByText('No analysis was run. No approved anomaly model is registered.')).toBeInTheDocument();
    expect(screen.getByText('UNSUPPORTED_PROFILE: NO_REGISTERED_BUNDLES')).not.toBeVisible();
    expect(api.analyzeCapture).toHaveBeenCalledOnce();
    expect(api.analyzeCapture).toHaveBeenCalledWith(file, 'adaptive');
    expect(screen.queryByText('Last result')).not.toBeInTheDocument();
  });

  it.each(['KEEP_CURRENT', 'VALIDATION_ONLY_DOMINANCE_RULE'])('shows a synthetic successful result and %s', async (reason) => {
    vi.mocked(api.analyzeCapture).mockResolvedValue({ analyzed: true, metric_series: 4, log_streams: 0,
      anomalies_found: 2, generated_experiments_count: 0, replaced_unapproved_count: 0,
      candidate_details: { selection: { bundle_id: 'synthetic-reference', profile: 'synthetic-profile', reason } } });
    setup();
    const { user } = await chooseCapture();
    await user.click(screen.getByRole('button', { name: 'Analyze capture' }));
    expect(await screen.findByText('Last result')).toBeInTheDocument();
    expect(screen.getByText(/2 anomaly indications/)).toBeInTheDocument();
    expect(screen.getByText('Model: synthetic-reference')).toBeInTheDocument();
    expect(screen.getByText(new RegExp(`Selection reason: ${reason}`))).toBeInTheDocument();
  });

  it('clears the previous result and confirmation when the file changes', async () => {
    vi.mocked(api.analyzeCapture).mockRejectedValue(new Error('UNSUPPORTED_PROFILE: NO_REGISTERED_BUNDLES'));
    setup();
    const { user } = await chooseCapture();
    await user.click(screen.getByRole('button', { name: 'Analyze capture' }));
    await screen.findByText('Automatic selection refused');
    await user.upload(screen.getByLabelText(/Capture file/), new File(['{}'], 'replacement.json', { type: 'application/json' }));
    await waitFor(() => expect(screen.queryByText('Automatic selection refused')).not.toBeInTheDocument());
    expect(screen.getByRole('checkbox')).not.toBeChecked();
    expect(screen.getByRole('button', { name: 'Analyze capture' })).toBeDisabled();
  });

  it('retries a failed capture with the same file and mode', async () => {
    vi.mocked(api.analyzeCapture).mockRejectedValueOnce(new Error('Synthetic service unavailable'))
      .mockResolvedValueOnce({ analyzed: true, metric_series: 1, log_streams: 0, anomalies_found: 0,
        generated_experiments_count: 0, replaced_unapproved_count: 0 });
    setup();
    const { user, file } = await chooseCapture();
    await user.click(screen.getByRole('button', { name: 'Analyze capture' }));
    await user.click(await screen.findByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('Last result')).toBeInTheDocument();
    expect(api.analyzeCapture).toHaveBeenNthCalledWith(2, file, 'adaptive');
  });

  it('explains a pending queue conflict without offering force replacement', async () => {
    vi.mocked(api.analyzeCapture).mockRejectedValue(new Error('Queue contains 1 unapproved scenario(s)'));
    setup();
    const { user } = await chooseCapture();
    await user.click(screen.getByRole('button', { name: 'Analyze capture' }));
    expect(await screen.findByText(/pending approval queue blocks capture analysis \(409\)/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /force/i })).not.toBeInTheDocument();
  });

  it('keeps the pending job and result across route remount', async () => {
    let finish!: (value: Awaited<ReturnType<typeof api.analyzeCapture>>) => void;
    vi.mocked(api.analyzeCapture).mockReturnValue(new Promise(resolve => { finish = resolve; }));
    const client = new QueryClient();
    const first = setup(client);
    const { user } = await chooseCapture();
    await user.click(screen.getByRole('button', { name: 'Analyze capture' }));
    expect(await screen.findByRole('button', { name: 'Analyzing capture…' })).toBeDisabled();
    first.unmount();
    setup(client);
    expect(screen.getByRole('button', { name: 'Analyzing capture…' })).toBeDisabled();
    finish({ analyzed: true, metric_series: 4, log_streams: 0, anomalies_found: 0,
      generated_experiments_count: 0, replaced_unapproved_count: 0,
      candidate_details: { selection: { bundle_id: 'synthetic-reference', reason: 'KEEP_CURRENT', profile: 'synthetic' } } });
    expect(await screen.findByText('Last result')).toBeInTheDocument();
    expect(screen.getByText(/From synthetic.json/)).toBeInTheDocument();
    expect(screen.getByLabelText(/Capture file/)).not.toHaveValue();
    expect(screen.getByText('Model: synthetic-reference')).toBeInTheDocument();
    expect(api.analyzeCapture).toHaveBeenCalledOnce();
  });

  it('runs the same file in selected mode only after an explicit fallback click and keeps the refusal note', async () => {
    vi.mocked(api.analyzeCapture).mockRejectedValueOnce(new Error('UNSUPPORTED_PROFILE: NO_REGISTERED_BUNDLES'))
      .mockResolvedValueOnce({ analyzed: true, metric_series: 4, log_streams: 0, anomalies_found: 0,
        generated_experiments_count: 0, replaced_unapproved_count: 0 });
    setup();
    const { user, file } = await chooseCapture();
    await user.click(screen.getByRole('button', { name: 'Analyze capture' }));
    const fallback = await screen.findByRole('button', { name: 'Run with current model' });
    expect(api.analyzeCapture).toHaveBeenCalledTimes(1);
    await user.click(fallback);
    expect(await screen.findByText('Mode used: Selected model')).toBeInTheDocument();
    expect(screen.getByText('Adaptive selection was refused; no adaptive analysis was run.')).toBeInTheDocument();
    expect(api.analyzeCapture).toHaveBeenNthCalledWith(2, file, 'selected');
  });
});
