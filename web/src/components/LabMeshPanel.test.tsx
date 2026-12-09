import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { LabMeshPanel } from './LabMeshPanel';

vi.mock('../lib/api', () => ({
  api: {
    getLabMeshStatus: vi.fn(),
    prepareLabMesh: vi.fn(),
    teardownLabMesh: vi.fn(),
  },
}));

import { api } from '../lib/api';

function renderPanel(system?: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <LabMeshPanel system={system} />
    </QueryClientProvider>
  );
}

describe('LabMeshPanel', () => {
  beforeEach(() => {
    vi.mocked(api.getLabMeshStatus).mockResolvedValue({
      state: 'absent',
      chart: 'chaos-mesh/chaos-mesh',
      chart_version: '2.6.3',
      auto_approve: false,
      auto_inject: false,
      can_prepare: true,
      can_teardown: false,
      active_run: false,
      run_claimed: false,
    });
    vi.mocked(api.prepareLabMesh).mockResolvedValue({
      prepared: true,
      auto_approved: false,
      auto_injected: false,
      session: { state: 'ready' },
    });
    vi.mocked(api.teardownLabMesh).mockResolvedValue({
      torn_down: true,
      foreign_deleted: false,
      crds_retained: true,
      session: { state: 'absent' },
    });
  });

  it('reads and prepares the chosen Kubernetes profile', async () => {
    const user = userEvent.setup();
    renderPanel('e4160290662c');
    await user.click(await screen.findByTestId('lab-mesh-prepare'));
    await screen.findByTestId('lab-mesh-prepare-result');
    expect(api.getLabMeshStatus).toHaveBeenCalledWith('e4160290662c');
    expect(api.prepareLabMesh).toHaveBeenCalledWith('e4160290662c');
  });

  it('renders Prepare and End Lab controls', async () => {
    renderPanel();
    expect(await screen.findByTestId('lab-mesh-panel')).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByTestId('lab-mesh-state')).toHaveTextContent('absent')
    );
    expect(screen.getByTestId('lab-mesh-prepare')).toBeEnabled();
    expect(screen.getByTestId('lab-mesh-teardown')).toBeDisabled();
  });

  it('enables End Lab when session ready', async () => {
    vi.mocked(api.getLabMeshStatus).mockResolvedValue({
      state: 'ready',
      chart_version: '2.6.3',
      can_prepare: true,
      can_teardown: true,
      active_run: false,
    });
    renderPanel();
    await waitFor(() =>
      expect(screen.getByTestId('lab-mesh-state')).toHaveTextContent('ready')
    );
    expect(screen.getByTestId('lab-mesh-teardown')).toBeEnabled();
  });

  it('shows preparing and disables actions while busy', async () => {
    vi.mocked(api.getLabMeshStatus).mockResolvedValue({
      state: 'preparing',
      can_prepare: false,
      can_teardown: false,
    });
    renderPanel();
    await waitFor(() =>
      expect(screen.getByTestId('lab-mesh-state')).toHaveTextContent('preparing')
    );
    expect(screen.getByTestId('lab-mesh-prepare')).toBeDisabled();
    expect(screen.getByTestId('lab-mesh-teardown')).toBeDisabled();
  });

  it('shows needs_recovery error from backend status', async () => {
    vi.mocked(api.getLabMeshStatus).mockResolvedValue({
      state: 'needs_recovery',
      error: 'install reported success but not ready: ownership',
      can_prepare: true,
      can_teardown: true,
    });
    renderPanel();
    await waitFor(() =>
      expect(screen.getByTestId('lab-mesh-state')).toHaveTextContent('needs_recovery')
    );
    expect(screen.getByTestId('lab-mesh-error')).toHaveTextContent('ownership');
  });

  it('prepare does not auto-approve or inject', async () => {
    const user = userEvent.setup();
    renderPanel();
    await screen.findByTestId('lab-mesh-prepare');
    await user.click(screen.getByTestId('lab-mesh-prepare'));
    await waitFor(() => expect(api.prepareLabMesh).toHaveBeenCalledTimes(1));
    const result = await screen.findByTestId('lab-mesh-prepare-result');
    expect(result).toHaveTextContent('auto_approved=false');
    expect(result).toHaveTextContent('auto_injected=false');
  });

  it('blocks End Lab when active_run from backend', async () => {
    vi.mocked(api.getLabMeshStatus).mockResolvedValue({
      state: 'ready',
      can_prepare: false,
      can_teardown: false,
      active_run: true,
      run_claimed: true,
    });
    renderPanel();
    await waitFor(() =>
      expect(screen.getByTestId('lab-mesh-state')).toHaveTextContent('ready')
    );
    expect(screen.getByTestId('lab-mesh-teardown')).toBeDisabled();
    expect(screen.getByTestId('lab-mesh-active-run')).toBeInTheDocument();
  });

  it('does not claim teardown complete when session still needs_recovery', async () => {
    const user = userEvent.setup();
    vi.mocked(api.getLabMeshStatus).mockResolvedValue({
      state: 'ready',
      can_prepare: true,
      can_teardown: true,
    });
    vi.mocked(api.teardownLabMesh).mockResolvedValue({
      torn_down: false,
      foreign_deleted: false,
      crds_retained: true,
      session: { state: 'needs_recovery', error: 'foreign crs' },
    });
    renderPanel();
    await waitFor(() => expect(screen.getByTestId('lab-mesh-teardown')).toBeEnabled());
    await user.click(screen.getByTestId('lab-mesh-teardown'));
    const result = await screen.findByTestId('lab-mesh-teardown-result');
    expect(result).toHaveAttribute('data-complete', 'false');
    expect(result).toHaveTextContent('incomplete');
  });

  it('shows prepare API error and does not fake success', async () => {
    const user = userEvent.setup();
    vi.mocked(api.prepareLabMesh).mockRejectedValue(new Error('409: active run claim'));
    renderPanel();
    await screen.findByTestId('lab-mesh-prepare');
    await user.click(screen.getByTestId('lab-mesh-prepare'));
    expect(await screen.findByTestId('lab-mesh-prepare-error')).toHaveTextContent(
      'active run claim'
    );
    expect(screen.queryByTestId('lab-mesh-prepare-result')).not.toBeInTheDocument();
  });

  it('reload remount fetches status from backend (no stale local ready)', async () => {
    vi.mocked(api.getLabMeshStatus).mockResolvedValue({
      state: 'ready',
      can_teardown: true,
      can_prepare: true,
    });
    const first = renderPanel();
    await waitFor(() =>
      expect(screen.getByTestId('lab-mesh-state')).toHaveTextContent('ready')
    );
    first.unmount();
    vi.mocked(api.getLabMeshStatus).mockResolvedValue({
      state: 'absent',
      can_prepare: true,
      can_teardown: false,
    });
    renderPanel();
    await waitFor(() =>
      expect(screen.getByTestId('lab-mesh-state')).toHaveTextContent('absent')
    );
    expect(api.getLabMeshStatus).toHaveBeenCalled();
  });

  it('double-click prepare only fires one mutation while pending', async () => {
    const user = userEvent.setup();
    type PrepRes = Awaited<ReturnType<typeof api.prepareLabMesh>>;
    let release!: (value: PrepRes) => void;
    const held = new Promise<PrepRes>((resolve) => {
      release = resolve;
    });
    vi.mocked(api.prepareLabMesh).mockReturnValue(held);
    renderPanel();
    const btn = await screen.findByTestId('lab-mesh-prepare');
    await user.click(btn);
    await waitFor(() => expect(btn).toBeDisabled());
    await user.click(btn);
    expect(api.prepareLabMesh).toHaveBeenCalledTimes(1);
    release({
      prepared: true,
      auto_approved: false,
      auto_injected: false,
      session: { state: 'ready' },
    });
  });

  it('disables End lab when the live binding is unavailable', async () => {
    vi.mocked(api.getLabMeshStatus).mockResolvedValue({
      state: 'unavailable',
      can_prepare: false,
      can_teardown: false,
      binding: { available: false, reasons: ['helm executable not found'] },
    });
    renderPanel();
    expect(await screen.findByTestId('lab-mesh-binding')).toHaveTextContent(
      'helm executable not found'
    );
    expect(screen.getByTestId('lab-mesh-teardown')).toBeDisabled();
    expect(screen.getByTestId('lab-mesh-prepare')).toBeDisabled();
  });
});
