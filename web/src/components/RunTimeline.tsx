import type { ReactNode } from 'react';
import { resilienceStatus, type StatusRole } from '../lib/status';
import { StatusIndicator } from './StatusIndicator';

/** One fault as the API reports it (chaosgen batch_verdict.fault_spans / host_fault_verdict.fault_spans). */
export type FaultSpan = { name: string; target?: string | null; start: number; end: number; closed: boolean; recovered?: number };
export type ImpactWindow = {
  service: string; signal: string; first_minute_end: number; last_minute_end: number; peak: number;
  /** The detector's bar (chaosgen http_evidence): normal p95 and the level counted as impact. Absent in older run windows. */
  baseline_p95?: number; material_limit?: number;
};
export type RunWindow = {
  status: string; window: { observation_start: number; observation_minutes: number; baseline_end: number };
  impact_windows?: ImpactWindow[];
  eligible?: { unit: string; rank: number | null; signals: string[] }[];
  network_paths?: { caller: string; callee: string; status: string }[];
  baseline?: { status: 'clean' | 'moved' | 'contaminated' | 'unchecked'; detail: string };
  faults?: FaultSpan[];
};

const clock = (epoch: number) => new Date(epoch * 1000).toISOString().slice(11, 16);
const seconds = (from: number, to: number) => `${Math.max(0, Math.round(to - from))} s`;
// impact takes the colour of the class it led to; anything else stays neutral rather than claim a judgement
const IMPACT_FILL: Partial<Record<StatusRole, string>> = { recovered: 'bg-recovered-solid', collapsed: 'bg-collapsed-solid' };

function Lane({ label, children, testId }: { label: string; children: ReactNode; testId?: string }) {
  return <>
    <div className="truncate py-1 pr-2 text-zinc-400" title={label}>{label}</div>
    <div className="relative h-6 rounded-control bg-industrial-900" data-testid={testId}>{children}</div>
  </>;
}

/**
 * The run on one time axis: before the fault, the fault, the recovery window, then the verdict. One lane per
 * fault and one for user impact, all from the run's recorded data; the evidence list below it is the table view.
 */
export function RunTimeline({ effect, resilience }: { effect: RunWindow; resilience: string | null }) {
  const { observation_start: from, observation_minutes: minutes } = effect.window;
  const to = from + minutes * 60;
  const pct = (t: number) => `${((Math.min(to, Math.max(from, t)) - from) / (to - from)) * 100}%`;
  const span = (a: number, b: number) => ({ left: pct(a), width: `calc(${pct(b)} - ${pct(a)})` });
  const faults = (effect.faults ?? []).filter(f => f.end > from && f.start < to);
  const impact = effect.status === 'pending' ? [] : effect.impact_windows ?? [];
  const verdict = resilienceStatus(resilience);
  const step = minutes <= 10 ? 1 : minutes <= 20 ? 2 : 5;
  const ticks = Array.from({ length: Math.floor(minutes / step) + 1 }, (_, i) => from + i * step * 60);
  const firstStart = faults.length ? Math.min(...faults.map(f => f.start)) : null;
  const lastEnd = faults.length ? Math.max(...faults.map(f => f.recovered ?? f.end)) : null;
  const phases = firstStart !== null && lastEnd !== null ? [
    { name: 'Before', a: from, b: firstStart }, { name: 'Fault', a: firstStart, b: Math.max(...faults.map(f => f.end)) },
    { name: 'Recovery window', a: Math.max(...faults.map(f => f.end)), b: to },
  ].filter(p => p.b > p.a) : [];
  const summary = `Run timeline ${clock(from)}–${clock(to)} UTC: ${faults.length} fault(s), ${impact.length} user-impact window(s), verdict ${verdict.label}.`;

  return <figure className="rounded-card border border-industrial-800 bg-industrial-950 p-3 text-xs" data-testid="run-timeline" aria-label={summary}>
    <figcaption className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
      <span className="font-semibold text-zinc-300">Run timeline <span className="font-normal text-zinc-500">(UTC)</span></span>
      <span className="flex items-center gap-1.5 text-zinc-500">Verdict at {clock(to)}
        <StatusIndicator variant="compact" status={verdict} testId="run-timeline-verdict" /></span>
    </figcaption>
    <div className="grid grid-cols-[minmax(6rem,13rem)_1fr] gap-y-1">
      {phases.length > 0 && <>
        <div />
        <div className="relative h-5 text-caption text-zinc-500" data-testid="run-timeline-phases">
          {phases.map(p => <span key={p.name} className="absolute top-0 truncate border-l border-industrial-700 pl-1"
            style={span(p.a, p.b)} title={`${p.name}: ${clock(p.a)}–${clock(p.b)}`}>{p.name}</span>)}
        </div>
      </>}
      {faults.map(f => {
        const label = `${f.name}${f.target && !f.name.includes(f.target) ? ` on ${f.target.split('/').pop()}` : ''}`;
        const text = `${label}: fault ${clock(f.start)}–${clock(f.end)} (${seconds(f.start, f.end)})${f.closed ? '' : ', no stop recorded'}`
          + (f.recovered ? `; healthy again ${clock(f.recovered)} (${seconds(f.end, f.recovered)} after)` : '');
        return <Lane key={`${f.name}-${f.start}`} label={label} testId="run-timeline-fault">
          <span role="img" aria-label={text} title={text} className="absolute inset-y-1 rounded-sm bg-zinc-300"
            style={{ ...span(f.start, f.end), minWidth: 3 }} />
          {f.recovered && f.recovered > f.end && <span aria-hidden="true" title={text}
            className="absolute inset-y-2 rounded-r-sm border border-dashed border-zinc-400 bg-zinc-400/20" style={span(f.end, f.recovered)} />}
          {!f.closed && <span className="absolute inset-y-0 flex items-center pl-1 text-caption text-zinc-500" style={{ left: pct(f.end) }}>open</span>}
        </Lane>;
      })}
      <Lane label="User impact" testId="run-timeline-impact">
        {impact.map(i => {
          const text = `${i.service} ${i.signal.replace(/_/g, ' ')} ${clock(i.first_minute_end - 60)}–${clock(i.last_minute_end)}`;
          return <span key={`${i.service}-${i.signal}-${i.first_minute_end}`} role="img" aria-label={`User impact: ${text}`} title={text}
            className={`absolute inset-y-1 rounded-sm ${IMPACT_FILL[verdict.role] ?? 'bg-zinc-600'}`}
            style={{ ...span(i.first_minute_end - 60, i.last_minute_end), minWidth: 3 }} />;
        })}
        {!impact.length && <span className="absolute inset-0 flex items-center px-2 text-caption text-zinc-500">
          {effect.status === 'pending' ? 'Waiting for Analyze over this window' : 'None seen in this window'}</span>}
      </Lane>
      <div />
      <div className="relative h-4 text-caption text-zinc-500" aria-hidden="true">
        {ticks.map(t => t === to
          ? <span key={t} className="absolute right-0 top-0 h-2 border-r border-industrial-700" />
          : <span key={t} className="absolute top-0 border-l border-industrial-700 pl-0.5" style={{ left: pct(t) }}>{clock(t)}</span>)}
      </div>
    </div>
    {!faults.length && <p className="mt-2 text-zinc-500" data-testid="run-timeline-no-faults">
      No fault start and stop were recorded for this run, so only the window and user impact are drawn.</p>}
  </figure>;
}
