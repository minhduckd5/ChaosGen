import React, { useState } from 'react';
import { api } from '../lib/api';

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
