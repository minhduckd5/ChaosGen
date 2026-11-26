import { useState } from 'react';
import { useIsMutating, useMutation } from '@tanstack/react-query';
import { Button, Panel } from './AnalyzePrimitives';
import { api } from '../lib/api';
import type { CitedMeasurement, EvidenceResult } from '../lib/analyzeEvidence';
import { ANALYZE_MUTATION_KEY, CAPTURE_MUTATION_KEY } from '../lib/analyzeTelemetryJob';

const utc = (value: number) => new Date(value * 1000).toISOString();
const label = (value: string) => value.replace(/_/g, ' ');
const triageReason = {
  comparable_samples_within_range: 'The comparable samples stayed within the reference range.',
  deviation_needs_corroboration: 'A deviation needs review. Service impact is unverified.',
  incomplete_comparison: 'The comparison needs more evidence or a matching pod reference.',
  deviation_with_user_impact: 'A deviation overlaps a user-facing error or latency rise. Eligible to draft an experiment for review.',
  deviation_without_user_impact: 'A deviation needs review. No user-facing error or latency rise overlapped it.',
  isolated_excursions_only: 'Only single-minute excursions were seen. They are listed below and not treated as a deviation.',
};
const impactLabel = {
  evaluated: 'Entry-point errors and latency were compared with the reference.',
  no_baseline: 'Entry-point evidence was supplied without enough history to compare.',
  no_observations: 'Entry-point evidence had too few samples in the window. Impact is unknown.',
};
const inspectionLabel: Record<EvidenceResult['inspection_status'], string> = {
  not_requested: 'Model inspection was not requested.',
  unconfigured: 'Model inspection requires a server provider and gateway authentication.',
  unavailable: 'The configured model provider was unavailable.',
  complete: 'Model inspection completed.',
  partial: 'Model inspection was partial. See each service for its status.',
  no_services: 'The capture contained no services to inspect.',
};

function Measurements({ points }: { points: CitedMeasurement[] }) {
  return <ul className="space-y-1 pl-4">
    {points.map(point => <li key={point.evidence_id}>
      {label(point.signal)} · {point.value} {point.unit} · {utc(point.minute_end)} · {point.historical_position} historical range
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

export function EvidenceResults({ result }: { result: EvidenceResult }) {
  const { report, inspection } = result;
  return <div className="space-y-3 text-sm text-zinc-300">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div role="status">
        <h3 className="font-semibold text-zinc-100">{report.services.length} services in the capture</h3>
        <p>{utc(report.observation_start)} to {utc(report.observation_end)}</p>
        <p>{inspectionLabel[result.inspection_status]}</p>
        {inspection && <p>{inspection.usage.requests} model calls · {inspection.usage.reserved_tokens.toLocaleString()} tokens reserved</p>}
      </div>
      <Button onClick={() => download(result)}>Download evidence JSON</Button>
    </div>
    <p>{report.baseline_capture_sha256.length ? 'Historical ranges are descriptive. Workload matching is unverified.' : 'No historical baseline supplied.'}</p>
    {report.user_impact && <p>{impactLabel[report.user_impact.status]} Workload: {report.user_impact.workload.status}.</p>}
    {Object.entries(report.correlated_deviations ?? {}).map(([signal, row]) => <p key={signal} role="note" className="text-amber-200">
      Shared cause suspected: {label(signal)} deviated on {row.services.length} of {row.of} services at once. Treat these as one event, not separate faults.
    </p>)}
    <p>Unavailable inputs: {report.unavailable_inputs.join(', ')}</p>
    {report.services.map(service => {
      const review = inspection?.services.find(row => row.namespace === service.namespace && row.service === service.service);
      const triage = service.triage;
      const comparisons = Object.values(service.signals).map(row => row.baseline_comparison)
        .filter(comparison => comparison.status === 'historical_reference');
      const historicalSummary = comparisons.some(comparison => (comparison.outside_minutes ?? 0) > 0)
        ? 'Outside historical range'
        : comparisons.length ? 'Comparable samples within range' : 'Historical comparison unavailable';
      return <details key={JSON.stringify([service.namespace, service.service])} className="rounded border border-industrial-700 p-3">
        <summary className="cursor-pointer font-medium text-zinc-100">{service.namespace}/{service.service}
          {' · '}{historicalSummary}
          {triage && <> · Triage {triage.verdict.toUpperCase()}</>}
          {review && <> · {review.rejected_assessment ? 'Model assessment rejected' : label(review.assessment ?? review.status)}</>}
        </summary>
        <div className="mt-3 space-y-3">
          {triage && <div>
            <p>{triageReason[triage.reason]}</p>
            {triage.baseline_pod_binding !== 'same_pod' && <p>Reference pod match is unverified.</p>}
            {triage.common_cause_suspected && <p>This deviation appeared on many services together.</p>}
            {triage.experiment_eligible && <p>Eligible to draft only. Running an experiment still needs operator approval.</p>}
            {triage.corroborating_impact?.map(window => <p key={`${window.service}-${window.signal}-${window.first_minute_end}`}>
              {window.service} {label(window.signal)} · {window.minutes} min above range · peak {window.peak} · {utc(window.first_minute_end)}
            </p>)}
            {triage.isolated_excursions?.map(item => <p key={`iso-${item.signal}`}>
              {label(item.signal)} · isolated excursion · {item.outside_minutes} min outside range
            </p>)}
            {triage.attribution === 'temporal_overlap_only' && <p>Overlap in time only. The cause is not established.</p>}
            {triage.deviations.map(deviation => <p key={deviation.signal}>
              {label(deviation.signal)} · {deviation.outside_minutes} min outside range · {deviation.episodes} episodes ·
              longest {deviation.longest_episode_minutes} min
            </p>)}
          </div>}
          <div className="overflow-x-auto">
            <table className="w-full text-left">
              <thead><tr><th scope="col">Metric</th><th scope="col">Usable minutes</th><th scope="col">Minimum</th><th scope="col">Peak</th><th scope="col">Historical range</th><th scope="col">Outside minutes</th></tr></thead>
              <tbody>{Object.entries(service.signals).map(([signal, row]) => (
                <tr key={signal} className="border-t border-industrial-700">
                  <th scope="row" className="py-1 pr-3 font-normal">{label(signal)}</th>
                  <td>{row.usable_minutes}/{row.expected_minutes}</td>
                  {[row.minimum, row.peak].map((point, index) => <td key={index}>{point
                    ? <>{point.value} {row.unit}<time className="block text-xs" dateTime={utc(point.minute_end)}>{utc(point.minute_end)}</time></>
                    : '—'}</td>)}
                  <td>{row.baseline_comparison.p05 !== undefined && row.baseline_comparison.p95 !== undefined
                    ? `${row.baseline_comparison.p05}–${row.baseline_comparison.p95} ${row.unit}` : label(row.baseline_comparison.status)}</td>
                  <td>{row.baseline_comparison.outside_minutes ?? '—'}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
          {review?.reason && <p>Inspection reason: {label(review.reason)}</p>}
          {!!review?.baseline_deviations.length && <div><h4 className="font-medium">Baseline deviations</h4><Measurements points={review.baseline_deviations} /></div>}
          {!!review?.evidence?.length && <div><h4 className="font-medium">Model citations</h4><Measurements points={review.evidence} /></div>}
          {review?.rejected_assessment && <div><h4 className="font-medium text-amber-200">Rejected assessment for review</h4>
            <p>{label(review.rejected_assessment.assessment)} · {label(review.rejected_assessment.reason)}</p>
            <Measurements points={review.rejected_assessment.evidence} />
          </div>}
        </div>
      </details>;
    })}
  </div>;
}

export function EvidenceCapturePanel() {
  const [observations, setObservations] = useState<File[]>([]);
  const [baseline, setBaseline] = useState<File[]>([]);
  const [httpObservation, setHttpObservation] = useState<File[]>([]);
  const [httpBaseline, setHttpBaseline] = useState<File[]>([]);
  const [confirmed, setConfirmed] = useState(false);
  const [inspectModel, setInspectModel] = useState(false);
  const busy = useIsMutating({ mutationKey: ANALYZE_MUTATION_KEY }) > 0;
  const analysis = useMutation({ mutationKey: CAPTURE_MUTATION_KEY, scope: { id: 'analyze-telemetry' }, retry: false,
    mutationFn: () => httpObservation.length || httpBaseline.length
      ? api.analyzeEvidence(observations, baseline, inspectModel, { observation: httpObservation[0], baseline: httpBaseline })
      : api.analyzeEvidence(observations, baseline, inspectModel) });
  const tooMany = observations.length > 7 || baseline.length > 7 || httpObservation.length > 1 || httpBaseline.length > 7;
  const needsHttp = httpBaseline.length > 0 && httpObservation.length === 0;

  return <Panel aria-labelledby="evidence-heading">
    <div className="space-y-4">
      <div>
        <h2 id="evidence-heading" className="font-semibold text-zinc-100">Offline analysis</h2>
        <p className="text-sm text-zinc-400">Analyze a dataset pulled earlier with <code>collect_pod_resource_capture.py</code> and,
          optionally, <code>collect_http_evidence.py</code>. Compare up to seven observation captures with up to seven
          earlier baseline captures. Combined upload limit: 16 MiB.</p>
      </div>
      <div className="flex flex-wrap gap-4 text-sm text-zinc-300">
        <label className="min-w-48 flex-1">Observation captures (JSON)
          <input type="file" className="mt-2 block w-full" accept=".json,application/json" multiple disabled={busy}
            onChange={event => { setObservations(Array.from(event.target.files ?? [])); setConfirmed(false); analysis.reset(); }} />
        </label>
        <label className="min-w-48 flex-1">Historical baseline captures (optional)
          <input type="file" className="mt-2 block w-full" accept=".json,application/json" multiple disabled={busy}
            onChange={event => { setBaseline(Array.from(event.target.files ?? [])); setConfirmed(false); analysis.reset(); }} />
        </label>
      </div>
      <div className="flex flex-wrap gap-4 text-sm text-zinc-300">
        <label className="min-w-48 flex-1">Entry-point error and latency evidence (optional)
          <input type="file" className="mt-2 block w-full" accept=".json,application/json" disabled={busy}
            onChange={event => { setHttpObservation(Array.from(event.target.files ?? [])); setConfirmed(false); analysis.reset(); }} />
        </label>
        <label className="min-w-48 flex-1">Earlier entry-point evidence (optional)
          <input type="file" className="mt-2 block w-full" accept=".json,application/json" multiple disabled={busy}
            onChange={event => { setHttpBaseline(Array.from(event.target.files ?? [])); setConfirmed(false); analysis.reset(); }} />
        </label>
      </div>
      <label className="flex items-center gap-2 text-sm text-zinc-300">
        <input type="checkbox" checked={confirmed} disabled={busy} onChange={event => setConfirmed(event.target.checked)} />
        These files contain synthetic lab aggregates only.
      </label>
      <label className="flex items-center gap-2 text-sm text-zinc-300">
        <input type="checkbox" checked={inspectModel} disabled={busy} onChange={event => setInspectModel(event.target.checked)} />
        Also send flagged services to the configured model for review.
      </label>
      {tooMany && <p role="alert">Select no more than seven files per group and one entry-point evidence file.</p>}
      {needsHttp && <p role="alert">Earlier entry-point evidence needs the entry-point evidence for the observation.</p>}
      <Button variant="primary" disabled={!confirmed || !observations.length || tooMany || needsHttp || busy} onClick={() => analysis.mutate()}>
        {analysis.isPending ? 'Analyzing evidence…' : 'Analyze evidence'}
      </Button>
      {analysis.error && <p role="alert" className="text-sm text-amber-300">{analysis.error.message}</p>}
      {analysis.data && <EvidenceResults result={analysis.data} />}
    </div>
  </Panel>;
}
