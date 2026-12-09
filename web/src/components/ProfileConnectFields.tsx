import React, { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../lib/api';
import type { TunnelStatus } from '../lib/systemProfiles';

const input = 'mt-1 w-full rounded border border-industrial-800 bg-industrial-950 px-3 py-1.5 text-zinc-200';

type Patch = (patch: Record<string, unknown>) => void;

// Each Connect profile names its own Prometheus / Loki. When a profile leaves one empty, the server falls back
// to the old global URL (shown as the placeholder) so existing setups keep working.
export const ProfileTelemetryFields: React.FC<{
  profileId: string;
  profile: Record<string, any>;
  fallback: { prometheus: string; loki: string };
  onPatch: Patch;
}> = ({ profileId, profile, fallback, onPatch }) => {
  const [result, setResult] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const prom = String(profile.prometheus_url || '');
  const loki = String(profile.loki_url || '');
  const test = () => {
    setBusy(true);
    api.checkTelemetry({ prom_url: (prom || fallback.prometheus) || undefined, loki_url: (loki || fallback.loki) || undefined })
      .then(res => setResult(`Prometheus ${res.prometheus.connected ? 'ok' : 'failed'} · Loki ${res.loki.connected ? 'ok' : 'failed'}`))
      .catch((err: Error) => setResult(err.message))
      .finally(() => setBusy(false));
  };
  return (
    <div className="space-y-2 rounded border border-industrial-800 p-2" data-testid={`profile-telemetry-${profileId}`}>
      <div className="text-zinc-300">Telemetry</div>
      <div className="grid gap-2 md:grid-cols-2">
        <label className="block text-zinc-400">Prometheus URL
          <input aria-label={`Prometheus URL ${profileId}`} value={prom} placeholder={fallback.prometheus || 'http://127.0.0.1:9090'}
            onChange={e => onPatch({ prometheus_url: e.target.value })} className={input} />
        </label>
        <label className="block text-zinc-400">Loki URL
          <input aria-label={`Loki URL ${profileId}`} value={loki} placeholder={fallback.loki || 'http://127.0.0.1:3100'}
            onChange={e => onPatch({ loki_url: e.target.value })} className={input} />
        </label>
      </div>
      {prom.startsWith('https://') && <GatewayLogin profileId={profileId} profile={profile} onPatch={onPatch} />}
      <div className="flex flex-wrap items-center gap-2 text-[11px]">
        <button type="button" disabled={busy} onClick={test} data-testid={`profile-telemetry-test-${profileId}`}
          className="rounded border border-industrial-700 px-2 py-0.5 text-cyan-300">
          {busy ? 'Testing...' : 'Test telemetry'}
        </button>
        {!prom && !loki && (fallback.prometheus || fallback.loki) &&
          <span className="text-zinc-500">Empty fields use the old global URLs shown as placeholders.</span>}
        {result && <span className="text-zinc-300" data-testid={`profile-telemetry-result-${profileId}`}>{result}</span>}
      </div>
    </div>
  );
};

// Login for an authenticated https Prometheus (the school observer gateway). The password is sent once to
// the server's secrets file and never read back; the form only learns whether one is saved.
const GatewayLogin: React.FC<{ profileId: string; profile: Record<string, any>; onPatch: Patch }> =
  ({ profileId, profile, onPatch }) => {
    const [password, setPassword] = useState('');
    const [note, setNote] = useState<string | null>(null);
    const save = () => api.putSystemPassword(profileId, password)
      .then(() => { setPassword(''); setNote('Password saved.'); })
      .catch((err: Error) => setNote(err.message));
    return (
      <div className="space-y-2" data-testid={`profile-login-${profileId}`}>
        <div className="grid gap-2 md:grid-cols-3">
          <label className="block text-zinc-400">Username
            <input aria-label={`Prometheus username ${profileId}`} value={String(profile.prometheus_username || '')}
              onChange={e => onPatch({ prometheus_username: e.target.value })} className={input} /></label>
          <label className="block text-zinc-400">CA file (operator lab CA)
            <input aria-label={`Prometheus CA file ${profileId}`} value={String(profile.prometheus_ca_file || '')}
              placeholder="C:\lab\observer-ca.crt" onChange={e => onPatch({ prometheus_ca_file: e.target.value })} className={input} /></label>
          <label className="block text-zinc-400">TLS server name
            <input aria-label={`Prometheus TLS server name ${profileId}`} value={String(profile.prometheus_tls_server_name || '')}
              placeholder="prometheus-query.lab-obs-monolith.svc" onChange={e => onPatch({ prometheus_tls_server_name: e.target.value })} className={input} /></label>
        </div>
        {String(profile.loki_url || '').startsWith('https://') &&
          <label className="block text-zinc-400">Loki TLS server name (same login and CA)
            <input aria-label={`Loki TLS server name ${profileId}`} value={String(profile.loki_tls_server_name || '')}
              placeholder="loki-query.lab-obs-monolith.svc" onChange={e => onPatch({ loki_tls_server_name: e.target.value })} className={input} /></label>}
        <div className="flex flex-wrap items-end gap-2">
          <label className="block text-zinc-400">Password (write-only)
            <input type="password" autoComplete="new-password" aria-label={`Prometheus password ${profileId}`} value={password}
              onChange={e => setPassword(e.target.value)} className={input} /></label>
          <button type="button" disabled={!password} onClick={save} data-testid={`profile-password-save-${profileId}`}
            className="rounded border border-cyan-800 px-2 py-1 text-[11px] text-cyan-300">Save password</button>
          <span className="text-[11px] text-zinc-500">Save the profile first. Stored in the local secrets file, never shown again.</span>
          {note && <span className="text-[11px] text-zinc-300" data-testid={`profile-password-note-${profileId}`}>{note}</span>}
        </div>
      </div>
    );
  };

const hopsText = (hops: unknown) => (Array.isArray(hops) ? hops.join(', ') : '');
const hopsList = (text: string) => text.split(',').map(h => h.trim()).filter(Boolean);

// Hops are OpenSSH ProxyJump entries in order, e.g. the school gateway then the cluster master.
export const JumpHostsField: React.FC<{ profileId: string; value: unknown; onChange: (hops: string[]) => void }> =
  ({ profileId, value, onChange }) => {
    const [text, setText] = useState(hopsText(value));
    return (
      <label className="block text-zinc-400">Jump hosts (in order, comma separated: user@host[:port], at most 3)
        <input aria-label={`Jump hosts ${profileId}`} value={text} placeholder="student@gateway.example:22, admin@10.0.0.5"
          onChange={e => { setText(e.target.value); onChange(hopsList(e.target.value)); }} className={input} />
      </label>
    );
  };

// Optional OpenSSH tunnel to the Kubernetes API, for clusters only reachable through one or more SSH hops.
export const SshBastionFields: React.FC<{ profileId: string; bastion?: Record<string, any>; onChange: (next: Record<string, any>) => void }> =
  ({ profileId, bastion, onChange }) => {
    const b = { enabled: false, host: '', user: '', port: 22, identity_file: '', jump_hosts: [], remote_api_host: '127.0.0.1',
      remote_api_port: 6443, ...(bastion || {}) };
    const set = (patch: Record<string, unknown>) => onChange({ ...b, ...patch });
    return (
      <div className="space-y-2 rounded border border-industrial-800 p-2" data-testid={`k8s-bastion-${profileId}`}>
        <label className="flex items-center gap-2 text-zinc-300">
          <input type="checkbox" checked={Boolean(b.enabled)} aria-label={`SSH tunnel ${profileId}`} onChange={e => set({ enabled: e.target.checked })} />
          Reach the API through an SSH tunnel
        </label>
        {b.enabled && <>
          <div className="grid gap-2 md:grid-cols-3">
            <label className="block text-zinc-400">Last SSH host (sees the API)
              <input aria-label={`Bastion host ${profileId}`} value={String(b.host || '')} onChange={e => set({ host: e.target.value })} className={input} /></label>
            <label className="block text-zinc-400">SSH user
              <input aria-label={`Bastion user ${profileId}`} value={String(b.user || '')} onChange={e => set({ user: e.target.value })} className={input} /></label>
            <label className="block text-zinc-400">SSH port
              <input type="number" aria-label={`Bastion port ${profileId}`} value={Number(b.port) || 22} onChange={e => set({ port: Number(e.target.value) })} className={input} /></label>
          </div>
          <JumpHostsField profileId={profileId} value={b.jump_hosts} onChange={jump_hosts => set({ jump_hosts })} />
          <div className="grid gap-2 md:grid-cols-3">
            <label className="block text-zinc-400">Key path
              <input aria-label={`Bastion key ${profileId}`} value={String(b.identity_file || '')} onChange={e => set({ identity_file: e.target.value })} className={input} /></label>
            <label className="block text-zinc-400">API host seen from the last hop
              <input aria-label={`Bastion API host ${profileId}`} value={String(b.remote_api_host || '')} onChange={e => set({ remote_api_host: e.target.value })} className={input} /></label>
            <label className="block text-zinc-400">API port
              <input type="number" aria-label={`Bastion API port ${profileId}`} value={Number(b.remote_api_port) || 6443} onChange={e => set({ remote_api_port: Number(e.target.value) })} className={input} /></label>
          </div>
        </>}
      </div>
    );
  };

const ago = (seconds?: number | null) => {
  if (!seconds) return '';
  const s = Math.max(0, Math.round(Date.now() / 1000 - seconds));
  return s < 60 ? `${s}s ago` : `${Math.floor(s / 60)}m ago`;
};

const minutes = (seconds: number) => (seconds < 60 ? `${seconds}s` : `${Math.floor(seconds / 60)}m ${seconds % 60}s`);

// What the tunnel is doing right now. Polls only while this profile's tunnel is turned on.
export const TunnelStatusLine: React.FC<{ profileId: string }> = ({ profileId }) => {
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const { data } = useQuery({ queryKey: ['tunnels'], queryFn: api.listTunnels, refetchInterval: 5000 });
  const row: TunnelStatus | undefined = data?.tunnels.find(t => t.profile_id === profileId);
  const act = (call: (id: string) => Promise<TunnelStatus>) => {
    setBusy(true);
    setNote(null);
    call(profileId)
      .catch((err: Error) => setNote(err.message))
      .finally(() => { setBusy(false); queryClient.invalidateQueries({ queryKey: ['tunnels'] }); });
  };
  const state = busy && row?.state !== 'up' ? 'connecting' : row?.state;
  const colour = state === 'up' ? 'text-emerald-300' : state === 'failed' ? 'text-rose-300' : state === 'connecting' ? 'text-amber-300' : 'text-zinc-400';
  let detail = '';
  if (!row) detail = 'Save the profile to see the tunnel.';
  else if (state === 'up') {
    detail = `${(row.ports?.length ? row.ports : [row.local_port]).map(p => `127.0.0.1:${p}`).join(', ')} · opened ${ago(row.opened_at)} · last used ${ago(row.last_used)}`
      + (row.in_use ? ` · in use by ${row.in_use} request(s)` : row.closes_in_seconds != null ? ` · closes in ${minutes(row.closes_in_seconds)}` : '');
  } else if (state === 'idle') detail = 'Opens on Test or Analyze, or with Open now.';
  else if (state === 'failed') detail = row.error || 'Failed.';
  return (
    <div className="flex flex-wrap items-center gap-2 text-[11px]" data-testid={`tunnel-status-${profileId}`}>
      <span className={`font-semibold ${colour}`}>Tunnel: {state || 'not saved'}</span>
      <span className="text-zinc-400">{detail}</span>
      {row && state !== 'up' && (
        <button type="button" disabled={busy} onClick={() => act(api.openTunnel)} data-testid={`tunnel-open-${profileId}`}
          className="rounded border border-industrial-700 px-2 py-0.5 text-cyan-300">Open now</button>)}
      {row && state === 'up' && (
        <button type="button" disabled={busy || Boolean(row.in_use)} onClick={() => act(api.closeTunnel)} data-testid={`tunnel-close-${profileId}`}
          className="rounded border border-industrial-700 px-2 py-0.5 text-zinc-300">Close</button>)}
      {note && <span className="text-rose-300" data-testid={`tunnel-note-${profileId}`}>{note}</span>}
    </div>
  );
};

// On-demand OpenSSH tunnel of a Bare Metal profile: logs in with the hostname, user, key and jump hosts above and
// forwards the Prometheus (and Loki) URL's local port to the same service on that host.
export const HostTunnelFields: React.FC<{ profileId: string; tunnel?: Record<string, any>; onChange: (next: Record<string, any>) => void }> =
  ({ profileId, tunnel, onChange }) => {
    const t = { enabled: false, idle_minutes: 5, prometheus_port: 9090, loki_port: 3101, ...(tunnel || {}) };
    const set = (patch: Record<string, unknown>) => onChange({ ...t, ...patch });
    return (
      <div className="space-y-2 rounded border border-industrial-800 p-2" data-testid={`host-tunnel-${profileId}`}>
        <label className="flex items-center gap-2 text-zinc-300">
          <input type="checkbox" checked={Boolean(t.enabled)} aria-label={`Host tunnel ${profileId}`} onChange={e => set({ enabled: e.target.checked })} />
          Open an SSH tunnel to this host&apos;s Prometheus when needed
        </label>
        {t.enabled && <>
          <p className="text-[11px] text-zinc-500">
            AIO runs <code>ssh -N -L</code> with the hostname, user, key path and jump hosts above, forwarding the Prometheus
            URL&apos;s port (and the Loki URL&apos;s, if set) to 127.0.0.1 on the host. The host key must already be trusted
            (connect once with ssh). It closes after the idle minutes.
          </p>
          <div className="grid gap-2 md:grid-cols-3">
            <label className="block text-zinc-400">Prometheus port on the host
              <input type="number" min={1} max={65535} aria-label={`Host tunnel Prometheus port ${profileId}`} value={Number(t.prometheus_port) || 9090}
                onChange={e => set({ prometheus_port: Number(e.target.value) })} className={input} /></label>
            <label className="block text-zinc-400">Loki query port on the host (used when the Loki URL is set)
              <input type="number" min={1} max={65535} aria-label={`Host tunnel Loki port ${profileId}`} value={Number(t.loki_port) || 3101}
                onChange={e => set({ loki_port: Number(e.target.value) })} className={input} /></label>
            <label className="block text-zinc-400">Close after idle (minutes)
              <input type="number" min={1} max={60} aria-label={`Host tunnel idle minutes ${profileId}`} value={Number(t.idle_minutes) || 5}
                onChange={e => set({ idle_minutes: Number(e.target.value) })} className={input} /></label>
          </div>
          <TunnelStatusLine profileId={profileId} />
        </>}
      </div>
    );
  };

const splitNames = (text: string) => text.split(',').map(s => s.trim()).filter(Boolean);

// Where Analyze → Environment preparation lets Chaos Mesh act on this cluster. Empty keeps the chart defaults.
export const MeshScopeFields: React.FC<{ profileId: string; mesh?: Record<string, any>; onChange: (next: Record<string, any>) => void }> =
  ({ profileId, mesh, onChange }) => {
    const m = { namespaces: [] as string[], daemon_nodes: [] as string[], ...(mesh || {}) };
    const [nsText, setNsText] = React.useState((m.namespaces || []).join(', '));
    const [nodeText, setNodeText] = React.useState((m.daemon_nodes || []).join(', '));
    return (
      <div className="space-y-2 rounded border border-industrial-800 p-2" data-testid={`mesh-scope-${profileId}`}>
        <p className="text-zinc-300">Chaos Mesh scope (used by Prepare Environment)</p>
        <p className="text-[11px] text-zinc-500">
          Namespaces: the controller acts only there (Prepare marks them). Daemon nodes: chaos-daemon runs only there.
          Empty means the whole cluster. Profiles on the same cluster share one Chaos Mesh, set up by whichever prepares
          first: list every namespace it should cover.
        </p>
        <div className="grid gap-2 md:grid-cols-2">
          <label className="block text-zinc-400">Namespaces (comma separated)
            <input aria-label={`Mesh namespaces ${profileId}`} value={nsText} placeholder="lab-monolith"
              onChange={e => { setNsText(e.target.value); onChange({ ...m, namespaces: splitNames(e.target.value) }); }}
              className={input} /></label>
          <label className="block text-zinc-400">Daemon nodes (comma separated)
            <input aria-label={`Mesh daemon nodes ${profileId}`} value={nodeText} placeholder="node4"
              onChange={e => { setNodeText(e.target.value); onChange({ ...m, daemon_nodes: splitNames(e.target.value) }); }}
              className={input} /></label>
        </div>
      </div>
    );
  };

// On-demand SSH tunnel to the profile's in-cluster Prometheus. Passwords stay in the login file on this PC;
// the form only holds its path.
export const ProfileTunnelFields: React.FC<{ profileId: string; tunnel?: Record<string, any>; onChange: (next: Record<string, any>) => void }> =
  ({ profileId, tunnel, onChange }) => {
    const t = { enabled: false, login_file: '', node: 'master', idle_minutes: 5, observer_namespace: '',
      observer_service: 'prometheus-query', observer_port: 443, loki_service: 'loki-query', loki_port: 443, ...(tunnel || {}) };
    const set = (patch: Record<string, unknown>) => onChange({ ...t, ...patch });
    return (
      <div className="space-y-2 rounded border border-industrial-800 p-2" data-testid={`profile-tunnel-${profileId}`}>
        <label className="flex items-center gap-2 text-zinc-300">
          <input type="checkbox" checked={Boolean(t.enabled)} aria-label={`Observer tunnel ${profileId}`} onChange={e => set({ enabled: e.target.checked })} />
          Open an SSH tunnel to the observer when needed
        </label>
        {t.enabled && <>
          <p className="text-[11px] text-zinc-500">
            AIO logs in through the jump host with the passwords in the login file, then forwards the observer Service to the
            Prometheus URL's port above. It closes after the idle minutes. Nothing is started on the servers.
          </p>
          <div className="grid gap-2 md:grid-cols-3">
            <label className="block text-zinc-400">SSH login file (JSON: jump_host, nodes)
              <input aria-label={`Tunnel login file ${profileId}`} value={String(t.login_file || '')} placeholder="H:\lab\school-creds.json"
                onChange={e => set({ login_file: e.target.value })} className={input} /></label>
            <label className="block text-zinc-400">Node in the login file
              <input aria-label={`Tunnel node ${profileId}`} value={String(t.node || '')} onChange={e => set({ node: e.target.value })} className={input} /></label>
            <label className="block text-zinc-400">Close after idle (minutes)
              <input type="number" min={1} max={60} aria-label={`Tunnel idle minutes ${profileId}`} value={Number(t.idle_minutes) || 5}
                onChange={e => set({ idle_minutes: Number(e.target.value) })} className={input} /></label>
          </div>
          <div className="grid gap-2 md:grid-cols-3">
            <label className="block text-zinc-400">Observer namespace
              <input aria-label={`Tunnel namespace ${profileId}`} value={String(t.observer_namespace || '')} placeholder="lab-obs-monolith"
                onChange={e => set({ observer_namespace: e.target.value })} className={input} /></label>
            <label className="block text-zinc-400">Prometheus Service
              <input aria-label={`Tunnel service ${profileId}`} value={String(t.observer_service || '')}
                onChange={e => set({ observer_service: e.target.value })} className={input} /></label>
            <label className="block text-zinc-400">Service port
              <input type="number" aria-label={`Tunnel service port ${profileId}`} value={Number(t.observer_port) || 443}
                onChange={e => set({ observer_port: Number(e.target.value) })} className={input} /></label>
          </div>
          <div className="grid gap-2 md:grid-cols-3">
            <label className="block text-zinc-400">Loki Service (forwarded to the Loki URL&apos;s port; empty = off)
              <input aria-label={`Tunnel Loki service ${profileId}`} value={String(t.loki_service ?? '')}
                onChange={e => set({ loki_service: e.target.value })} className={input} /></label>
            <label className="block text-zinc-400">Loki Service port
              <input type="number" aria-label={`Tunnel Loki port ${profileId}`} value={Number(t.loki_port) || 443}
                onChange={e => set({ loki_port: Number(e.target.value) })} className={input} /></label>
          </div>
          <TunnelStatusLine profileId={profileId} />
        </>}
      </div>
    );
  };
