import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { HostTunnelFields, ProfileTunnelFields } from './ProfileConnectFields';

vi.mock('../lib/api', () => ({
  api: { listTunnels: vi.fn(), openTunnel: vi.fn(), closeTunnel: vi.fn(), putSystemPassword: vi.fn(), checkTelemetry: vi.fn() },
}));

import { api } from '../lib/api';

const ID = 'p1';

function renderFields(tunnel: Record<string, unknown>, onChange = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ProfileTunnelFields profileId={ID} tunnel={tunnel} onChange={onChange} />
    </QueryClientProvider>
  );
  return onChange;
}

describe('ProfileTunnelFields', () => {
  beforeEach(() => {
    vi.mocked(api.listTunnels).mockReset();
    vi.mocked(api.openTunnel).mockReset();
    vi.mocked(api.closeTunnel).mockReset();
  });

  it('hides the settings and does not poll until the tunnel is turned on', async () => {
    const onChange = renderFields({ enabled: false });
    expect(screen.queryByLabelText(`Tunnel login file ${ID}`)).toBeNull();
    expect(api.listTunnels).not.toHaveBeenCalled();
    await userEvent.click(screen.getByLabelText(`Observer tunnel ${ID}`));
    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ enabled: true, node: 'master', idle_minutes: 5, observer_port: 443 }));
  });

  it('shows an idle tunnel and opens it on request', async () => {
    vi.mocked(api.listTunnels).mockResolvedValue({ tunnels: [{ profile_id: ID, state: 'idle', idle_minutes: 5 }] });
    vi.mocked(api.openTunnel).mockResolvedValue({ profile_id: ID, state: 'up' });
    renderFields({ enabled: true, login_file: 'C:/lab/login.json', observer_namespace: 'lab-obs-monolith' });
    await waitFor(() => expect(screen.getByTestId(`tunnel-status-${ID}`).textContent).toContain('Tunnel: idle'));
    await userEvent.click(screen.getByTestId(`tunnel-open-${ID}`));
    expect(api.openTunnel).toHaveBeenCalledWith(ID);
  });

  it('shows ports, idle countdown and failure reasons', async () => {
    const now = Math.floor(Date.now() / 1000);
    vi.mocked(api.listTunnels).mockResolvedValue({ tunnels: [{ profile_id: ID, state: 'up', local_port: 19090, opened_at: now - 120,
      last_used: now - 30, in_use: 0, closes_in_seconds: 270, idle_minutes: 5 }] });
    renderFields({ enabled: true });
    await waitFor(() => expect(screen.getByTestId(`tunnel-status-${ID}`).textContent).toContain('127.0.0.1:19090'));
    const text = screen.getByTestId(`tunnel-status-${ID}`).textContent || '';
    expect(text).toContain('opened 2m ago');
    expect(text).toContain('closes in 4m 30s');
    expect(screen.getByTestId(`tunnel-close-${ID}`)).toBeTruthy();
  });

  it('shows why a tunnel failed', async () => {
    vi.mocked(api.listTunnels).mockResolvedValue({ tunnels: [{ profile_id: ID, state: 'failed', error: 'The jump host refused the login.' }] });
    renderFields({ enabled: true });
    await waitFor(() => expect(screen.getByTestId(`tunnel-status-${ID}`).textContent).toContain('refused the login'));
  });
});

describe('HostTunnelFields', () => {
  beforeEach(() => vi.mocked(api.listTunnels).mockReset());

  it('defaults to Prometheus 9090 on the host and shows the shared status line once on', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const onChange = vi.fn();
    const { rerender } = render(
      <QueryClientProvider client={client}><HostTunnelFields profileId={ID} tunnel={{ enabled: false }} onChange={onChange} /></QueryClientProvider>
    );
    expect(api.listTunnels).not.toHaveBeenCalled();
    await userEvent.click(screen.getByLabelText(`Host tunnel ${ID}`));
    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ enabled: true, prometheus_port: 9090, loki_port: 3101, idle_minutes: 5 }));
    vi.mocked(api.listTunnels).mockResolvedValue({ tunnels: [{ profile_id: ID, state: 'failed', error: 'Local port 19090 is already in use by another program.' }] });
    rerender(
      <QueryClientProvider client={client}><HostTunnelFields profileId={ID} tunnel={{ enabled: true }} onChange={onChange} /></QueryClientProvider>
    );
    await waitFor(() => expect(screen.getByTestId(`tunnel-status-${ID}`).textContent).toContain('already in use'));
  });
});
