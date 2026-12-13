import { useEffect, useState } from 'react';
import { Button } from './AnalyzePrimitives';
import { EvidenceSignalChart, formatValue } from './EvidenceSignalChart';
import { api } from '../lib/api';
import { appendToDraft } from '../lib/runDraft';
import { draftHostFault, draftPathFault, draftStep, faultLabel, type HostDraft } from '../lib/evidenceDraft';
import { DOSE, saveHostDraft } from '../lib/hostFaults';
import { envOfScope } from '../lib/environments';
import type { HostTelemetry } from './ProfileTelemetryForm';
import type { CitedMeasurement, EvidenceResult, EvidenceStrength, LogCrossCheck, NetworkPathFinding } from '../lib/analyzeEvidence';

type ServiceRow = EvidenceResult['report']['services'][number];
type Verdict = NonNullable<ServiceRow['triage']>['verdict'];
type InspectionRow = NonNullable<EvidenceResult['inspection']>['services'][number];

const utc = (value: number) => new Date(value * 1000).toISOString();
const clock = (value: number) => `${utc(value).slice(11, 16)} UTC`;
const label = (value: string) => value.replace(/_/g, ' ');

const rate = (value: number | null) => (value == null ? 'none' : `${value.toFixed(2)}/s`);

// latency_p95 is in seconds; error_rate and client_error_rate are errors per second (http_evidence.py).
export const impactPeak = (signal: string, value: number) =>
  signal.startsWith('latency') ? `${Number((value * 1000).toFixed(1))} ms` : `${Number(value.toFixed(3))}/s`;

export function crossCheckText(check: LogCrossCheck): string {
  const pair = check.entry_point ? ` vs ${check.entry_point}` : '';
  const head = {
    agree: `Requests agree${pair}: ${rate(check.log_requests_per_second)} in logs, ${rate(check.metric_requests_per_second)} in metrics.`,
    disagree: `Requests differ${pair}: ${rate(check.log_requests_per_second)} in logs, ${rate(check.metric_requests_per_second)} in metrics.`,
    metrics_missing: `The gateway logged ${rate(check.log_requests_per_second)} but ${check.entry_point} had no metrics. The app may have been down.`,
    logs_missing: `No access-log lines in the window. The log source may be down; metrics show ${rate(check.metric_requests_per_second)}.`,
    not_paired: `Logged ${rate(check.log_requests_per_second)}. Not paired with a metric entry point.`,
  }[check.status];
  const only = [
    check.error_rate_minutes_only_in_logs ? `${check.error_rate_minutes_only_in_logs} min of 5xx` : '',
    check.client_error_rate_minutes_only_in_logs ? `${check.client_error_rate_minutes_only_in_logs} min of 4xx` : '',
  ].filter(Boolean).join(' and ');
  return only ? `${head} ${only} seen only in the logs.` : head;
}
export function networkPathText(f: NetworkPathFinding): string {
  const at = `${new Date((f.first_minute_end - 60) * 1000).toISOString().slice(11, 16)}-${new Date(f.last_minute_end * 1000).toISOString().slice(11, 16)} UTC`;
  const upstream = f.caller_upstream_peak == null ? '' : `, ${f.caller} upstream time ${impactPeak('latency', f.caller_upstream_peak)}`;
  const peaks = `${f.caller} p95 ${impactPeak('latency', f.caller_peak)}, ${f.callee} ${f.callee_peak == null ? 'no data' : impactPeak('latency', f.callee_peak)}${upstream}`;
  return `${at} (${peaks}): ` + {
    path_suspected: `${f.callee} stayed inside its range, so the extra time is between them: the ${f.caller} host, the network, or the ${f.callee} host's network stack. No unit explains it.`,
    unit_candidate: `${f.callee} stayed inside its range, but ${f.units.join(', ')} also deviated in this window; the path is one explanation, not the only one.`,
    callee_slow: `${f.callee} was slow too, so the delay is at ${f.callee} or behind it, not on the path.`,
    callee_unknown: `${f.callee} latency was not evaluated (no baseline or too few samples), so the path cannot be split.`,
    proxy_internal: `${f.caller}'s own upstream time stayed low, so the extra time was spent inside ${f.caller} (the proxy or its host), not on the path or at ${f.callee}.`,
  }[f.status];
}
const plural = (count: number, noun: string) => `${count} ${noun}${count === 1 ? '' : 's'}`;
const keyOf = (row: { namespace: string; service: string }) => `${row.namespace}/${row.service}`;

// The gatekeeper class leads in the thesis's words (NOISE, TRANSIENT, REAL, CHRONIC); term marks a legacy stored value.
const verdicts: Record<Verdict | 'none', { label: string; term?: string; tone: string; rank: number; count: (n: number) => string }> = {
  chronic: { label: 'CHRONIC · recurring, eligible to draft', tone: 'attention', rank: 0, count: n => `${n} chronic (recurring), eligible to draft` },
  real: { label: 'REAL · eligible to draft', tone: 'attention', rank: 0, count: n => `${n} real, eligible to draft` },
  eligible: { label: 'REAL · eligible to draft', term: 'eligible, saved before 2026-12-10', tone: 'attention', rank: 0,
    count: n => `${n} eligible to draft (saved earlier)` },
  transient: { label: 'TRANSIENT · needs review', tone: 'warning', rank: 1, count: n => `${n} need${n === 1 ? 's' : ''} review` },
  unknown: { label: 'Incomplete', term: 'unknown', tone: 'neutral', rank: 2, count: n => `${n} incomplete` },
  noise: { label: 'NOISE · within range', tone: 'quiet', rank: 3, count: n => `${n} within range` },
  none: { label: 'Not triaged', tone: 'neutral', rank: 4, count: n => `${n} not triaged` },
};
const verdictOf = (row: ServiceRow) => verdicts[row.triage?.verdict ?? 'none'];
const times = (value: number) => `${value.toFixed(1)}x`;

export function strengthText(strength: EvidenceStrength): string {
  const own = [
    strength.lifecycle_events ? plural(strength.lifecycle_events, 'pod event') : '',
    strength.resource_overshoot != null ? `resource peak ${times(strength.resource_overshoot)} its reference limit` : '',
  ].filter(Boolean).join(', ');
  return `Seen on ${plural(strength.days, 'day')} in ${plural(strength.incidents, 'impact incident')}; `
    + `user impact peaked at ${times(strength.impact_overshoot)} the material limit${own ? `; ${own}` : ''}.`;
}

const triageReason = {
  comparable_samples_within_range: 'The comparable samples stayed within the reference range.',
  deviation_needs_corroboration: 'A deviation needs review. Service impact is unverified.',
  incomplete_comparison: 'The comparison needs more evidence or a matching pod reference.',
  deviation_with_user_impact: 'A deviation overlaps a user-facing error or latency rise. Eligible to draft an experiment for review.',
  deviation_with_recurring_user_impact: 'A deviation overlaps user-facing error or latency rises that recurred on separate days. Eligible to draft an experiment for review.',
  deviation_without_user_impact: 'A deviation needs review. No user-facing error or latency rise overlapped it.',
  isolated_excursions_only: 'Only single-minute excursions were seen. They are listed below and not treated as a deviation.',
};
const impactLabel = {
  evaluated: 'Entry-point server errors (5xx), client errors (4xx) and latency were compared with the reference.',
  no_baseline: 'Entry-point evidence was supplied without enough history to compare.',
  no_observations: 'Entry-point evidence had too few samples in the window. Impact is unknown.',
};
const impactCell = { observed: 'Observed', none_observed: 'None observed', unknown: 'Unknown' };
// Impact is only compared for a service that deviated, so an in-range row was never checked rather than unknown.
const impactOf = (row: ServiceRow) => !row.triage ? '—'
  : row.triage.impact === 'unknown' && !row.triage.deviations.length ? 'No deviation' : impactCell[row.triage.impact];

const HEAD = {
  impact: 'Whether a user-facing error or latency window at the entry point overlapped this service’s deviation. Checked only for services that deviated.',
  signals: 'Signals that stayed above their threshold for at least the persistence minimum.',
  above: 'Minutes in the window above the threshold, summed over the unusual signals.',
  longest: 'The longest unbroken stretch above the threshold, in minutes.',
  range: 'The 5th to 95th percentile of the baseline.',
  threshold: 'A minute is flagged above max(p95 + 2 × (p95 − p05), median × 1.2) of the baseline.',
  lowest: 'The lowest minute in the observation window.',
  highest: 'The highest minute in the observation window.',
  change: 'How far the window left the normal range: highest minus p95, or lowest minus p05, and that as a share of the bound.',
  aboveSignal: 'Minutes in the window above the threshold.',
  episodes: 'Separate stretches above the threshold that lasted at least the persistence minimum.',
  coverage: 'Minutes with a usable sample out of the minutes in the window.',
};

export function changeText(summary: { minimum: { value: number } | null; peak: { value: number } | null; unit: string;
  baseline_comparison: { p05?: number; p95?: number } }): string {
  const { p05, p95 } = summary.baseline_comparison;
  if (p05 === undefined || p95 === undefined || !summary.peak || !summary.minimum) return '—';
  const [delta, bound] = summary.peak.value > p95 ? [summary.peak.value - p95, p95]
    : summary.minimum.value < p05 ? [summary.minimum.value - p05, p05] : [0, 0];
  if (!delta) return 'Inside';
  // a share is already a percentage: its change is in percentage points, and a share of a share would mislead
  if (summary.unit === 'share') return `${delta > 0 ? '+' : '−'}${Number(Math.abs(delta * 100).toFixed(1))} points`;
  const share = bound ? ` (${delta > 0 ? '+' : '−'}${Number(Math.abs(delta / bound * 100).toFixed(1))}%)` : '';
  return `${delta > 0 ? '+' : '−'}${formatValue(Math.abs(delta), summary.unit)}${share}`;
}
const inspectionLabel: Record<EvidenceResult['inspection_status'], string> = {
  not_requested: 'Model inspection was not requested.',
  unconfigured: 'Model inspection requires a server provider and gateway authentication.',
  unavailable: 'The configured model provider was unavailable.',
  complete: 'Model inspection completed.',
  partial: 'Model inspection was partial. See each service for its status.',
  no_services: 'The capture contained no services to inspect.',
};

function Measurements({ points }: { points: CitedMeasurement[] }) {
  return <ul className="evidence-measurements">
    {points.map(point => <li key={point.evidence_id}>
      {label(point.signal)}: {formatValue(point.value, point.unit)} at {utc(point.minute_end)}, {point.historical_position} historical range
    </li>)}
  </ul>;
}

function download(result: EvidenceResult) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(result, null, 2)], { type: 'application/json' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = 'chaosgen-evidence.json';
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 0);
}

function modelCell(review?: InspectionRow) {
  if (!review) return '—';
  return review.rejected_assessment ? 'Assessment rejected' : label(review.assessment ?? review.status);
}

function Pill({ row }: { row: ServiceRow }) {
  const verdict = verdictOf(row);
  return <span className="verdict-pill" data-tone={verdict.tone}>{verdict.label}{verdict.term && ` (${verdict.term})`}</span>;
}

type HostProfile = { profile_id: string; telemetry?: Partial<HostTelemetry> };

/** A host profile's fault targets, read once: undefined while loading, null when the profile is gone. */
function useHostProfile(profileId: string | undefined): HostProfile | null | undefined {
  const [profile, setProfile] = useState<HostProfile | null | undefined>(undefined);
  useEffect(() => {
    if (!profileId) return;
    let live = true;
    api.getSettings().then(({ settings }) => {
      const profiles = (settings as { connect?: { host_profiles?: HostProfile[] } }).connect?.host_profiles ?? [];
      if (live) setProfile(profiles.find(p => p.profile_id === profileId) ?? null);
    }).catch(() => { if (live) setProfile(null); });
    return () => { live = false; };
  }, [profileId]);
  return profile;
}

const hostDose = ({ request }: HostDraft) => DOSE[request.fault]
  ? ` ${request.dose} ${DOSE[request.fault]!.unit}` : '';

/** One Draft fault button for every environment; only what it adds and where it stores it differ. */
function DraftFault({ what, apply, onDrafted }: { what: string; apply: () => void; onDrafted: () => void }) {
  return <div className="evidence-draft">
    <Button onClick={() => { apply(); onDrafted(); }}>Draft fault</Button>
    <p>Adds {what} as one new stage in the Run builder, at the lowest dose. Draft tests one finding; Generate builds a
      multi-stage scenario. Nothing is queued: Check, Send to queue and Arm stay with you.</p>
  </div>;
}

const hostWhat = (draft: HostDraft) =>
  `${draft.request.fault}${hostDose(draft)} on ${draft.request.unit} for ${draft.request.seconds}s, from ${draft.reason},`;

function DraftButton({ row, scope, onDrafted }: { row: ServiceRow; scope?: string; onDrafted: () => void }) {
  const env = envOfScope(scope);
  const profile = useHostProfile(env.kind === 'host' ? row.namespace : undefined);
  if (env.kind === 'host') {
    const draft = profile && draftHostFault(row, profile.telemetry?.units ?? [], profile.telemetry?.max_fault_seconds);
    if (draft) return <DraftFault what={hostWhat(draft)} onDrafted={onDrafted}
      apply={() => saveHostDraft({ profile_id: row.namespace, ...draft })} />;
    return <p data-testid="draft-unavailable">{profile === undefined ? 'Reading the profile’s fault targets…'
      : profile ? `No allowed ${env.name} fault on ${row.service} matches the deviating signals. Allowed faults are set in Settings > Connect.`
      : 'This profile is no longer saved, so no fault can be drafted.'}</p>;
  }
  const step = draftStep(row, scope);
  if (!step) return <p data-testid="draft-unavailable">{scope && scope !== 'pod'
    ? 'No fault can be drafted for this resource scope.'
    : `No ${env.name} fault matches the deviating signals. Build the experiment in the Run tab.`}</p>;
  return <DraftFault what={`${faultLabel(step.fault)} on ${row.service} for ${step.duration}`} onDrafted={onDrafted}
    apply={() => appendToDraft(step)} />;
}

function PathDraft({ finding, profileId, onDrafted }: { finding: NetworkPathFinding; profileId: string; onDrafted: () => void }) {
  const profile = useHostProfile(finding.status === 'path_suspected' ? profileId : undefined);
  const draft = profile && draftPathFault(finding, profile.telemetry?.units ?? [], profile.telemetry?.max_fault_seconds);
  return draft ? <DraftFault what={hostWhat(draft)} onDrafted={onDrafted}
    apply={() => saveHostDraft({ profile_id: profileId, ...draft })} /> : null;
}

function ServiceDetail({ row, title, review, start, end, scope, onDrafted }: {
  row: ServiceRow; title: string; review?: InspectionRow; start: number; end: number; scope?: string;
  onDrafted?: () => void;
}) {
  const triage = row.triage;
  const charted = Object.entries(row.signals).filter(([, signal]) => signal.series && signal.usable_minutes > 0);
  const preferred = triage?.deviations[0]?.signal ?? triage?.isolated_excursions?.[0]?.signal;
  const [chosen, setChosen] = useState<string | undefined>(undefined);
  const active = charted.find(([name]) => name === chosen) ?? charted.find(([name]) => name === preferred) ?? charted[0];
  const headingId = `evidence-detail-${keyOf(row).replace(/[^a-z0-9-]/gi, '-')}`;

  return <section className="evidence-detail" id="evidence-detail" aria-labelledby={headingId}>
    <header className="evidence-detail-head">
      <h4 id={headingId}>{title}</h4>
      <Pill row={row} />
    </header>
    {triage && <div className="evidence-notes">
      <p>{triageReason[triage.reason]}</p>
      {triage.experiment_eligible && <p>Eligible to draft only. Running an experiment still needs operator approval.</p>}
      {triage.evidence_strength && <p data-testid="evidence-strength">{strengthText(triage.evidence_strength)}</p>}
      {triage.experiment_eligible && onDrafted && <DraftButton row={row} scope={scope} onDrafted={onDrafted} />}
      {triage.attribution === 'temporal_overlap_only' && <p>Overlap in time only. The cause is not established.</p>}
      {triage.common_cause_suspected && <p>This deviation appeared on many services together.</p>}
      {triage.baseline_pod_binding !== 'same_pod' && <p>Reference pod match is unverified.</p>}
      {!!row.pod_lifecycle?.baseline_event_count &&
        <p>The baseline had {plural(row.pod_lifecycle.baseline_event_count, 'pod event')} (restarts or replacements), so its ranges may not be normal.</p>}
      {(triage.deviations.length > 0 || !!triage.corroborating_impact?.length || !!triage.isolated_excursions?.length) &&
        <ul className="evidence-findings">
          {triage.deviations.map(deviation => <li key={deviation.signal}>
            {deviation.signal === 'pod_lifecycle' || deviation.signal === 'restarts'
              ? <>{deviation.signal === 'restarts' ? 'Restarts' : 'Pod lifecycle'}: {(row.pod_lifecycle?.events ?? []).map(e =>
                  `${e.kind} at ${clock(e.minute_end)}`).join(', ') || plural(deviation.episodes, 'event')}</>
              : <>{label(deviation.signal)}: {deviation.outside_minutes} min above threshold, {plural(deviation.episodes, 'episode')},
                longest {deviation.longest_episode_minutes} min</>}
          </li>)}
          {triage.corroborating_impact?.map(window => <li key={`${window.service}-${window.signal}-${window.first_minute_end}`}>
            {window.service} {label(window.signal)}: {window.minutes} min above its {window.limit_source === 'slo' ? 'SLO' : 'limit'} from {clock(window.first_minute_end - 60)}, peak {impactPeak(window.signal, window.peak)}
          </li>)}
          {triage.isolated_excursions?.map(item => <li key={`iso-${item.signal}`}>
            {label(item.signal)}: isolated excursion, {item.outside_minutes} min above threshold
          </li>)}
        </ul>}
    </div>}

    {active && <div className="evidence-chart-block">
      {charted.length > 1 && <div className="evidence-signal-switch" role="group" aria-label="Signal">
        {charted.map(([name]) => <button key={name} type="button" aria-pressed={name === active[0]} onClick={() => setChosen(name)}>
          {label(name)}
        </button>)}
      </div>}
      <EvidenceSignalChart key={active[0]} signalLabel={label(active[0])} unit={active[1].unit} series={active[1].series!}
        start={start} end={end} p05={active[1].baseline_comparison.p05} p95={active[1].baseline_comparison.p95}
        threshold={active[1].baseline_comparison.reference_high} />
    </div>}

    <div className="evidence-table-wrap">
      <table className="evidence-table">
        <caption>Signals</caption>
        <thead><tr><th scope="col">Metric</th><th scope="col" title={HEAD.range}>Normal range</th>
          <th scope="col" title={HEAD.threshold}>Threshold</th><th scope="col" title={HEAD.lowest}>Lowest</th>
          <th scope="col" title={HEAD.highest}>Highest</th><th scope="col" title={HEAD.change}>Change vs normal</th>
          <th scope="col" title={HEAD.aboveSignal}>Minutes above threshold</th><th scope="col" title={HEAD.episodes}>Episodes</th>
          <th scope="col" title={HEAD.coverage}>Data coverage</th></tr></thead>
        <tbody>{Object.entries(row.signals).map(([signal, summary]) => {
          const comparison = summary.baseline_comparison;
          const episodes = triage?.deviations.find(d => d.signal === signal)?.episodes;
          return <tr key={signal}>
            <th scope="row">{label(signal)}</th>
            <td>{comparison.p05 !== undefined && comparison.p95 !== undefined
              ? comparison.p05 === comparison.p95 ? `always ${formatValue(comparison.p05, summary.unit)}`
                : `${formatValue(comparison.p05, summary.unit)} to ${formatValue(comparison.p95, summary.unit)}` : label(comparison.status)}</td>
            <td>{comparison.reference_high != null ? formatValue(comparison.reference_high, summary.unit) : '—'}</td>
            {[summary.minimum, summary.peak].map((point, index) => <td key={index}>{point
              ? <>{formatValue(point.value, summary.unit)}<time dateTime={utc(point.minute_end)}>{clock(point.minute_end)}</time></>
              : '—'}</td>)}
            <td>{changeText(summary)}</td>
            <td>{comparison.outside_minutes ?? '—'}</td>
            <td>{episodes ?? (comparison.outside_minutes ? '—' : 0)}</td>
            <td>{summary.usable_minutes}/{summary.expected_minutes} min</td>
          </tr>;
        })}</tbody>
      </table>
    </div>

    {review && <div className="evidence-model">
      <h5>Model review</h5>
      <p>{modelCell(review)}{review.reason && `. Reason: ${label(review.reason)}`}</p>
      {!!review.baseline_deviations.length && <div><h6>Baseline deviations</h6><Measurements points={review.baseline_deviations} /></div>}
      {!!review.evidence?.length && <div><h6>Model citations</h6><Measurements points={review.evidence} /></div>}
      {review.rejected_assessment && <div><h6 className="text-recovered">Rejected assessment for review</h6>
        <p>{label(review.rejected_assessment.assessment)}: {label(review.rejected_assessment.reason)}</p>
        <Measurements points={review.rejected_assessment.evidence} />
      </div>}
    </div>}
  </section>;
}

/** onDrafted (navigate to the Run tab) enables Draft fault on eligible services. */
export function EvidenceResults({ result, onDrafted }: { result: EvidenceResult; onDrafted?: () => void }) {
  const { report, inspection } = result;
  const reviewOf = (row: ServiceRow) => inspection?.services.find(item => keyOf(item) === keyOf(row));
  const rankOf = (row: ServiceRow) => report.eligible_ranking?.find(item => keyOf(item) === keyOf(row))?.rank;
  const rows = [...report.services].sort((a, b) => verdictOf(a).rank - verdictOf(b).rank
    || (rankOf(a) ?? 0) - (rankOf(b) ?? 0));
  const [selected, setSelected] = useState<string | undefined>(undefined);
  const current = rows.find(row => keyOf(row) === selected) ?? rows[0];
  const counts = (Object.keys(verdicts) as (Verdict | 'none')[])
    .map(verdict => [verdict, report.services.filter(row => (row.triage?.verdict ?? 'none') === verdict).length] as const)
    .filter(([, count]) => count > 0)
    .map(([verdict, count]) => verdicts[verdict].count(count));
  const shared = Object.entries(report.correlated_deviations ?? {});
  const namespaces = new Set(report.services.map(row => row.namespace));
  const namespace = namespaces.size === 1 ? [...namespaces][0] : undefined;
  const nameOf = (row: ServiceRow) => namespace ? row.service : keyOf(row);

  return <div className="evidence-results">
    <header className="evidence-results-head">
      <div role="status">
        <h3>{report.services.length} services in the capture</h3>
        {counts.length > 0 && <p className="evidence-finding">{counts.join(', ')}.</p>}
        <p className="evidence-meta">
          <time dateTime={utc(report.observation_start)}>{utc(report.observation_start).slice(0, 16).replace('T', ' ')}</time> to{' '}
          <time dateTime={utc(report.observation_end)}>{utc(report.observation_end).slice(0, 16).replace('T', ' ')}</time> UTC
        </p>
      </div>
      <Button onClick={() => download(result)}>Download evidence JSON</Button>
    </header>

    {shared.map(([signal, row]) => <p key={signal} role="note" className="evidence-shared">
      Shared cause suspected: {label(signal)} deviated on {row.services.length} of {row.of} services at once. Treat these as one event, not separate faults.
    </p>)}

    {rows.length > 0 && <div className="evidence-table-wrap">
      <table className="evidence-table evidence-overview">
        <caption>{namespace ? `Services in ${namespace}` : 'Services'}, most urgent first; eligible services by recurrence, then severity. Select one to see its signals.</caption>
        <thead><tr>
          <th scope="col">Service</th><th scope="col">Gatekeeper</th><th scope="col" title={HEAD.impact}>User impact</th>
          <th scope="col" title={HEAD.signals}>Unusual signals</th><th scope="col" title={HEAD.above}>Time above threshold</th>
          <th scope="col" title={HEAD.longest}>Longest stretch</th>
          {inspection && <th scope="col">Model</th>}
        </tr></thead>
        <tbody>{rows.map(row => {
          const deviations = row.triage?.deviations ?? [];
          const isCurrent = row === current;
          return <tr key={keyOf(row)} aria-selected={isCurrent}>
            <th scope="row">
              <button type="button" aria-pressed={isCurrent} aria-controls="evidence-detail" onClick={() => setSelected(keyOf(row))}>
                {nameOf(row)}
              </button>
            </th>
            <td><Pill row={row} />{rankOf(row) && report.eligible_ranking!.length > 1 &&
              <span className="evidence-meta"> #{rankOf(row)} by evidence</span>}</td>
            <td>{impactOf(row)}</td>
            <td>{deviations.length ? deviations.map(d => label(d.signal)).join(', ') : '—'}</td>
            <td>{deviations.length ? `${deviations.reduce((sum, d) => sum + d.outside_minutes, 0)} min` : '—'}</td>
            <td>{deviations.length ? `${Math.max(...deviations.map(d => d.longest_episode_minutes))} min` : '—'}</td>
            {inspection && <td>{modelCell(reviewOf(row))}</td>}
          </tr>;
        })}</tbody>
      </table>
    </div>}

    {current && <ServiceDetail key={keyOf(current)} row={current} title={nameOf(current)} review={reviewOf(current)}
      start={report.observation_start} end={report.observation_end} scope={report.resource_scope} onDrafted={onDrafted} />}

    <dl className="evidence-context">
      <div><dt>Baseline</dt><dd>{report.baseline_capture_sha256.length
        ? 'Historical ranges are descriptive. Workload matching is unverified.' : 'No historical baseline supplied.'}
        {!!report.user_impact?.baseline_screen?.excluded_minutes &&
          ` ${report.user_impact.baseline_screen.excluded_minutes} baseline minutes left out: the entry point served errors above the material floor.`}
        {report.user_impact?.baseline_over_slo?.map(b => <span key={`${b.service}-${b.signal}`} className="text-recovered" data-testid="baseline-over-slo">
          {` The baseline itself broke the SLO: ${b.service} ${label(b.signal)} above ${impactPeak(b.signal, b.slo)} in ${b.minutes} of ${b.of} minutes, so a comparison with it understates trouble that never stops.`}
        </span>)}
        {!!report.baseline_experiments?.minutes && <span data-testid="baseline-experiments">
          {` ${report.baseline_experiments.minutes} baseline minutes left out: audited experiments `}
          {report.baseline_experiments.runs.map(run => run.run_id.slice(0, 8)).join(', ')} and 5 min of recovery after each.
        </span>}</dd></div>
      {report.user_impact && <div><dt>Entry point</dt>
        <dd>{impactLabel[report.user_impact.status]} Workload: {report.user_impact.workload.status}.
          {report.user_impact.status === 'evaluated' && <span data-testid="impact-summary">{report.user_impact.windows.length
            ? ` User impact: ${report.user_impact.windows.map(w => `${w.service} ${label(w.signal)} ${clock(w.first_minute_end - 60).slice(0, 5)}–${clock(w.last_minute_end)}, peak ${impactPeak(w.signal, w.peak)}`).join('; ')}.`
            : ' User impact: none in this window.'}</span>}</dd></div>}
      {report.log_cross_check?.map(check => <div key={check.access_log} data-testid={`log-cross-check-${check.access_log}`}>
        <dt>Access log {check.access_log}</dt><dd>{crossCheckText(check)}</dd></div>)}
      {report.network_paths?.map(f => <div key={`${f.caller}-${f.first_minute_end}`} data-testid={`network-path-${f.caller}-${f.first_minute_end}`}>
        <dt>Path {f.caller} → {f.callee}</dt><dd>{networkPathText(f)}
          {onDrafted && report.resource_scope === 'host' && namespace &&
            <PathDraft finding={f} profileId={namespace} onDrafted={onDrafted} />}</dd></div>)}
      <div><dt>Not used in this analysis</dt><dd>{report.unavailable_inputs.join(', ') || 'Nothing: every input was collected.'}</dd></div>
      <div><dt>Model</dt><dd>{inspectionLabel[result.inspection_status]}
        {inspection && ` ${inspection.usage.requests} model calls, ${inspection.usage.reserved_tokens.toLocaleString()} tokens reserved.`}</dd></div>
    </dl>
  </div>;
}
