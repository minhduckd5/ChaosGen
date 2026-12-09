import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { Sparkles } from 'lucide-react';
import { api } from '../lib/api';
import type { LiveWindow } from '../lib/analyzeEvidence';
import { CatalogMatch } from './CatalogMatch';
import { anomalyLabel, type AutoGeneration, type CatalogLookup, type GeneratedAnomaly, type GeneratedScenario, type GenerateResult } from '../lib/hostFaults';
import { loadGenerated } from './HostScenarioBuilder';

const button = 'inline-flex items-center gap-1 rounded border px-3 py-1.5 text-xs disabled:opacity-60';

function Card({ s, anomalies, onLoad }: { s: GeneratedScenario; anomalies: GeneratedAnomaly[]; onLoad: () => void }) {
  return <li className="rounded border border-industrial-800 bg-industrial-950/50 p-3 text-xs" data-testid={`generated-${s.name}`}>
    <div className="flex flex-wrap items-center gap-2">
      <span className="font-semibold text-zinc-100">{s.name}</span>
      <span className="rounded border border-industrial-700 px-1.5 text-[10px] uppercase tracking-wider text-zinc-400">
        {s.mode === 'combined' ? `combined · ${s.group_id}` : 'one anomaly'}</span>
      <span className="text-zinc-500">about {s.estimated_seconds}s of faults</span>
      <button type="button" className={`${button} ml-auto border-cyan-800 text-cyan-300`} onClick={onLoad}>Load into Run builder</button>
    </div>
    {s.why && <p className="mt-1 text-zinc-300">{s.why}</p>}
    <p className="mt-1 text-zinc-400">Explains: {s.explains.map((id, i) => <span key={id} title={id}>{i ? '; ' : ''}{anomalyLabel(id, anomalies)}</span>)}</p>
    {!!s.adjustments?.length && <ul className="mt-1 text-zinc-400" data-testid="generated-adjustments">
      {s.adjustments.map(a => <li key={a}>{a}</li>)}</ul>}
    <ol className="mt-2 space-y-1">
      {s.request.stages.map((stage, i) => <li key={i} className="flex flex-wrap items-center gap-1">
        <span className="text-zinc-500">{i === 0 ? 'starts' : 'then'}</span>
        {stage.steps.map((st, j) => <span key={j} className="rounded border border-industrial-700 px-1.5 text-zinc-200">
          {st.fault}{st.dose ? ` ${st.dose}` : ''} on {st.unit}, {st.seconds}s</span>)}
      </li>)}
    </ol>
  </li>;
}

const TITLE = 'Generate chaos scenarios from these anomalies';

/** The same panel where the generator cannot plan this environment's faults yet, so it never moves or disappears. */
export function ScenarioGeneratorUnavailable({ envName }: { envName: string }) {
  return <section className="ui-panel mt-4 space-y-2 text-xs" data-testid="scenario-generator" aria-labelledby="generator-title">
    <h3 id="generator-title" className="flex items-center gap-2 text-sm font-semibold text-zinc-100">
      <Sparkles className="h-4 w-4 text-cyan-400" aria-hidden /> {TITLE}</h3>
    <p className="text-zinc-400" data-testid="generator-unavailable">Not available for {envName} yet: the generator plans faults
      for Bare Metal profiles and the Boutique lab. Use Draft fault on an eligible service to test one finding.</p>
  </section>;
}

/** Track A: chaos scenarios generated from the anomalies this Analyze window caught. Proposals only: loading one
 *  fills the Run builder, where Check, Send to queue and Arm stay with the operator. */
export function ScenarioGenerator({ profileId, window: w, model, onLoaded, auto }: {
  profileId: string; window: LiveWindow; model?: string; onLoaded: () => void;
  auto?: { status: string; reason?: string; anomalies?: number; started_at?: number; catalog?: CatalogLookup };
}) {
  const client = useQueryClient();
  const [mode, setMode] = useState<'mix' | 'per_anomaly'>('mix');
  const [useModel, setUseModel] = useState(false);
  // anyway: the operator asks for a new experiment although a KNOWN entry answered this incident
  const generate = useMutation({ mutationFn: (anyway: boolean = false) => api.generateHostScenarios(profileId, {
    observation_start: w.observation_start, observation_minutes: Math.round((w.observation_end - w.observation_start) / 60),
    baseline_end: w.baseline_end, baseline_hours: Math.max(1, Math.round((w.baseline_end - w.baseline_start) / 3600)),
    mode, use_model: useModel, ...(anyway ? { generate_anyway: true } : {}) }),
    onSuccess: () => client.invalidateQueries({ queryKey: ['host-proposals'] }) });
  const result: GenerateResult | undefined = generate.data;
  // a started automatic generation: poll until it ends, so 0 filed (and why) is shown instead of "started" forever
  const autoRun = useQuery({ queryKey: ['auto-generation', profileId, auto?.started_at],
    queryFn: () => api.getAutoGeneration(profileId), enabled: auto?.status === 'started',
    refetchInterval: q => (!q.state.data || q.state.data.status === 'running' ? 3000 : false) });
  const ended: AutoGeneration | undefined = autoRun.data && autoRun.data.status !== 'running'
    && autoRun.data.started_at === auto?.started_at ? autoRun.data : undefined;
  const filedNow = ended?.filed ?? 0;
  useEffect(() => { if (filedNow) client.invalidateQueries({ queryKey: ['host-proposals'] }); }, [filedNow, client]);

  return <section className="ui-panel mt-4 space-y-3 text-xs" data-testid="scenario-generator" aria-labelledby="generator-title">
    <h3 id="generator-title" className="flex items-center gap-2 text-sm font-semibold text-zinc-100">
      <Sparkles className="h-4 w-4 text-cyan-400" aria-hidden /> {TITLE}</h3>
    <p className="text-zinc-500">Groups come only from shared evidence (overlapping in time, a deviation during the user impact, a shared
      network path, or one signal on several units). The model decides within each group whether to combine; anything without shared
      evidence, or that would not pass Check, is rejected.</p>
    <p className="text-zinc-400" data-testid="generator-purpose">Generate builds multi-stage scenarios across linked findings and files them in Pending approvals (it also runs by
      itself after an Analyze that finds a real anomaly); Draft fault (above, per service) puts one finding in the Run builder. Nothing is
      queued until you approve it.</p>
    <div className="flex flex-wrap items-center gap-3">
      <label className="text-zinc-400">Mode
        <select aria-label="Generation mode" className="ml-2 rounded border border-industrial-700 bg-industrial-950 px-2 py-1 text-zinc-200"
          value={mode} onChange={e => setMode(e.target.value as 'mix' | 'per_anomaly')}>
          <option value="mix">Mix: the model combines within evidence groups</option>
          <option value="per_anomaly">One scenario per anomaly</option>
        </select></label>
      <label className="flex items-center gap-2 text-zinc-400">
        <input type="checkbox" aria-label="Use the configured model" checked={useModel} onChange={e => setUseModel(e.target.checked)} />
        Use the configured model{model ? ` (${model})` : ''}. Sends the anomaly summary and unit names, no secrets. Off: a rule-based draft.
      </label>
      <button type="button" className={`${button} border-industrial-700 text-zinc-300`} disabled={generate.isPending}
        onClick={() => generate.mutate(false)}>{generate.isPending ? 'Generating…' : 'Generate'}</button>
    </div>
    {auto?.status === 'known' && <div data-testid="auto-generate-known" className="space-y-1">
      <CatalogMatch lookup={auto.catalog} />
      <p className="text-zinc-400">Automatic generation skipped: the Catalog already holds a judged experiment for this incident, so no model
        was called. Use Generate below for a new one anyway.</p></div>}
    {auto && auto.status !== 'known' && <p data-testid="auto-generate" className={auto.status === 'started' ? 'text-cyan-300' : 'text-zinc-500'}>
      {auto.status === 'started'
        ? <>Automatic generation started for {auto.anomalies} anomal{auto.anomalies === 1 ? 'y' : 'ies'}: the configured model proposes inside the
          generator's rules (rule draft if the model fails). Proposals appear in <Link className="underline" to="/telemetry#approvals">Pending approvals</Link>.</>
        : <>Automatic generation: {auto.reason}</>}</p>}
    {ended && <p data-testid="auto-generate-result" className={ended.filed ? 'text-zinc-300' : 'text-recovered'}>
      {ended.status === 'failed'
        ? <>Automatic generation failed ({ended.note || 'unknown cause'}). Use Generate to try again.</>
        : ended.filed
          ? <>Automatic generation filed {ended.filed} proposal(s) ({ended.source === 'model' ? 'model' : 'rule draft'}) in{' '}
            <Link className="underline" to="/telemetry#approvals">Pending approvals</Link>.</>
          : <>Automatic generation filed nothing{ended.rejected?.length ? `: every proposal broke the generator's rules (${ended.rejected.join('; ')})` : ''}.
            {' '}Use Generate to try again.</>}</p>}
    {generate.error && <p role="alert" className="text-collapsed">{(generate.error as Error).message}</p>}
    {result && <div className="space-y-2" data-testid="generator-result">
      <CatalogMatch lookup={result.catalog} />
      {result.status === 'known' && <p className="text-zinc-400" data-testid="generator-known">Nothing was generated
        {useModel ? ' and no model was called' : ''}: reuse the KNOWN entry, or{' '}
        <button type="button" className={`${button} border-industrial-700 text-zinc-300`} disabled={generate.isPending}
          onClick={() => generate.mutate(true)}>Generate a new experiment anyway</button></p>}
      {!!result.filed?.length && <p className="text-cyan-300" data-testid="generator-filed">Filed {result.filed.length} proposal(s) in{' '}
        <Link className="underline" to="/telemetry#approvals">Pending approvals</Link>, where you approve, reject or save them.</p>}
      {result.status !== 'known' && <p className="text-zinc-400">
        {result.anomalies.length} anomal{result.anomalies.length === 1 ? 'y' : 'ies'}, {result.groups.length} evidence group(s).{' '}
        {result.source === 'model' ? `Proposed by ${result.model ?? 'the model'}${result.retried ? ', after one retry with the rejection reasons' : ''}.` : 'Rule-based draft.'}
        {result.note ? ` ${result.note}.` : ''}</p>}
      {result.groups.map(g => <p key={g.id} className="text-zinc-400">{g.id}: {g.anomalies.map((id, i) => <span key={id} title={id}>{i ? '; ' : ''}{anomalyLabel(id, result.anomalies)}</span>)} (linked by {g.evidence.join(', ')})</p>)}
      {result.status === 'no_anomalies' && <p className="text-zinc-400">This window has no anomalies to generate from.</p>}
      {result.status === 'none_valid' && <p className="text-recovered">No proposal passed validation. See the rejected ones below.</p>}
      <ul className="space-y-2">{result.scenarios.map(s => <Card key={s.content_id} s={s} anomalies={result.anomalies} onLoad={() => { loadGenerated(profileId, s); onLoaded(); }} />)}</ul>
      {result.rejected.length > 0 && <details><summary className="cursor-pointer text-zinc-500">{result.rejected.length} rejected</summary>
        <ul className="mt-1 space-y-1">{result.rejected.map((r, i) => <li key={i} className="text-zinc-400">
          <span className="text-zinc-200">{r.scenario.name}</span>{r.round ? ` (round ${r.round})` : ''}: {r.reason}</li>)}</ul></details>}
    </div>}
  </section>;
}
