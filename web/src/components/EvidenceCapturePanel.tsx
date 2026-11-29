import { useState } from 'react';
import { useIsMutating, useMutation } from '@tanstack/react-query';
import { Button, Panel } from './AnalyzePrimitives';
import { EvidenceResults } from './EvidenceResults';
import { api } from '../lib/api';
import { ANALYZE_MUTATION_KEY, CAPTURE_MUTATION_KEY } from '../lib/analyzeTelemetryJob';

export { EvidenceResults };

export function EvidenceCapturePanel({ onDrafted }: { onDrafted?: () => void } = {}) {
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
      {analysis.data && <EvidenceResults result={analysis.data} onDrafted={onDrafted} />}
    </div>
  </Panel>;
}
