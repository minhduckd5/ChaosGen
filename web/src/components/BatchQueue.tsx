import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { Layers, Pencil, Play, Trash2, X } from 'lucide-react';
import { api } from '../lib/api';
import { draftFromBatch, hasDraftContent, pinOf, replaceDraft, type Draft } from '../lib/runDraft';
import type { BatchArmResult, BatchVerdict, PendingExperiment } from '../types';
import { ConfirmDialog } from './ConfirmDialog';
import { AddRunToCatalog } from './AddRunToCatalog';
import { StatusIndicator } from './StatusIndicator';
import { outcomeTextStatus, resilienceStatus } from '../lib/status';

interface Group { queueId: string; contentId: string; name: string; total: number; stages?: number; gap: number; steps: PendingExperiment[] }

export function batchGroups(rows: PendingExperiment[]): Group[] {
  const groups = new Map<string, Group>();
  for (const row of rows) {
    if (!row.batch || row.consumed) continue;
    // each Send to queue is its own copy; entries queued before queue_id existed fall back to content_id
    const queueId = row.batch.queue_id || row.batch.content_id;
    const group = groups.get(queueId) ?? {
      queueId, contentId: row.batch.content_id, name: row.batch.name, total: row.batch.steps_total,
      stages: row.batch.stages_total,
      gap: row.batch.gap_seconds ?? 30, steps: [],
    };
    group.steps.push(row);
    groups.set(queueId, group);
  }
  for (const group of groups.values())
    group.steps.sort((a, b) => a.batch!.stage - b.batch!.stage || a.batch!.step - b.batch!.step);
  return [...groups.values()];
}

function blocker(group: Group): string | null {
  if (group.steps.length !== group.total) return `Incomplete: ${group.steps.length} of ${group.total} steps. Send it again from Run.`;
  const waiting = group.steps.find(s => s.readiness_state && s.readiness_state !== 'ready');
  if (waiting) return `Stage ${waiting.batch!.stage} is not ready: ${(waiting.readiness_reasons || []).join('; ') || waiting.readiness_state}`;
  return null;
}

function armText(group: Group): string {
  const stages = new Set(group.steps.map(s => s.batch!.stage)).size;
  const parallel = group.steps.some(s => s.batch!.mode === 'parallel');
  return `Injects ${group.total} fault(s) in ${stages} stage(s)${stages > 1 ? `, waiting ${group.gap}s between stages` : ''}`
    + `${parallel ? '; faults in a parallel stage run at the same time' : ''}. It stops at the first stage that does not PASS or at HALT.`;
}

/** An outcome's icon and role, with `text` (default: the outcome itself) as the label. */
const Outcome = ({ value, text, bold = false }: { value: string; text?: string; bold?: boolean }) =>
  <StatusIndicator variant="compact" status={{ ...outcomeTextStatus(value), ...(text ? { label: text } : {}) }}
    className={`align-text-bottom ${bold ? 'font-semibold' : ''}`} />;

/** The saved verdict of a batch: overall, then each stage with its steps, then each service. */
/** Which batch summary the operator cleared from this page. The verdict itself stays saved and audited. */
const CLEARED_KEY = 'chaosgen.cleared-batch-verdict';
const verdictKey = (v: BatchVerdict) => `${v.content_id}|${v.finished_at ?? ''}`;
const clearedVerdict = () => { try { return localStorage.getItem(CLEARED_KEY); } catch { return null; } };

export function BatchVerdictView({ verdict, title, onClear }: { verdict: BatchVerdict; title: string; onClear?: () => void }) {
  return (
    <div className="rounded border border-industrial-800 p-3 space-y-2" data-testid="batch-verdict">
      {onClear && (
        <button type="button" onClick={onClear} title="Hide this summary here. The verdict stays in Audit, History and Verdict."
          className="float-right ml-2 inline-flex items-center gap-1 px-2 py-0.5 rounded border border-industrial-700 text-zinc-400 hover:text-zinc-200">
          <X className="w-3 h-3" /> Clear
        </button>
      )}
      <div>
        <span className="text-zinc-500">{title}</span>{' '}
        <Outcome value={verdict.outcome} text={`${verdict.batch}: ${verdict.headline}`} bold />
        {verdict.finished_at && <span className="text-zinc-500"> · {new Date(verdict.finished_at).toLocaleString()}{verdict.armed_by ? ` by ${verdict.armed_by}` : ''}</span>}
      </div>
      {verdict.save_error && <p className="text-amber-300">The verdict could not be saved: {verdict.save_error}</p>}
      {verdict.resilience && (
        <p data-testid="batch-resilience" className="text-zinc-300">
          <span className="text-zinc-500">Users</span>{' '}
          <StatusIndicator status={resilienceStatus(verdict.resilience.class)} />
          {' · '}{verdict.resilience.reason}
        </p>
      )}
      <ol className="space-y-1">
        {verdict.stages.map(stage => (
          <li key={stage.stage}>
            <Outcome value={stage.outcome} text={`stage ${stage.stage} (${stage.mode}): ${stage.outcome}`} />
            <ul className="ml-4 text-zinc-400">
              {stage.steps.map(s => <li key={s.name}><Outcome value={s.outcome} /> · {s.name} on {s.target}
                {s.effect ? ` · ${s.effect}` : ''}{s.reason ? ` · ${s.reason}` : ''}
                {s.recovery && s.recovery !== 'pass' ? ` · recovery ${s.recovery}` : ''}{s.cleanup && s.cleanup !== 'pass' ? ` · cleanup ${s.cleanup}` : ''}</li>)}
            </ul>
          </li>
        ))}
      </ol>
      <div>
        <div className="text-zinc-500">By service</div>
        <ul className="ml-4">
          {verdict.services.map(s => <li key={s.target}><Outcome value={s.outcome} /> · {s.target}
            <span className="text-zinc-500"> ({s.results.map(r => `stage ${r.stage} ${r.outcome}`).join(', ')})</span></li>)}
        </ul>
      </div>
      {/* a verdict saved before runs were kept one per send has no queue_id: it cannot name the run it came from */}
      {verdict.queue_id && <AddRunToCatalog key={verdict.queue_id} environment="kubernetes" runId={verdict.queue_id}
        outcome={verdict.outcome} defaultName={verdict.batch} sourceEntry={verdict.source_template}
        resilience={verdict.resilience?.class} />}
      {verdict.queue_id && <EditRun key={`edit-${verdict.queue_id}`} queueId={verdict.queue_id} />}
    </div>
  );
}

/** Load the batch this run approved into the Run builder, on its profile, with the Catalog entry and the generated
 *  proposal it came from: a dose raised after a run with no answer still answers the same incident. Never queues. */
function EditRun({ queueId }: { queueId: string }) {
  const navigate = useNavigate();
  const [replacing, setReplacing] = useState<Draft | null>(null);
  const open = (draft: Draft) => { replaceDraft(draft); navigate('/experiments?tab=run'); };
  const load = useMutation({
    mutationFn: () => api.batchRunRequest(queueId),
    onSuccess: run => {
      const draft = { ...draftFromBatch(run.batch), profile: run.infra_id || pinOf(run.batch),
        source: run.source_template || undefined, proposal: run.source_proposal || undefined };
      if (hasDraftContent()) setReplacing(draft); else open(draft);
    },
  });
  return (
    <div>
      <button type="button" onClick={() => load.mutate()} disabled={load.isPending}
        title="Open this run's batch in the Run builder to change a dose or a target. Check and Send stay there."
        className="inline-flex items-center gap-1 px-2 py-0.5 rounded border border-industrial-700 text-zinc-300 hover:text-zinc-100 disabled:opacity-50">
        <Pencil className="w-3 h-3" /> Edit in Run builder
      </button>
      {load.error && <p role="alert" className="text-rose-400">{(load.error as Error).message}</p>}
      <ConfirmDialog open={!!replacing} title="Replace the Run draft" requireArm={false} confirmLabel="Replace"
        description="The Run builder already has a draft. Loading this run's batch replaces it. Nothing is queued."
        onCancel={() => setReplacing(null)} onConfirm={() => { if (replacing) open(replacing); setReplacing(null); }} />
    </div>
  );
}

/** Batches in the pending queue. One Arm runs every stage in order; a step is never armed alone. */
export function BatchQueue({ rows }: { rows: PendingExperiment[] }) {
  const queryClient = useQueryClient();
  const groups = batchGroups(rows);
  const [selected, setSelected] = useState<Group | null>(null);
  const [removing, setRemoving] = useState<Group | null>(null);
  const [result, setResult] = useState<BatchArmResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const arm = useMutation({
    mutationFn: (group: Group) => {
      setSelected(null); setResult(null); setError(null);
      // Arm answers when the whole batch ends; refresh the queue as soon as the first stage has started
      // and again once status names the active run, so the card says which stage is running
      for (const delay of [1500, 4000])
        window.setTimeout(() => { for (const key of ['pending', 'status']) queryClient.invalidateQueries({ queryKey: [key] }); }, delay);
      return api.armBatch(group.queueId);
    },
    onSuccess: res => {
      if (!res.ran && res.reason) setError(res.reason); else setResult(res);
      for (const key of ['pending', 'status', 'history', 'audit', 'batch-verdict']) queryClient.invalidateQueries({ queryKey: [key] });
    },
    onError: (err: Error) => setError(err.message),
  });
  const remove = useMutation({
    mutationFn: (group: Group) => { setRemoving(null); setError(null); return api.removeBatch(group.queueId); },
    onSuccess: () => { for (const key of ['pending', 'status', 'audit']) queryClient.invalidateQueries({ queryKey: [key] }); },
    onError: (err: Error) => setError(err.message),
  });
  const copies = (name: string) => groups.filter(g => g.name === name).length;
  const status = useQuery({ queryKey: ['status'], queryFn: api.getStatus, refetchInterval: 3000 });
  const running = status.data?.running_batch ?? null;
  const last = useQuery({ queryKey: ['batch-verdict'], retry: false,
    queryFn: async () => (await api.getBatchVerdict().catch(() => null)) ?? null });
  const [cleared, setCleared] = useState<string | null>(clearedVerdict);
  const latest = result?.verdict ?? last.data ?? null;
  const saved = latest && verdictKey(latest) !== cleared ? latest : null;  // a newer batch shows again
  const clear = () => {
    if (!latest) return;
    try { localStorage.setItem(CLEARED_KEY, verdictKey(latest)); } catch { /* still hidden for this visit */ }
    setCleared(verdictKey(latest));
    setResult(null);
  };
  if (groups.length === 0 && !result && !error && !saved) return null;

  return (
    <div className="bg-industrial-900 border border-industrial-800 rounded-lg p-4 space-y-3 text-xs" data-testid="batch-queue">
      <h2 className="flex items-center gap-2 text-sm font-semibold uppercase tracking-wider text-zinc-200">
        <Layers className="w-4 h-4 text-cyan-400" /> Batches
      </h2>
      {arm.isPending && <p role="status">Batch running. HALT stays available above.</p>}
      {error && <p role="alert" className="text-rose-400">{error}</p>}
      {result && !result.verdict && (
        <div role="status" className={result.outcome === 'PASS' ? 'text-emerald-300' : 'text-amber-300'}>
          Batch {result.batch}: {result.outcome}{result.stopped ? ` (${result.stopped})` : ''}
          <ul className="mt-1 text-zinc-400">
            {(result.stages || []).map(s => <li key={`${s.stage}-${s.step}`}>stage {s.stage}: {s.outcome} · {s.name}
              {s.effect ? ` · ${s.effect}` : ''}{s.reason ? ` · ${s.reason}` : ''}{s.cleanup && s.cleanup !== 'pass' ? ` · cleanup ${s.cleanup}` : ''}</li>)}
          </ul>
          {result.not_run && result.not_run.length > 0 && <div className="text-zinc-500">Not run, removed from the queue: {result.not_run.join(', ')}</div>}
        </div>
      )}
      {saved && <div role={result ? 'status' : undefined}><BatchVerdictView verdict={saved} title={result ? 'Batch' : 'Last batch'} onClear={clear} /></div>}
      {groups.map(group => {
        const isRunning = group.queueId === running;
        const reason = isRunning ? null : blocker(group);
        // the stage being run is the one holding the active run's step; the stages after it wait for it to pass
        const activeName = status.data?.active_run?.name;
        const runningStage = group.steps.find(s => s.name === activeName)?.batch!.stage;
        const waiting = [...new Set(group.steps.map(s => s.batch!.stage))].filter(stage => stage !== runningStage);
        const started = group.steps.filter(s => s.batch!.stage !== runningStage).length;
        return (
          <div key={group.queueId} className="rounded border border-industrial-800 p-3" data-testid={`batch-${group.name}`}>
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-semibold text-zinc-100">{group.name}</span>
              <span className="text-zinc-500">{group.total} fault(s) in {group.stages ?? new Set(group.steps.map(s => s.batch!.stage)).size} stage(s) · {group.gap}s gaps · {group.contentId.slice(0, 8)}
                {copies(group.name) > 1 ? ` · copy ${group.queueId.slice(0, 6)}` : ''}</span>
              <button type="button" disabled={isRunning || arm.isPending || remove.isPending} onClick={() => setRemoving(group)}
                title={isRunning ? 'This batch is running. HALT it instead.' : undefined}
                className="ml-auto inline-flex items-center gap-1 px-3 py-1 rounded border border-industrial-700 text-zinc-300 disabled:opacity-60"
                aria-label={`Remove ${group.name} from the queue`}>
                <Trash2 className="w-3.5 h-3.5" /> Remove
              </button>
              <button type="button" disabled={isRunning || !!reason || arm.isPending} onClick={() => setSelected(group)}
                className="inline-flex items-center gap-1 px-3 py-1 rounded bg-rose-700 text-white disabled:opacity-60">
                <Play className="w-3.5 h-3.5" /> Arm batch
              </button>
            </div>
            <ol className="mt-2 space-y-0.5 text-zinc-300">
              {group.steps.map(step => (
                <li key={step.scenario_id}>
                  stage {step.batch!.stage}{step.batch!.mode === 'parallel' ? ` (parallel ${step.batch!.step})` : ''}:{' '}
                  {step.fault_types.join(', ')} on {step.namespace}/{step.target}
                </li>
              ))}
            </ol>
            {isRunning && <p role="status" className="mt-2 text-cyan-300" data-testid="batch-running">
              Running{runningStage ? ` stage ${runningStage}` : ''}. {group.total - started} of {group.total} step(s) started
              {waiting.length ? `; stage ${waiting.join(', ')} waits for the earlier stage to pass` : ''}. HALT stops the whole batch.</p>}
            {reason && <p className="mt-2 text-amber-300">{reason}</p>}
          </div>
        );
      })}
      <ConfirmDialog
        open={!!selected}
        mode="danger"
        title={`Arm batch ${selected?.name ?? ''}`}
        description={selected ? armText(selected) : ''}
        confirmLabel="CONFIRM & INJECT"
        requireArm
        armLabel="I verify every target, the blast radius and that HALT is ready."
        confirmDisabled={arm.isPending}
        onCancel={() => setSelected(null)}
        onConfirm={() => selected && arm.mutate(selected)}
      />
      <ConfirmDialog
        open={!!removing}
        title={`Remove batch ${removing?.name ?? ''}`}
        description={removing ? `Takes this copy's ${removing.steps.length} waiting step(s) out of the queue. Nothing is injected; send it again from Run to queue it again.` : ''}
        confirmLabel="Remove from queue"
        requireArm={false}
        confirmDisabled={remove.isPending}
        onCancel={() => setRemoving(null)}
        onConfirm={() => removing && remove.mutate(removing)}
      />
    </div>
  );
}
