import React, { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { RefreshCw, Scale } from 'lucide-react';
import { api } from '../lib/api';
import { Button, Panel, StateBlock } from '../components/AnalyzePrimitives';
import { QueryFeedback } from '../components/QueryFeedback';
import { VerdictReport, verdictDisplay, verdictEffect, verdictRunId } from '../lib/verdict';
import { resilienceStatus, runOutcomeStatus, verdictStatus } from '../lib/status';
import { StatusIndicator } from '../components/StatusIndicator';
import { outcomeLabel, runOutcome } from '../lib/runOutcome';
import { envOfInfraId } from '../lib/environments';
import { RunTimeline, type RunWindow } from '../components/RunTimeline';
import { AddRunToCatalog } from '../components/AddRunToCatalog';

// Resilience class, worded as what users felt; keys are the stored values (resilient = unaffected, collapsed = still affected).
const RESILIENCE_TEXT: Record<string, string> = {
  resilient: 'Users saw no impact over the run window',
  recovered: 'Users were affected, and the impact ended inside the run window',
  collapsed: 'Users were still affected when the run window closed, or a recovery check failed',
  untested: 'The run could not tell what users felt',
};

const hhmm = (epoch: number) => `${new Date(epoch * 1000).toISOString().slice(11, 16)} UTC`;
const peakText = (signal: string, peak: number) =>
  !signal.startsWith('latency') ? `${Number(peak.toFixed(3))}/s`
    : peak >= 1 ? `${peak.toFixed(2)} s` : `${Number((peak * 1000).toFixed(1))} ms`;

/** What Analyze saw over a run's own window: evidence for the verdict, with the exact window to re-run it. */
function RunWindowEvidence({ effect }: { effect: RunWindow }) {
  const { window: w } = effect;
  return <div className="rounded border border-industrial-800 bg-industrial-950 p-3 text-xs text-zinc-300" data-testid="verdict-run-window">
    <h3 className="font-semibold text-zinc-400">Analyze over this run's window</h3>
    <p className="mt-1 text-zinc-500">
      {hhmm(w.observation_start)} for {w.observation_minutes} min, baseline the 2 h before {hhmm(w.baseline_end)}. Re-run it on the
      Analyze page with Specific window and this fixed baseline end.</p>
    {effect.baseline && effect.baseline.status !== 'clean' && <p data-testid="verdict-run-window-baseline"
      className={`mt-1 ${effect.baseline.status === 'moved' ? 'text-zinc-400' : 'text-recovered'}`}>{effect.baseline.detail}</p>}
    {effect.status !== 'pending' && <ul className="mt-2 space-y-1">
      {(effect.impact_windows ?? []).map(i => <li key={`${i.service}-${i.signal}-${i.first_minute_end}`}>
        User impact: {i.service} {i.signal.replace(/_/g, ' ')} {hhmm(i.first_minute_end - 60)}–{hhmm(i.last_minute_end)}, peak {peakText(i.signal, i.peak)}
        {i.baseline_p95 != null && i.material_limit != null &&
          ` (normal ${peakText(i.signal, i.baseline_p95)}, counted as impact above ${peakText(i.signal, i.material_limit)})`}</li>)}
      {(effect.eligible ?? []).map(e => <li key={e.unit}>Flagged #{e.rank ?? '—'}: {e.unit}{e.signals.length ? ` (${e.signals.join(', ').replace(/_/g, ' ')})` : ''}</li>)}
      {(effect.network_paths ?? []).map(n => <li key={`${n.caller}-${n.callee}`}>Path {n.caller} → {n.callee}: {n.status.replace(/_/g, ' ')}</li>)}
      {!effect.impact_windows?.length && !effect.eligible?.length && !effect.network_paths?.length && <li>Nothing flagged in this window.</li>}
    </ul>}
  </div>;
}

function detail(value: unknown): string {
  return value === null || value === undefined || value === '' ? '—' : String(value);
}

// --- START MODIFICATION ---
// Present the persisted operational verdict using the legacy GUI's stakeholder fields.
/** summary: the Overview's focal card - the answer and its timeline, with the evidence one click away on the Verdict page. */
export const EvaluationPage: React.FC<{ summary?: boolean }> = ({ summary = false }) => {
  // ?run=<run id> opens that run's verdict, whatever its environment; otherwise the last saved verdict.
  const [hostRun, setHostRun] = useState<string | null>(() => new URLSearchParams(window.location.search).get('run'));
  const choose = (runId: string | null) => {
    setHostRun(runId);
    const url = new URL(window.location.href);
    if (runId) url.searchParams.set('run', runId); else url.searchParams.delete('run');
    window.history.replaceState(window.history.state, '', url);
  };
  const query = useQuery({
    queryKey: hostRun ? ['run-verdict', hostRun] : ['last-verdict'],
    queryFn: () => (hostRun ? api.getRunVerdict(hostRun) : api.getLastVerdict()),
    retry: false,
    // a verdict re-reads while its run-window Analyze is still waiting for the telemetry to settle
    refetchInterval: q => (!hostRun ? 10000
      : (q.state.data as VerdictReport | undefined)?.metadata?.effect && verdictEffect(q.state.data as VerdictReport)?.status === 'pending' ? 30000 : false),
  });
  // the saved verdict can be older than the newest run: a run that failed to inject saves none
  const history = useQuery({ queryKey: ['history'], queryFn: api.getHistory, refetchInterval: 5000, retry: false });
  // one source list for every environment: History's finished runs, newest first
  const finished = (history.data?.runs ?? []).filter(run => runOutcome(run) !== 'running').slice(0, 50);

  const { data, error, refetch, isFetching } = query;
  const report = data as VerdictReport | undefined;
  const display = report ? verdictDisplay(report) : null;
  const runId = report ? verdictRunId(report) : null;
  const effect = report ? verdictEffect(report) : null;
  const checks = Array.isArray(report?.checks) ? report.checks : [];
  type Peer = { name: string; target: string; outcome?: string; recovery?: string; effect?: { detail?: string } };
  const peers = (Array.isArray(report?.metadata?.peers) ? report!.metadata!.peers : []) as Peer[];
  const passed = checks.filter((check) => check.passed).length;
  const missingReport = (error as Error & { status?: number } | null)?.status === 404;
  const latest = history.data?.runs?.[0];
  const newerRun = !hostRun && report && latest && latest.run_id !== runId ? latest : null;
  const resilience = typeof report?.metadata?.resilience === 'string' ? report.metadata.resilience : null;
  const shownEnv = envOfInfraId(history.data?.runs?.find(run => run.run_id === (hostRun ?? runId))?.infra_id);
  // Bare Metal keeps the run-window Analyze in effect; a Chaos Mesh run keeps its injection effect there and the
  // run-window Analyze in run_window (chaosgen/api/routes/verdict.py _rate_kubernetes_run)
  const windowed = (value: unknown) => (value as RunWindow | undefined)?.window ? value as RunWindow : null;
  const runWindow = windowed(report?.metadata?.run_window) ?? windowed(report?.metadata?.effect);
  const resilienceReason = typeof report?.metadata?.resilience_reason === 'string' ? report.metadata.resilience_reason : null;
  const resiliencePending = typeof report?.metadata?.resilience_pending === 'string' ? report.metadata.resilience_pending : null;
  // pass, fail and inconclusive runs always save a verdict: if History has one the card has not
  // fetched yet, fetch it now instead of waiting for the next poll
  const JUDGED = ['pass', 'fail', 'inconclusive'];
  // a host run keeps its verdict with its receipt, never as the last saved verdict: offer it instead of waiting
  const newerHost = !!newerRun && envOfInfraId(newerRun.infra_id).kind === 'host';
  const verdictPending = !!newerRun && !newerHost && JUDGED.includes(runOutcome(newerRun));
  const newerId = newerRun?.run_id;
  useEffect(() => {
    if (!verdictPending) return;
    void refetch();
    const retry = window.setInterval(() => void refetch(), 2000); // until the newer verdict is the one shown
    return () => window.clearInterval(retry);
  }, [verdictPending, newerId, refetch]);

  return (
    <div id="operational-verdict" className="space-y-4">
      <Panel className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="flex items-center gap-2 text-lg font-bold tracking-tight text-zinc-100">
            <Scale className="h-5 w-5 text-cyan-400" /> {summary ? 'Latest verdict' : 'Operational verdict'}
          </h2>
          <p className="mt-1 text-xs text-zinc-400">
            Two questions: did the system checks pass, and what did users feel?
          </p>
        </div>
        {summary && report && <Link to="/evaluation" className="ml-auto text-xs text-cyan-400 hover:text-cyan-300" data-testid="verdict-full-link">
          Full verdict and evidence →</Link>}
        <Button
          type="button"
          onClick={() => void refetch()}
          disabled={isFetching}
          className="flex items-center gap-2 rounded border border-industrial-700 px-3 py-2 text-xs text-zinc-200 hover:bg-industrial-800 disabled:opacity-50"
        >
          <RefreshCw className="h-3.5 w-3.5" /> Refresh outcome
        </Button>
      </Panel>

      {!summary && finished.length > 0 && (
        <Panel className="flex flex-wrap items-center gap-3 text-xs text-zinc-400">
          <label htmlFor="verdict-source">Show the verdict of</label>
          <select id="verdict-source" aria-label="Verdict source" value={hostRun ?? ''} onChange={e => choose(e.target.value || null)}
            className="rounded border border-industrial-800 bg-industrial-950 px-2 py-1 text-zinc-200">
            <option value="">the latest saved verdict</option>
            {finished.map(run => <option key={run.run_id} value={run.run_id}>
              {run.name} · {envOfInfraId(run.infra_id).name} · {outcomeLabel(runOutcome(run)).toUpperCase()}
              {run.started_at ? ` · ${String(run.started_at).slice(0, 16).replace('T', ' ')}` : ''}
            </option>)}
          </select>
        </Panel>
      )}
      {!(missingReport && !report) && <QueryFeedback label="Operational verdict" query={query} />}
      {missingReport && !report && <StateBlock title="No chaos outcome yet.">Run an experiment with expectations, then refresh this page.</StateBlock>}
      {report && display ? (
        <section className="space-y-5 rounded-lg border border-industrial-800 bg-industrial-900 p-6">
          {newerRun && (
            <p className="rounded border border-recovered-border bg-recovered-muted px-3 py-2 text-xs text-recovered" data-testid="verdict-newer-run">
              {newerHost && runOutcome(newerRun) !== 'running' ? <>
                  Latest run {newerRun.name} is a {envOfInfraId(newerRun.infra_id).name} run that ended {outcomeLabel(runOutcome(newerRun)).toUpperCase()}.{' '}
                  <button type="button" className="underline" onClick={() => choose(newerRun.run_id)}>Open its verdict</button>.{' '}
                </>
                : runOutcome(newerRun) === 'running'
                ? `Latest run ${newerRun.name} is still running. `
                : verdictPending
                  ? `Latest run ${newerRun.name} ended ${outcomeLabel(runOutcome(newerRun)).toUpperCase()}; loading its verdict. `
                  : `Latest run ${newerRun.name} ended ${outcomeLabel(runOutcome(newerRun)).toUpperCase()} and saved no verdict of its own. `}
              Showing the last saved verdict, from {detail(report.experiment_name)} (earlier).
            </p>
          )}
          {/* 1. The answer: two axes, then one sentence. Said once; the long reason is in the evidence below. */}
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs text-zinc-500">Users</span>
              <StatusIndicator status={resilienceStatus(resilience ?? (resiliencePending ? 'not_judged' : null))} testId="verdict-resilience"
                title={resilience ? resilienceReason ?? RESILIENCE_TEXT[resilience]
                  : resiliencePending ?? `Not available for ${shownEnv.name} runs yet: their verdict records pass/fail checks, not a resilience class.`} />
              <span className="ml-2 text-xs text-zinc-500">System checks</span>
              <StatusIndicator status={verdictStatus(report)} variant="compact" testId="verdict-status" className="text-xs" />
            </div>
            <h2 className="mt-3 text-lg font-semibold text-zinc-100">
              {/* the API words a pass that users felt (recovered / collapsed): ExpectationVerdictReport.stakeholder_headline */}
              {report.presentation?.headline || (display.label === 'INCONCLUSIVE' ? 'Run outcome could not be verified' : display.label === 'UNVERIFIED' ? 'No verification checks were recorded' : display.label === 'UNKNOWN' ? 'Outcome is unavailable' : detail(report.verdict))}
            </h2>
            <p className="mt-1 text-xs text-zinc-500">
              {detail(report.experiment_name)}{report.evaluated_at ? ` · judged ${String(report.evaluated_at).slice(0, 16).replace('T', ' ')} UTC` : ''}
            </p>
          </div>

          {/* 2. What happened: the timeline, then one line per fact */}
          {runWindow ? <RunTimeline effect={runWindow} resilience={resilience} />
            : !summary && <p className="rounded border border-industrial-800 bg-industrial-950 p-3 text-xs text-zinc-500" data-testid="verdict-run-window-unavailable">
              Analyze over this run's window: {resilience === 'untested' ? 'not run, because the fault did not run to a usable answer.'
                : resiliencePending ? resiliencePending
                : resilience ? 'not read for this run. Open Analyze with Specific window over the run\'s time to see it.'
                : `not available for ${shownEnv.name} runs yet. Open Analyze with Specific window over the run's time to see it.`}</p>}
          {summary && peers.length > 0 && (
            <div className="rounded border border-industrial-800 bg-industrial-950 p-3 text-xs" data-testid="verdict-peers">
              <h3 className="font-semibold text-zinc-400">Parallel steps in this run</h3>
              <p className="mt-1 text-zinc-500">
                Main step ({detail(report.experiment_name)}): {detail(report.metadata?.main_outcome)}. The run is only as
                good as its worst step.
              </p>
              <ul className="mt-2 space-y-1 text-zinc-300">
                {peers.map((peer) => (
                  <li key={peer.name}>
                    <span className="font-semibold">{detail(peer.outcome)}</span> · {peer.name} on {peer.target}
                    {peer.effect?.detail ? ` · ${peer.effect.detail}` : ''}
                    {peer.recovery ? ` · recovery ${peer.recovery}` : ''}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {!summary && <>
          <dl className="grid grid-cols-[7rem_1fr] gap-x-4 gap-y-2 text-xs">
            {(runWindow?.impact_windows ?? []).length > 0 && <>
              <dt className="text-zinc-500">User impact</dt>
              <dd className="space-y-0.5 text-zinc-200" data-testid="verdict-impact">
                {runWindow!.impact_windows!.map(i => <div key={`${i.service}-${i.signal}-${i.first_minute_end}`}>
                  {i.service} {i.signal.replace(/_/g, ' ')} · {hhmm(i.first_minute_end - 60)}–{hhmm(i.last_minute_end)} · peak {peakText(i.signal, i.peak)}
                  {i.baseline_p95 != null && <span className="text-zinc-500"> (normal {peakText(i.signal, i.baseline_p95)})</span>}
                </div>)}
              </dd>
            </>}
            <dt className="text-zinc-500">Fault effect</dt>
            <dd className="text-zinc-200" data-testid="verdict-effect">
              {effect ? `${effect.status.replace('_', ' ')} · ${effect.detail}` : 'not recorded for this run'}
            </dd>
            <dt className="text-zinc-500">Checks</dt>
            <dd className="space-y-1">
              {checks.length ? checks.map((check, index) => (
                <div key={`${check.id}-${index}`} className="flex flex-wrap items-center gap-2">
                  <StatusIndicator variant="compact" className="font-bold"
                    status={runOutcomeStatus(check.passed ? 'pass' : check.inconclusive ? 'inconclusive' : 'fail')} />
                  <span className="text-zinc-100">{check.id}</span>
                  {check.observed != null || check.threshold != null
                    ? <span className="text-zinc-500">observed {detail(check.observed)} · target {detail(check.op)} {detail(check.threshold)}</span>
                    : <span className="text-zinc-400">{check.message}</span>}
                </div>
              )) : <span className="text-recovered">No verification checks were recorded for this outcome.</span>}
            </dd>
          </dl>
          {peers.length > 0 && (
            <div className="rounded border border-industrial-800 bg-industrial-950 p-3 text-xs" data-testid="verdict-peers">
              <h3 className="font-semibold text-zinc-400">Parallel steps in this run</h3>
              <p className="mt-1 text-zinc-500">
                Main step ({detail(report.experiment_name)}): {detail(report.metadata?.main_outcome)}. The run is only as
                good as its worst step.
              </p>
              <ul className="mt-2 space-y-1 text-zinc-300">
                {peers.map((peer) => (
                  <li key={peer.name}>
                    <span className="font-semibold">{detail(peer.outcome)}</span> · {peer.name} on {peer.target}
                    {peer.effect?.detail ? ` · ${peer.effect.detail}` : ''}
                    {peer.recovery ? ` · recovery ${peer.recovery}` : ''}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {/* an answered Bare Metal scenario run marks its Catalog entry KNOWN or is added as a new one; a Kubernetes batch
              does it from its batch verdict */}
          {report.metadata?.source === 'host_scenario' && typeof report.metadata?.run_id === 'string' && (
            <AddRunToCatalog key={report.metadata.run_id} environment="host" runId={report.metadata.run_id}
              outcome={typeof report.metadata?.run_outcome === 'string' ? report.metadata.run_outcome : null}
              defaultName={report.experiment_name ?? ''}
              sourceEntry={typeof report.metadata?.source_template === 'string' ? report.metadata.source_template : null}
              resilience={resilience} />
          )}

          {/* 3. Everything behind the answer, for questions: nothing here is dropped, only folded */}
          <details className="rounded border border-industrial-800 bg-industrial-950 text-xs text-zinc-300" data-testid="verdict-details">
            <summary className="cursor-pointer px-3 py-2 font-semibold text-zinc-400">Details and evidence</summary>
            <div className="space-y-4 border-t border-industrial-800 p-3">
              {resilienceReason && <section>
                <h3 className="font-semibold text-zinc-400">Why users are rated {resilienceStatus(resilience).label.toLowerCase()}</h3>
                <p className="mt-1 text-zinc-300" data-testid="verdict-resilience-reason">{resilienceReason}</p>
              </section>}
              <section className="grid gap-3 sm:grid-cols-2">
                <div><h3 className="font-semibold text-zinc-400">What we claimed</h3>
                  <p className="mt-1 whitespace-pre-wrap text-zinc-300">{detail(report.claim)}</p></div>
                <div><h3 className="font-semibold text-zinc-400">Why the checks {display.label === 'PASS' ? 'passed' : 'ended this way'}</h3>
                  <p className="mt-1 whitespace-pre-wrap text-zinc-300">{detail(report.rationale)}</p></div>
              </section>
              <section>
                <h3 className="font-semibold text-zinc-400">Where to improve</h3>
                {report.presentation?.improvement_notes?.length ? (
                  <ul className="mt-1 list-disc space-y-1 pl-5 text-zinc-300">
                    {report.presentation.improvement_notes.map((note) => <li key={note}>{note}</li>)}
                  </ul>
                ) : <p className="mt-1 text-zinc-500">No improvement guidance was saved with this verdict.</p>}
              </section>
              {checks.some(c => c.observed != null || c.threshold != null) && <section>
                <h3 className="font-semibold text-zinc-400">How each check was measured</h3>
                <ul className="mt-1 space-y-2">
                  {checks.filter(c => c.observed != null || c.threshold != null).map((check, index) => (
                    <li key={`${check.id}-${index}`}>
                      <span className="text-zinc-100">{check.id}</span>
                      <span className="text-zinc-500"> · {check.required ? 'required' : 'optional'} · {check.check_type}</span>
                      <p className="mt-0.5 whitespace-pre-wrap break-all text-zinc-400">{check.message}</p>
                    </li>
                  ))}
                </ul>
              </section>}
              {runWindow && <RunWindowEvidence effect={runWindow} />}
              <section className="grid gap-2 text-zinc-400 sm:grid-cols-2 lg:grid-cols-4">
                <div>Run outcome: {detail(report.metadata?.run_outcome)}</div>
                <div>Hypothesis: {detail(report.metadata?.hypothesis_outcome)}</div>
                <div>Cleanup: {detail(report.metadata?.cleanup_status)}</div>
                <div>Recovery: {detail(report.metadata?.recovery_status)}</div>
                <div>Checks: {passed} passed / {checks.length - passed} missed</div>
                <div className="break-all sm:col-span-2 lg:col-span-3">run_id: {runId || 'unavailable'}</div>
              </section>
              {report.metadata?.journal_path != null && (
                <p className="break-all text-zinc-500">Journal: {detail(report.metadata.journal_path)}</p>
              )}
              <details>
                <summary className="cursor-pointer text-zinc-400">Raw verdict record</summary>
                <pre className="mt-2 max-h-96 overflow-auto rounded border border-industrial-800 bg-industrial-900 p-4 text-zinc-300">
                  {JSON.stringify(report, null, 2)}
                </pre>
              </details>
            </div>
          </details>
          </>}
        </section>
      ) : null}
    </div>
  );
};
// --- END MODIFICATION ---
