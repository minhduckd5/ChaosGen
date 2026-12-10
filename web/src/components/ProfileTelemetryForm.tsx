import React from 'react';
import { useMutation } from '@tanstack/react-query';
import { api } from '../lib/api';
import UI from '../generated/ui-constants.json';
import type { SystemProfile } from '../lib/systemProfiles';

// Analysis setup of a Bare Metal or Kubernetes Connect profile: the fields Analyze > Live analysis reads.
// Mirrors HostTelemetrySettings in chaosgen/config/settings.py; the server validates on use.
export type HostFault = 'cpu' | 'memory' | 'kill' | 'stop' | 'latency' | 'loss' | 'partition' | 'db_block' | 'db_pause' | 'db_stop' | 'heap' | 'load' | 'load_ramp' | 'vm_stop';
/** From FAULTS in chaosgen/evaluation/host_fault_plan.py, through the generated file. */
export const HOST_FAULTS = UI.host_faults as HostFault[];
export interface HostTelemetryUnit {
  // container: cAdvisor metrics of a Kubernetes workload's containers, whatever runtime it uses (Kubernetes only).
  name: string; resources: 'node_exporter' | 'jvm_actuator' | 'container'; job: string; instance: string; namespace?: string;
  workload?: string;
  // Bare Metal fault target; a unit stays protected with no faults until these are set.
  ssh_host?: string; service?: string; role?: 'target' | 'protected'; allowed_faults?: HostFault[];
}
// nginx_alloy: Alloy's counters and latency histogram from an nginx access log (Bare Metal only).
export type HostEntryKind = 'micrometer_http' | 'nginx_alloy';
export interface HostTelemetryEntry { name: string; kind?: HostEntryKind; job: string; instance: string; namespace?: string; exclude_uri: string; upstream?: string }
export interface HostTelemetryAccessLog {
  name: string; namespace?: string; container?: string; host?: string; service?: string; status_field: string; entry_point: string;
}
export interface HostTelemetry {
  enabled: boolean;
  scrape_interval_seconds: number;
  rate_window: '1m' | '2m' | '5m';
  retention_days: number;
  baseline_hours: number;
  error_floor_per_minute: number;
  slo_latency_p95_ms?: number | null;
  slo_errors_per_minute?: number | null;
  units: HostTelemetryUnit[];
  entry_points: HostTelemetryEntry[];
  access_logs: HostTelemetryAccessLog[];
  blind_spots: string[];
  max_fault_seconds?: number;
}

export const DEFAULT_HOST_TELEMETRY: HostTelemetry = {
  enabled: false, scrape_interval_seconds: 15, rate_window: '1m',
  retention_days: 7, baseline_hours: 2, error_floor_per_minute: 0.5, units: [], entry_points: [], access_logs: [], blind_spots: [],
};

type Driver = 'host' | 'kubernetes';

const input = 'mt-1 w-full rounded border border-industrial-800 bg-industrial-950 px-3 py-1.5 text-zinc-200';
const small = 'mt-1 w-full rounded border border-industrial-800 bg-industrial-950 px-2 py-1 text-zinc-200';
const row = 'grid grid-cols-2 items-end gap-2 md:grid-cols-[1fr_1fr_1fr_1fr_auto]';

function Num({ label, value, onChange, step = 1 }: { label: string; value: number; onChange: (v: number) => void; step?: number }) {
  return (
    <label className="block text-zinc-400">{label}
      <input type="number" step={step} value={Number.isFinite(value) ? value : ''} onChange={e => onChange(Number(e.target.value))} className={input} />
    </label>
  );
}

/** A number the operator may leave empty: empty is sent as null, meaning off. */
function Optional({ label, value, onChange, step = 1, title }: { label: string; value?: number | null;
  onChange: (v: number | null) => void; step?: number; title?: string }) {
  return (
    <label className="block text-zinc-400" title={title}>{label}
      <input type="number" step={step} min={0} value={value ?? ''} placeholder="off"
        onChange={e => onChange(e.target.value === '' ? null : Number(e.target.value))} className={input} />
    </label>
  );
}

function Cell({ label, aria, value, placeholder, onChange }: { label: string; aria: string; value?: string; placeholder?: string; onChange: (v: string) => void }) {
  return (
    <label className="block text-[11px] text-zinc-400">{label}
      <input aria-label={aria} value={value || ''} placeholder={placeholder} onChange={e => onChange(e.target.value)} className={small} />
    </label>
  );
}

export const ProfileTelemetryForm: React.FC<{
  profileId: string;
  driver?: Driver;
  value?: Partial<HostTelemetry>;
  status?: SystemProfile;
  onChange: (next: HostTelemetry) => void;
}> = ({ profileId, driver = 'host', value, status, onChange }) => {
  const k8s = driver === 'kubernetes';
  const t: HostTelemetry = { ...DEFAULT_HOST_TELEMETRY, ...(value || {}) };
  const probe = useMutation({ mutationFn: () => api.testSystemProfile(profileId) });
  const set = (patch: Partial<HostTelemetry>) => onChange({ ...t, ...patch });
  const setUnit = (i: number, patch: Partial<HostTelemetryUnit>) =>
    set({ units: t.units.map((u, j) => (j === i ? { ...u, ...patch } : u)) });
  const setEntry = (i: number, patch: Partial<HostTelemetryEntry>) =>
    set({ entry_points: t.entry_points.map((e, j) => (j === i ? { ...e, ...patch } : e)) });
  const setLog = (i: number, patch: Partial<HostTelemetryAccessLog>) =>
    set({ access_logs: t.access_logs.map((a, j) => (j === i ? { ...a, ...patch } : a)) });

  return (
    <div className="space-y-2 rounded border border-industrial-800 p-2" data-testid={`host-telemetry-${profileId}`}>
      {status?.collector === 'builtin_boutique' && <p className="text-[11px] text-cyan-300" data-testid={`host-telemetry-linked-${profileId}`}>
        This profile&apos;s Prometheus is the pinned Boutique lab source, so Analyze already lists it and reads it with the
        built-in Boutique collector. The setup below is not needed and its units are not used.</p>}
      <label className="flex items-center gap-2 text-zinc-300">
        <input type="checkbox" checked={t.enabled} aria-label={`Use for live evidence analysis ${profileId}`}
          onChange={e => set({ enabled: e.target.checked })} />
        Use for Analyze &gt; Live analysis (read-only Prometheus queries)
      </label>
      {t.enabled && <>
        {status && status.collector !== 'builtin_boutique' && <p className={`text-[11px] ${status.status === 'ready' ? 'text-emerald-300' : 'text-amber-300'}`}
          data-testid={`host-telemetry-status-${profileId}`}>
          {status.status === 'ready' ? 'Ready for live analysis (saved settings).' : `Not usable yet: ${status.problem}`}
        </p>}
        {status?.status === 'ready' && status.collector !== 'builtin_boutique' && <div className="flex flex-wrap items-center gap-2 text-[11px]">
          <button type="button" className="rounded border border-industrial-700 px-2 py-0.5 text-cyan-300"
            disabled={probe.isPending} onClick={() => probe.mutate()} data-testid={`host-telemetry-test-${profileId}`}>
            {probe.isPending ? 'Testing...' : t.access_logs.length ? 'Test Prometheus and Loki' : 'Test Prometheus'}
          </button>
          <span className="text-zinc-500">Uses the saved settings: Save first after editing.</span>
          {probe.error && <span role="alert" className="text-amber-300">{(probe.error as Error).message}</span>}
          {probe.data && <span data-testid={`host-telemetry-test-result-${profileId}`}
            className={probe.data.ok ? 'text-emerald-300' : 'text-amber-300'}>
            {probe.data.targets.map(r => `${r.name}: ${r.status.replace('_', ' ')}`).join(' · ')}
          </span>}
        </div>}
        <p className="text-[11px] text-zinc-500">
          Reads this profile&apos;s Prometheus URL (Telemetry above), which must be a local tunnel.{' '}
          {k8s
            ? <>For a school observer: <code>kubectl -n lab-obs-monolith port-forward svc/prometheus-query 19443:443</code>,
              then https://127.0.0.1:19443 with the gateway login and the TLS server name.</>
            : <>Turn on the SSH tunnel below, or open one by hand, e.g. <code>ssh -N -L 19090:127.0.0.1:9090 user@observer</code>, then http://127.0.0.1:19090.</>}
        </p>
        <div className="grid grid-cols-2 gap-2 md:grid-cols-5">
          <Num label="Scrape interval (s)" value={t.scrape_interval_seconds} onChange={v => set({ scrape_interval_seconds: v })} />
          <label className="block text-zinc-400">Rate window
            <select value={t.rate_window} onChange={e => set({ rate_window: e.target.value as HostTelemetry['rate_window'] })} className={input}>
              {['1m', '2m', '5m'].map(w => <option key={w} value={w}>{w}</option>)}
            </select>
          </label>
          <Num label="Retention (days)" value={t.retention_days} onChange={v => set({ retention_days: v })} />
          <Num label="Baseline (hours)" value={t.baseline_hours} onChange={v => set({ baseline_hours: v })} />
          <Num label="Error floor (per min)" value={t.error_floor_per_minute} step={0.1} onChange={v => set({ error_floor_per_minute: v })} />
          <Optional label="SLO latency p95 (ms)" value={t.slo_latency_p95_ms} onChange={v => set({ slo_latency_p95_ms: v })}
            title="Fixed limit, used whatever the baseline says. Empty: off." />
          <Optional label="SLO errors (per min)" value={t.slo_errors_per_minute} step={0.1} onChange={v => set({ slo_errors_per_minute: v })}
            title="Fixed limit on 5xx, used whatever the baseline says. Empty: off." />
        </div>

        <div className="flex items-center justify-between text-zinc-300">
          <span>{k8s ? 'Units (one app in a namespace: its JVM metrics by job label, or its containers by workload name, any runtime)'
            : 'Units (a host or one JVM, matched by exact job and instance labels)'}</span>
          <button type="button" className="rounded border border-cyan-800 px-2 py-0.5 text-[11px] text-cyan-300"
            onClick={() => set({ units: [...t.units, { name: '', resources: k8s ? 'jvm_actuator' : 'node_exporter', job: '', instance: '', namespace: '' }] })}>
            Add unit
          </button>
        </div>
        {t.units.map((u, i) => (
          <div key={i} className={row} data-testid={`host-unit-${profileId}-${i}`}>
            <Cell label="Name" aria={`Unit name ${i}`} value={u.name} placeholder={k8s ? 'petclinic' : 'backend-jvm'} onChange={v => setUnit(i, { name: v })} />
            {k8s
              ? <Cell label="namespace" aria={`Unit namespace ${i}`} value={u.namespace} placeholder="lab-monolith" onChange={v => setUnit(i, { namespace: v })} />
              : <label className="block text-[11px] text-zinc-400">Metrics
                  <select aria-label={`Unit metrics ${i}`} value={u.resources} onChange={e => setUnit(i, { resources: e.target.value as HostTelemetryUnit['resources'] })} className={small}>
                    <option value="node_exporter">host (node_exporter)</option>
                    <option value="jvm_actuator">JVM (Spring actuator)</option>
                  </select></label>}
            {k8s && <label className="block text-[11px] text-zinc-400">Metrics
              <select aria-label={`Unit metrics ${i}`} value={u.resources === 'container' ? 'container' : 'jvm_actuator'} className={small}
                onChange={e => setUnit(i, { resources: e.target.value as HostTelemetryUnit['resources'] })}>
                <option value="jvm_actuator">JVM (Spring actuator)</option>
                <option value="container">containers (cAdvisor, any runtime)</option>
              </select></label>}
            {u.resources === 'container'
              ? <Cell label="workload" aria={`Unit workload ${i}`} value={u.workload} placeholder="cartservice" onChange={v => setUnit(i, { workload: v })} />
              : <>
                <Cell label="job" aria={`Unit job ${i}`} value={u.job} placeholder={k8s ? 'app' : 'nodes'} onChange={v => setUnit(i, { job: v })} />
                <Cell label={k8s ? 'instance (optional)' : 'instance'} aria={`Unit instance ${i}`} value={u.instance}
                  placeholder={k8s ? '' : '10.0.0.1:9100'} onChange={v => setUnit(i, { instance: v })} />
              </>}
            <button type="button" className="text-[11px] text-rose-400" onClick={() => set({ units: t.units.filter((_, j) => j !== i) })}>Remove</button>
            {!k8s && <fieldset className="col-span-full grid grid-cols-2 items-end gap-2 md:grid-cols-[1fr_1fr_auto_2fr]"
              data-testid={`host-unit-faults-${profileId}-${i}`}>
              <Cell label="SSH host (faults)" aria={`Unit SSH host ${i}`} value={u.ssh_host} placeholder="10.50.1.231" onChange={v => setUnit(i, { ssh_host: v })} />
              <Cell label="systemd service" aria={`Unit service ${i}`} value={u.service} placeholder="petclinic.service" onChange={v => setUnit(i, { service: v })} />
              <label className="block text-[11px] text-zinc-400">Role
                <select aria-label={`Unit role ${i}`} value={u.role ?? 'protected'} className={small}
                  onChange={e => setUnit(i, { role: e.target.value as 'target' | 'protected',
                    ...(e.target.value === 'protected' ? { allowed_faults: [] } : {}) })}>
                  <option value="protected">protected</option>
                  <option value="target">target</option>
                </select></label>
              <div className="flex flex-wrap gap-2 text-[11px] text-zinc-400" role="group" aria-label={`Unit allowed faults ${i}`}>
                {HOST_FAULTS.map(f => <label key={f} className="flex items-center gap-1">
                  <input type="checkbox" disabled={(u.role ?? 'protected') !== 'target'} checked={!!u.allowed_faults?.includes(f)}
                    onChange={e => setUnit(i, { allowed_faults: e.target.checked
                      ? [...(u.allowed_faults ?? []), f] : (u.allowed_faults ?? []).filter(x => x !== f) })} />{f}</label>)}
              </div>
            </fieldset>}
          </div>
        ))}
        {!k8s && <div className="grid grid-cols-2 gap-2 md:grid-cols-5">
          <Num label="Longest fault (s, max 600)" value={t.max_fault_seconds ?? 120} onChange={v => set({ max_fault_seconds: v })} />
          <p className="col-span-4 self-end text-[11px] text-zinc-500">
            Faults are planned only (dry run). The host's own aio-fault allow list caps every dose and duration again.
          </p>
        </div>}

        <div className="flex items-center justify-between text-zinc-300">
          <span>Entry points ({k8s ? 'Micrometer HTTP server metrics' : 'Micrometer HTTP server metrics or nginx access-log metrics from Alloy'}, for user impact)</span>
          <button type="button" className="rounded border border-cyan-800 px-2 py-0.5 text-[11px] text-cyan-300"
            onClick={() => set({ entry_points: [...t.entry_points, { name: '', job: '', instance: '', namespace: '', exclude_uri: '/actuator.*' }] })}>
            Add entry point
          </button>
        </div>
        {t.entry_points.map((e, i) => (
          <div key={i} className={`grid grid-cols-2 items-end gap-2 ${k8s ? 'md:grid-cols-[1fr_1fr_1fr_1fr_1fr_auto]' : 'md:grid-cols-[1fr_1fr_1fr_1fr_1fr_1fr_auto]'}`} data-testid={`host-entry-${profileId}-${i}`}>
            <Cell label="Name" aria={`Entry name ${i}`} value={e.name} placeholder={k8s ? 'petclinic-http' : 'backend-api'} onChange={v => setEntry(i, { name: v })} />
            <Cell label="job" aria={`Entry job ${i}`} value={e.job} onChange={v => setEntry(i, { job: v })} />
            {k8s
              ? <Cell label="namespace" aria={`Entry namespace ${i}`} value={e.namespace} placeholder="lab-monolith" onChange={v => setEntry(i, { namespace: v })} />
              : <Cell label="instance (optional)" aria={`Entry instance ${i}`} value={e.instance} onChange={v => setEntry(i, { instance: v })} />}
            {!k8s && <label className="block text-[11px] text-zinc-400">Metrics
              <select aria-label={`Entry kind ${i}`} value={e.kind || 'micrometer_http'} onChange={ev => setEntry(i, { kind: ev.target.value as HostEntryKind })} className={small}>
                <option value="micrometer_http">Micrometer (app)</option>
                <option value="nginx_alloy">nginx log via Alloy</option>
              </select></label>}
            {(e.kind || 'micrometer_http') === 'micrometer_http'
              ? <Cell label="Exclude URI" aria={`Entry exclude ${i}`} value={e.exclude_uri} onChange={v => setEntry(i, { exclude_uri: v })} />
              : <span className="text-[11px] text-zinc-500">No URI filter: only the API location is logged.</span>}
            <label className="block text-[11px] text-zinc-400">Forwards to
              <select aria-label={`Entry upstream ${i}`} value={e.upstream || ''} onChange={ev => setEntry(i, { upstream: ev.target.value })} className={small}>
                <option value="">none</option>
                {t.entry_points.filter((o, j) => o.name && j !== i).map(o => <option key={o.name} value={o.name}>{o.name}</option>)}
              </select></label>
            <button type="button" className="text-[11px] text-rose-400" onClick={() => set({ entry_points: t.entry_points.filter((_, j) => j !== i) })}>Remove</button>
          </div>
        ))}

        <div className="flex items-center justify-between text-zinc-300">
          <span>Access logs (Loki, JSON lines with an HTTP status: counted per minute, never read)</span>
          <button type="button" className="rounded border border-cyan-800 px-2 py-0.5 text-[11px] text-cyan-300"
            data-testid={`host-access-log-add-${profileId}`}
            onClick={() => set({ access_logs: [...t.access_logs, { name: '', namespace: '', container: '', host: '', service: '',
              status_field: 'status', entry_point: t.entry_points[0]?.name || '' }] })}>
            Add access log
          </button>
        </div>
        {t.access_logs.length > 0 && <p className="text-[11px] text-zinc-500">
          Needs the profile&apos;s Loki URL (Telemetry above). Uses the same login and CA as Prometheus.
        </p>}
        {t.access_logs.map((a, i) => (
          <div key={i} className="grid grid-cols-2 items-end gap-2 md:grid-cols-[1fr_1fr_1fr_1fr_1fr_auto]" data-testid={`host-access-log-${profileId}-${i}`}>
            <Cell label="Name" aria={`Access log name ${i}`} value={a.name} placeholder="gateway-log" onChange={v => setLog(i, { name: v })} />
            {k8s ? <>
              <Cell label="namespace" aria={`Access log namespace ${i}`} value={a.namespace} placeholder="lab-monolith" onChange={v => setLog(i, { namespace: v })} />
              <Cell label="container" aria={`Access log container ${i}`} value={a.container} placeholder="gateway" onChange={v => setLog(i, { container: v })} />
            </> : <>
              <Cell label="host" aria={`Access log host ${i}`} value={a.host} placeholder="lab-cs-frontend" onChange={v => setLog(i, { host: v })} />
              <Cell label="service" aria={`Access log service ${i}`} value={a.service} placeholder="nginx" onChange={v => setLog(i, { service: v })} />
            </>}
            <Cell label="Status field" aria={`Access log status field ${i}`} value={a.status_field} onChange={v => setLog(i, { status_field: v })} />
            <label className="block text-[11px] text-zinc-400">Fronts entry point
              <select aria-label={`Access log entry point ${i}`} value={a.entry_point} onChange={e => setLog(i, { entry_point: e.target.value })} className={small}>
                <option value="">none</option>
                {t.entry_points.filter(e => e.name).map(e => <option key={e.name} value={e.name}>{e.name}</option>)}
              </select></label>
            <button type="button" className="text-[11px] text-rose-400" onClick={() => set({ access_logs: t.access_logs.filter((_, j) => j !== i) })}>Remove</button>
          </div>
        ))}

        <label className="block text-zinc-400">Known blind spots (one per line, shown on every report)
          <textarea rows={3} value={t.blind_spots.join('\n')} onChange={e => set({ blind_spots: e.target.value.split('\n') })} className={input} />
        </label>
      </>}
    </div>
  );
};
