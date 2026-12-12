import { useEffect, useRef, useState } from 'react';
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ShieldAlert, Trash2, Play, RotateCcw, CheckCircle2, Cpu, Sparkles, Layers, BookmarkPlus, Pencil } from 'lucide-react';
import { api } from '../lib/api';
import { PendingExperiment, QueueStage } from '../types';
import { inStage, stageOf } from '../lib/queueStage';
import { ConfirmDialog } from './ConfirmDialog';
import { BatchQueue } from './BatchQueue';
import { QueryFeedback } from './QueryFeedback';
import { useInfraContext } from '../context/InfraContext';
import { labelForInfraId } from '../lib/connectedEnvironments';
import { CatalogMatch } from './CatalogMatch';
import { resolvePrimaryInfraId } from '../lib/primaryConnect';
import { hostInfraId, useQueueState } from '../lib/queue';
import { ENVIRONMENTS, envOfInfraId, type EnvKind } from '../lib/environments';
import type { HostFaultRow } from '../lib/hostFaults';
import { loadGenerated } from './HostScenarioBuilder';
import { anomalyLabel, proposalInfraId, type HostProposal } from '../lib/hostFaults';

const clock = (epoch?: number) => (epoch ? new Date(epoch * 1000).toISOString().slice(11, 16) + ' UTC' : '');
const hostDose = (p: { dose: number; dose_unit: string | null }) => (p.dose_unit ? ` ${p.dose} ${p.dose_unit}` : '');
const hostTitle = (row: HostFaultRow) => row.kind === 'scenario' ? `Scenario ${row.plan.name}` : `${row.plan.fault}${hostDose(row.plan)} on ${row.plan.unit}`;
const hostSteps = (row: HostFaultRow) => (row.plan.stages ?? [{ steps: [row.plan] }]).flatMap((stage, s) =>
  stage.steps.map((p, i) => ({ p, label: `${s + 1}${stage.steps.length > 1 ? String.fromCharCode(97 + i) : ''}` })));

function EnvBadge({ infraId }: { infraId?: string | null }) {
  return <span className="ml-1 rounded border border-industrial-700 px-1 text-[9px] uppercase tracking-wider text-zinc-400"
    data-testid="queue-env-badge">{envOfInfraId(infraId).name}</span>;
}

/** One line per step: "1a latency 200 ms on frontend-host (10.50.1.230), 60s", with its outcome once it ran. */
function HostSteps({ row }: { row: HostFaultRow }) {
  return <ol className="mt-1 space-y-0.5 text-[11px] text-zinc-400">
    {hostSteps(row).map(({ p, label }) => {
      const done = row.steps?.find(s => s.run_id === p.run_id);
      return <li key={p.run_id}><span className="text-zinc-500">{label}</span>{' '}
        {p.fault}{hostDose(p)} on {p.unit} ({p.ssh.host}), {p.seconds}s
        {done && <span className={done.outcome === 'success' ? 'text-survived' : 'text-recovered'}> · {done.outcome}
          {done.abort_reason ? `: ${done.abort_reason}` : ''}</span>}
      </li>;
    })}
  </ol>;
}

const DRAFT = 'Frozen Review draft; target and readiness require separate verification.';
const PLANNED: Array<[string, string]> = [
  ['Several faults on one service', 'Refused by the server, because the cause of an effect could not be told apart.'],
  ['Disk I/O fault', 'No disk actuator exists.'],
  ['Memory percent dose', 'Refused by the server, because percent means percent of all available memory.'],
  ['Scheduled batch', 'Not built yet. Every run is armed by a person watching it.'],
];

const when = (epoch: number) => new Date(epoch * 1000).toISOString().slice(0, 16).replace('T', ' ') + ' UTC';

/** A generated scenario in Pending approvals: Approve checks it again and queues it (never runs it), Reject drops it,
 *  Add to Catalog saves it as a multi-stage template, Edit opens it in the Run builder. */
function ProposalRow({ proposal, profileLabel, onEdit, onDone, onError }: {
  proposal: HostProposal; profileLabel: string; onEdit: () => void; onDone: (message: string) => void;
  onError: (message: string | null) => void;
}) {
  const s = proposal.scenario;
  const infraId = proposalInfraId(proposal);
  const kube = proposal.kind === 'kubernetes';
  const steps = s.request.stages.flatMap((stage, i) => stage.steps.map((st, j) =>
    ({ key: `${i}-${j}`, label: `${i + 1}${stage.steps.length > 1 ? String.fromCharCode(97 + j) : ''}`, st })));
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState('');
  const act = useMutation({
    mutationFn: async (action: 'approve' | 'reject' | 'batch' | 'template') => {
      onError(null);
      if (action === 'approve') { await api.approveHostProposal(proposal.id); return `${s.name} moved to the pending queue after a fresh Check. Nothing was injected.`; }
      if (action === 'reject') { await api.rejectHostProposal(proposal.id, reason.trim() || undefined); return `${s.name} was rejected.`; }
      if (action === 'template') {
        const saved = await api.templateFromProposal(proposal.id);
        return `${saved.name} was saved to the Catalog as a template, without its units.`;
      }
      const saved = await api.batchFromProposal(proposal.id);
      return `${saved.name} was saved to the Catalog as a batch.`;
    },
    onSuccess: onDone,
    onError: (err: Error) => onError(err.message || 'The proposal could not be updated'),
  });
  const button = 'px-3 py-1.5 rounded text-xs transition inline-flex items-center justify-center gap-1 disabled:opacity-60';
  return <tr data-testid={`proposal-row-${proposal.id}`} className="hover:bg-industrial-850/50 transition-colors">
    <td className="py-3.5 px-4 align-top min-w-[16rem] max-w-sm">
      <div className="font-semibold text-zinc-100">{s.name}</div>
      {s.why && <div className="text-[11px] text-zinc-400 mt-1 line-clamp-2">{s.why}</div>}
      <div className="text-[10px] text-zinc-500 mt-1">Explains: {s.explains.map((id, i) =>
        <span key={id} title={id}>{i ? '; ' : ''}{anomalyLabel(id, proposal.anomalies)}</span>)}</div>
      {proposal.catalog && <div className="mt-1.5"><CatalogMatch lookup={proposal.catalog} compact /></div>}
    </td>
    <td className="py-3.5 px-4 align-top max-w-[12rem]">
      <div className="text-[11px] text-cyan-300">{profileLabel}</div><EnvBadge infraId={infraId} />
      <div className="text-[10px] text-zinc-500 mt-0.5 font-mono">{infraId}</div>
    </td>
    <td className="py-3.5 px-4 align-top whitespace-nowrap">
      <div className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-industrial-950 border border-industrial-800 text-cyan-300">
        <Cpu className="w-3 h-3 text-cyan-400" /><span>{[...new Set(steps.map(({ st }) => st.unit))].join(', ')}</span></div>
    </td>
    <td className="py-3.5 px-4 align-top">
      <div className="flex flex-wrap gap-1">{steps.map(({ key, label, st }) => <span key={key}
        className="whitespace-nowrap px-2 py-0.5 rounded bg-industrial-850 text-zinc-300 border border-industrial-700 text-[10px]">{label} {st.fault}{st.dose ? ` ${st.dose}` : ''} {st.seconds}s</span>)}</div>
      {!!s.adjustments?.length && <div className="text-[10px] text-recovered mt-1">{s.adjustments.join('; ')}</div>}
    </td>
    <td className="py-3.5 px-4 align-top max-w-[11rem]">
      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-cyan-950/70 border border-cyan-800 text-cyan-300 text-[10px]">
        <Sparkles className="w-3 h-3 shrink-0" />{proposal.trigger === 'auto' ? 'Auto' : 'Generate'} · {proposal.source === 'model' ? proposal.model ?? 'model' : 'rules'}</span>
      <div className="text-[10px] text-zinc-500 mt-1">{when(proposal.created_at)}</div>
      {proposal.hints && <div className="text-[10px] text-zinc-400 mt-1" data-testid={`proposal-hints-${proposal.id}`}
        title={proposal.hints.entries.length ? `Catalog entries given: ${proposal.hints.entries.join(', ')}` : undefined}>
        Model given {proposal.hints.entries.length} Catalog entr{proposal.hints.entries.length === 1 ? 'y' : 'ies'} and{' '}
        {proposal.hints.rejections} rejection{proposal.hints.rejections === 1 ? '' : 's'} as hints</div>}
    </td>
    <td className="py-3.5 px-4 align-top">
      {/* stacked, so four actions never squeeze the scenario column */}
      <div className="flex flex-col items-stretch gap-1 w-36">
      <button type="button" data-testid={`approve-proposal-${proposal.id}`} disabled={act.isPending} onClick={() => act.mutate('approve')}
        title="Check it again on the saved profile and send it to the pending queue. It never injects."
        className={`${button} bg-cyan-700 hover:bg-cyan-600 text-white font-medium shadow-sm`}><CheckCircle2 className="w-3 h-3" /><span>Approve</span></button>
      {!kube && <><button type="button" disabled={act.isPending} onClick={() => act.mutate('batch')} title="Save to the Catalog with its units, for this profile"
        className={`${button} border border-industrial-700 text-zinc-300`}><BookmarkPlus className="w-3 h-3" /><span>Save as batch</span></button>
      <button type="button" disabled={act.isPending} onClick={() => act.mutate('template')}
        title="Save the same faults, doses and stages to the Catalog without units; they are chosen when it is loaded"
        className={`${button} border border-industrial-700 text-zinc-300`}><BookmarkPlus className="w-3 h-3" /><span>Save as template</span></button></>}
      <button type="button" disabled={act.isPending} onClick={onEdit} title={kube ? 'Open it in the Run builder to change it; Check, Send to queue and Save to Catalog there' : 'Open it in the Run builder to change it; Check and Send to queue there'}
        className={`${button} border border-industrial-700 text-zinc-300`}><Pencil className="w-3 h-3" /><span>Edit</span></button>
      {!rejecting && <button type="button" disabled={act.isPending} onClick={() => setRejecting(true)} title="Reject this proposal"
        className={`${button} border border-industrial-700 text-zinc-400 hover:text-collapsed hover:border-collapsed-border`}>
        <Trash2 className="w-3 h-3" /><span>Reject</span></button>}
      {rejecting && <div className="flex flex-col gap-1" data-testid={`reject-form-${proposal.id}`}>
        <label className="text-[10px] text-zinc-500">Why (optional): the generator is told next time
          <textarea aria-label="Reject reason" value={reason} maxLength={300} rows={4} onChange={e => setReason(e.target.value)}
            className="mt-0.5 w-full rounded border border-industrial-800 bg-industrial-950 px-1.5 py-1 text-[11px] text-zinc-200 focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-500" /></label>
        <button type="button" disabled={act.isPending} onClick={() => act.mutate('reject')}
          className={`${button} border border-collapsed-border text-collapsed focus-visible:ring-2 focus-visible:ring-cyan-500`}><Trash2 className="w-3 h-3" /><span>Reject</span></button>
        <button type="button" onClick={() => { setRejecting(false); setReason(''); }}
          className={`${button} border border-industrial-700 text-zinc-400 focus-visible:ring-2 focus-visible:ring-cyan-500`}>Cancel</button>
      </div>}
      </div>
    </td>
  </tr>;
}

/** One table for both gates: Approve in Analyze never injects, Arm in Experiments does. */
export function PendingApprovals({ stage }: { stage: QueueStage }) {
  const approval = stage === 'approval';
  const { hash } = useLocation();
  const queryClient = useQueryClient();
  const { connectedTargets } = useInfraContext();
  const [params] = useSearchParams();
  const requested = params.get('scenario');
  const handled = useRef<string | null>(null);
  const panel = useRef<HTMLDivElement>(null);
  // one finished-action sentence: an approval, a rejection or a Catalog save
  const [notice, setNotice] = useState<string | null>(null);
  const { data: settingsData } = useQuery({ queryKey: ['settings'], queryFn: api.getSettings });
  const primaryInfraId = resolvePrimaryInfraId(settingsData?.settings || {});
  const pendingQuery = useQuery({ queryKey: ['pending'], queryFn: api.getPending, refetchInterval: 3000 });
  const { data: pendingData } = pendingQuery;
  const queue = useQueueState();
  const navigate = useNavigate();
  const [envFilter, setEnvFilter] = useState<'all' | EnvKind>('all');
  const shown = (infraId?: string | null) => envFilter === 'all' || envOfInfraId(infraId).kind === envFilter;
  const staged = inStage(pendingData?.pending || [], stage).filter(exp => shown(exp.infra_id));
  const experiments = staged.filter(exp => !exp.batch); // batch steps are armed as a batch, below
  // Host rows join the same table: queued and running runs here, generated proposals in the approvals list.
  const hostRows = approval ? [] : queue.host.filter(row => row.state !== 'done' && shown(hostInfraId(row.profile_id)));
  const hostQueued = hostRows.filter(row => row.state === 'queued');
  const proposals = approval ? queue.proposals.filter(row => shown(proposalInfraId(row))) : [];
  const itemCount = staged.length + hostQueued.length + proposals.length;
  const activeInfraId = pendingData?.active_infra_id ?? primaryInfraId;
  const mismatched = experiments.filter(e => e.infra_id && activeInfraId && e.infra_id !== activeInfraId);
  // HITL Queue State
  const [selectedExperiment, setSelectedExperiment] = useState<{
    index: number;
    exp: PendingExperiment;
  } | null>(null);
  const [selectedHost, setSelectedHost] = useState<HostFaultRow | null>(null);
  const [armConfirmed, setArmConfirmed] = useState(false);
  const [armError, setArmError] = useState<string | null>(null);
  const [armChecking, setArmChecking] = useState(false);
  const armDialog = useRef<HTMLDivElement>(null);
  const dialogOpen = !!selectedExperiment || !!selectedHost;
  useEffect(() => {
    if (!dialogOpen || !armDialog.current) return;
    const previous = document.activeElement as HTMLElement | null;
    const dialog = armDialog.current;
    dialog.querySelector<HTMLButtonElement>('button')?.focus();
    const trap = (event: KeyboardEvent) => {
      if (event.key !== 'Tab') return;
      const elements = [...dialog.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), a[href]')];
      const first = elements[0], last = elements[elements.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
    };
    dialog.addEventListener('keydown', trap);
    return () => { dialog.removeEventListener('keydown', trap); if (previous?.isConnected) previous.focus(); };
  }, [dialogOpen]);

  // Host gate 2: the same dialog; the check is the host queue's own (still queued, same approval, signature verifies).
  const refreshHost = () => queryClient.invalidateQueries({ queryKey: ['host-faults'] });
  function openHostArm(row: HostFaultRow) {
    setArmConfirmed(false);
    setArmError(null);
    setSelectedHost(row);
  }
  const hostArm = useMutation({
    mutationFn: async (row: HostFaultRow) => {
      const fresh = await api.listHostFaults();
      queryClient.setQueryData(['host-faults'], fresh);
      const now = fresh.items.find(item => item.plan.run_id === row.plan.run_id);
      if (!now || now.state !== 'queued' || now.approved_hash !== row.approved_hash)
        throw new Error('The pending queue changed. Cancel and review the current scenario before confirming.');
      if (!now.trusted) throw new Error('This approval does not verify. Queue it again from the Run builder.');
      setArmError(null);
      setSelectedHost(null);
      return api.armHostFault(row.plan.run_id);
    },
    onSuccess: () => { setArmConfirmed(false); queryClient.invalidateQueries({ queryKey: ['history'] }); },
    onError: (err: Error) => setArmError(err.message || 'Arm failed'),
    onSettled: refreshHost,
  });
  const hostHalt = useMutation({ mutationFn: (id: string) => api.haltHostFault(id), onSettled: refreshHost,
    onError: (err: Error) => setArmError(err.message || 'Halt failed') });
  const hostRemove = useMutation({ mutationFn: (id: string) => api.deleteHostFault(id), onSettled: refreshHost,
    onError: (err: Error) => setArmError(err.message || 'Remove failed') });
  const [rejectAllOpen, setRejectAllOpen] = useState(false);

  // Gate 2: arm
  async function openArm(scenario: { scenario_id?: string }) {
    setArmConfirmed(false);
    setArmError(null);
    setArmChecking(true);
    try {
      const fresh = await api.getPending();
      queryClient.setQueryData(['pending'], fresh);
      const matches = inStage(fresh.pending, 'queued').filter(exp => scenario.scenario_id && exp.scenario_id === scenario.scenario_id);
      if (matches.length !== 1) throw new Error('The pending queue changed. Review the current scenario before confirming.');
      const exp = matches[0];
      if (exp.consumed || exp.arm_allowed === false || (exp.readiness_state && exp.readiness_state !== 'ready'))
        throw new Error('This scenario is not ready to run. Review its readiness in the pending queue.');
      setSelectedExperiment({ index: exp.index ?? fresh.pending.indexOf(exp), exp });
    } catch (err) { setArmError((err as Error).message); }
    finally { setArmChecking(false); }
  }
  const armMutation = useMutation({
    mutationFn: async (selected: { index: number; exp: PendingExperiment }) => {
      const fresh = await api.getPending();
      queryClient.setQueryData(['pending'], fresh);
      const matches = inStage(fresh.pending, 'queued').filter(exp => selected.exp.scenario_id && exp.scenario_id === selected.exp.scenario_id);
      if (matches.length !== 1 || matches[0].infra_id !== selected.exp.infra_id)
        throw new Error('The pending queue changed. Cancel and review the current scenario before confirming.');
      const exp = matches[0];
      if (exp.consumed || exp.arm_allowed === false || (exp.readiness_state && exp.readiness_state !== 'ready'))
        throw new Error('This scenario is no longer ready. Cancel and review its readiness.');
      setArmError(null);
      setSelectedExperiment(null); // the request lasts the whole run, and an overlay would cover HALT
      return api.armPending(exp.index ?? fresh.pending.indexOf(exp), exp.scenario_id!);
    },
    onSuccess: (res, selected) => {
      // Always refresh readiness from backend after an arm attempt.
      queryClient.invalidateQueries({ queryKey: ['pending'] });
      queryClient.invalidateQueries({ queryKey: ['status'] });
      queryClient.invalidateQueries({ queryKey: ['history'] });
      queryClient.invalidateQueries({ queryKey: ['lab-mesh'] });
      // --- START MODIFICATION ---
      // Capability drift / Arm blocked: keep dialog, surface reason, never fake success.
      if (!res.ran) {
        setSelectedExperiment(selected);
        setArmConfirmed(false);
        setArmError(res.reason || 'Arm failed: could not execute');
        return;
      }
      setSelectedExperiment(null);
      setArmConfirmed(false);
      setArmError(null);
      // --- END MODIFICATION ---
    },
    onError: (err: any) => {
      // MODIFIED: MS-Q1 — surface 409 pin mismatch in the arm dialog
      setArmError(err.message || 'Arm failed');
    },
  });

  // Gate 1, and "Recheck" on a blocked queue row. The server never injects on this route.
  const approveMutation = useMutation({
    mutationFn: async (selected: PendingExperiment) => {
      setArmError(null);
      setNotice(null);
      const fresh = await api.getPending();
      queryClient.setQueryData(['pending'], fresh);
      const matches = fresh.pending.filter(exp => selected.scenario_id && exp.scenario_id === selected.scenario_id && stageOf(exp) === stage);
      if (matches.length !== 1) throw new Error('The queue changed. Review the current scenario and try again.');
      const exp = matches[0];
      return api.approveScript(exp.index ?? fresh.pending.indexOf(exp), exp.scenario_id!);
    },
    onSuccess: (res, selected) => {
      if (!res.approved) setArmError(res.reason || 'The script was not approved.');
      else if (approval) setNotice(`${selected.name} moved to the pending queue. Nothing was injected.`);
      queryClient.invalidateQueries({ queryKey: ['pending'] });
      queryClient.invalidateQueries({ queryKey: ['status'] });
    },
    onError: (err: Error) => setArmError(err.message === 'Not Found'
      ? 'This backend does not have the approval gate. Restart the backend.'
      : err.message || 'Approval failed'),
  });

  // Reject single mutation
  const rejectMutation = useMutation({
    mutationFn: ({ index, id }: { index: number; id?: string }) => api.rejectPending(index, id),
    onError: (error: Error) => setArmError(error.message || 'Reject failed'),
    onSuccess: () => {
      setArmError(null);
      queryClient.invalidateQueries({ queryKey: ['pending'] });
      queryClient.invalidateQueries({ queryKey: ['status'] });
    },
  });

  // Reject all mutation
  // Clears what this list shows, whatever the environment: Kubernetes scripts, queued host runs, proposals.
  const rejectAllMutation = useMutation({
    mutationFn: async () => {
      if (staged.length) await api.rejectAllPending(stage);
      for (const row of hostQueued) await api.deleteHostFault(row.plan.run_id);
      for (const p of proposals) await api.rejectHostProposal(p.id);
      if (hostQueued.length) refreshHost();
      if (proposals.length) queryClient.invalidateQueries({ queryKey: ['host-proposals'] });
    },
    onError: (error: Error) => setArmError(error.message || 'Reject all failed'),
    onSuccess: () => {
      setArmError(null);
      setRejectAllOpen(false);
      queryClient.invalidateQueries({ queryKey: ['pending'] });
      queryClient.invalidateQueries({ queryKey: ['status'] });
    },
  });

  // A link can point at a script. It never approves or arms it.
  useEffect(() => {
    const key = approval ? requested ?? (hash === '#approvals' ? hash : null) : null;
    if (!key || !pendingData || handled.current === key) return;
    handled.current = key;
    panel.current?.scrollIntoView?.({ block: 'start' });
  }, [approval, requested, hash, pendingData]);
  const title = approval ? 'Pending approvals' : 'Pending queue';
  const armView = selectedExperiment ? {
    name: selectedExperiment.exp.name, target: selectedExperiment.exp.target, scope: selectedExperiment.exp.namespace || 'default',
    faults: selectedExperiment.exp.fault_types, details: selectedExperiment.exp.fault_details ?? [],
    infraId: selectedExperiment.exp.infra_id, hypothesis: selectedExperiment.exp.hypothesis,
    pinWarning: !!selectedExperiment.exp.infra_id && !!activeInfraId && selectedExperiment.exp.infra_id !== activeInfraId,
    abort: selectedExperiment.exp.automatic_abort
      ? 'An automatic abort condition is set, and I will still watch the run.'
      : 'There is NO automatic abort: I will watch the run and press HALT myself.',
  } : selectedHost ? {
    name: hostTitle(selectedHost), target: [...new Set(hostSteps(selectedHost).map(({ p }) => p.unit))].join(', '),
    scope: [...new Set(hostSteps(selectedHost).map(({ p }) => p.ssh.host))].join(', '),
    faults: hostSteps(selectedHost).map(({ p, label }) => `${label} ${p.fault}${hostDose(p)} ${p.seconds}s`), details: [],
    infraId: hostInfraId(selectedHost.profile_id), hypothesis: undefined, pinWarning: false,
    abort: "Every step ends on its host's own timer even if this app goes away. It aborts on its own when the entry-point error share stays over the limit, the target host is unreachable, or a protected unit goes down or restarts; EMERGENCY HALT stops it too.",
  } : null;
  return <div className="approval-workspace">
    {armChecking && <p role="status">Checking the current pending queue…</p>}
    {notice && <p role="status">{notice}{notice.includes('pending queue') && <> <Link className="underline" to="/experiments?tab=queue">Open pending queue</Link></>}</p>}
      {/* HITL Table Section */}
      <div id={approval ? 'approvals' : 'pending-queue'} ref={panel} className="bg-industrial-900 border border-industrial-800 rounded-lg overflow-hidden">
        {/* Table Header Controls */}
        <div className="p-4 border-b border-industrial-800 flex justify-between items-center bg-industrial-950">
          <div className="flex items-center gap-2">
            <ShieldAlert aria-hidden="true" className="w-4 h-4 text-zinc-500" />
            <h2 className="text-sm font-semibold text-zinc-200 uppercase tracking-wider">
              {title}
            </h2>
            <span className="text-[11px] text-zinc-500">
              {approval ? 'Approve moves a script to the pending queue. It never injects.' : 'Arm & run injects the fault.'}
            </span>
          </div>

          <span className="flex items-center gap-2">
          <label className="text-[11px] text-zinc-500">Environment
            <select aria-label="Environment filter" value={envFilter} onChange={e => setEnvFilter(e.target.value as 'all' | EnvKind)}
              className="ml-2 rounded border border-industrial-700 bg-industrial-950 px-1.5 py-0.5 text-zinc-200">
              <option value="all">All</option>
              {Object.values(ENVIRONMENTS).map(env => <option key={env.kind} value={env.kind}>{env.name}</option>)}
            </select></label>
          {itemCount > 0 && (
            <button
              onClick={() => setRejectAllOpen(true)}
              disabled={rejectAllMutation.isPending}
              className="flex items-center gap-1.5 px-3 py-1 bg-industrial-800 hover:bg-collapsed-muted text-zinc-400 hover:text-collapsed border border-industrial-700 hover:border-collapsed-border rounded text-xs transition"
            >
              <Trash2 className="w-3.5 h-3.5" />
              <span>Reject All</span>
            </button>
          )}
          </span>
        </div>

        {/* MODIFIED: MS-Q1 — pin≠Active inject banner (Settings Active, not Dashboard filter) */}
        {mismatched.length > 0 && (
          <div
            className="px-4 py-3 border-b border-industrial-800 text-xs text-zinc-300"
            data-testid="queue-pin-mismatch-banner"
          >
            <span className="font-semibold text-zinc-200">{mismatched.length}</span> queued
            item(s) are pinned to another profile than the active one (
            <span className="text-zinc-200">
              {labelForInfraId(connectedTargets, activeInfraId)}
            </span>
            ). Arm runs each item on the profile it is pinned to, never on the active one.
          </div>
        )}

        <ConfirmDialog
          open={rejectAllOpen}
          mode="danger"
          title={approval ? 'Reject All Pending Approvals' : 'Clear Pending Queue'}
          description={`Remove ${itemCount} item(s) from ${title}, batch steps and every environment included. Running runs and the other list are not changed.`}
          confirmLabel="REJECT ALL"
          requireArm
          armLabel={`I confirm clearing ${title}.`}
          confirmDisabled={rejectAllMutation.isPending}
          onCancel={() => setRejectAllOpen(false)}
          onConfirm={() => rejectAllMutation.mutate()}
        />

        <QueryFeedback label={approval ? 'Approval queue' : 'Pending queue'} query={pendingQuery} />
        {!approval && <div className="p-4"><BatchQueue rows={staged} /></div>}
        {armError && !dialogOpen && <p role="alert" className="p-4 text-collapsed">{armError}</p>}
        {/* Table Content */}
        {!pendingData || (experiments.length === 0 && hostRows.length === 0 && proposals.length === 0 && staged.length > 0) ? null
          : experiments.length === 0 && hostRows.length === 0 && proposals.length === 0 ? (
          <div className="p-12 text-center space-y-2">
            <CheckCircle2 className="w-8 h-8 text-zinc-600 mx-auto" />
            <div className="text-xs text-zinc-400">{approval ? 'Approval queue' : 'Pending queue'} is empty. Orchestrator status: {pendingData?.state ?? 'unknown'}.</div>
            <div className="text-[11px] text-zinc-600">
              {approval ? 'Generated scripts and scenarios appear here: after an Analyze that finds a real anomaly, or from Generate.'
                : 'Approve a script in Analyze, add one from the Catalog, or send a batch or scenario from Run.'}
            </div>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs border-collapse">
              <thead>
                <tr className="border-b border-industrial-800 bg-industrial-950/60 text-zinc-400 text-[11px] uppercase tracking-wider">
                  <th className="py-3 px-4 font-medium">Scenario / Hypothesis</th>
                  <th className="py-3 px-4 font-medium">Pinned profile</th>
                  <th className="py-3 px-4 font-medium">Target</th>
                  <th className="py-3 px-4 font-medium">Faults</th>
                  <th className="py-3 px-4 font-medium">Origin & Assessment</th>
                  <th className="py-3 px-4 font-medium text-right">Action Gate</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-industrial-800">
                {experiments.map((exp, idx) => (
                  <tr
                    key={exp.scenario_id ?? idx}
                    aria-current={requested && exp.scenario_id === requested ? 'true' : undefined}
                    className={`hover:bg-industrial-850/50 transition-colors${requested && exp.scenario_id === requested ? ' bg-cyan-950/40' : ''}`}
                  >
                    {/* Column 1: Name & Hypothesis */}
                    <td className="py-3.5 px-4 align-top max-w-sm">
                      <div className="font-semibold text-zinc-100 flex items-center gap-1.5">
                        <span>{exp.name}</span>
                        {exp.consumed && (
                          <span className="text-[10px] px-1.5 py-0.2 rounded bg-zinc-800 text-zinc-400 border border-zinc-700">
                            consumed
                          </span>
                        )}
                      </div>
                      {exp.hypothesis && (
                        <div className="text-[11px] text-zinc-400 mt-1 line-clamp-2">
                          {exp.hypothesis}
                        </div>
                      )}
                    </td>

                    {/* MODIFIED: MS-Q1 — pinned infra_id / profile */}
                    <td className="py-3.5 px-4 align-top whitespace-nowrap">
                      <div
                        className="text-[11px] text-zinc-300"
                        data-testid={`queue-pin-${idx}`}
                      >
                        {labelForInfraId(connectedTargets, exp.infra_id)}<EnvBadge infraId={exp.infra_id} />
                      </div>
                      <div className="text-[10px] text-zinc-500 mt-0.5 font-mono">
                        {exp.infra_id || '—'}
                      </div>
                    </td>

                    {/* Column 2: Target & Namespace */}
                    <td className="py-3.5 px-4 align-top whitespace-nowrap">
                      <div className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-industrial-950 border border-industrial-800 text-cyan-300">
                        <Cpu className="w-3 h-3 text-cyan-400" />
                        <span>{exp.target}</span>
                      </div>
                      {exp.namespace && (
                        <div className="text-[10px] text-zinc-500 mt-0.5">
                          ns: <span className="text-zinc-400">{exp.namespace}</span>
                        </div>
                      )}
                    </td>

                    {/* Column 3: Fault Types */}
                    <td className="py-3.5 px-4 align-top">
                      <div className="flex flex-wrap gap-1">
                        {exp.fault_types.map((f, fIdx) => (
                          <span
                            key={fIdx}
                            className="px-2 py-0.5 rounded bg-industrial-850 text-zinc-300 border border-industrial-700 text-[10px]"
                          >
                            {f}
                          </span>
                        ))}
                      </div>
                      {approval && exp.fault_details?.map((detail, i) => (
                        <div key={i} className="text-[10px] text-zinc-400 mt-1 break-words">{detail}</div>
                      ))}
                    </td>

                    {/* Column 4: Origin & Assessment */}
                    <td className="py-3.5 px-4 align-top whitespace-nowrap">
                      <div className="flex items-center gap-2">
                        {exp.origin === 'ai_advisor' ? (
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-cyan-950/70 border border-cyan-800 text-cyan-300 text-[10px]">
                            <Sparkles className="w-3 h-3" />
                            AI Advisor
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded border border-industrial-700 text-zinc-400 text-[10px]">
                            <Layers className="w-3 h-3" />
                            Catalog
                          </span>
                        )}

                        {exp.readiness_reasons?.includes(DRAFT) ? (
                          <span className="text-[11px] text-zinc-400">unvalidated draft</span>
                        ) : exp.confidence !== null && exp.confidence !== undefined && (
                          <span className="text-[11px] font-semibold text-zinc-200">
                            {Math.round(exp.confidence * 100)}%
                          </span>
                        )}
                      </div>

                      {exp.sci_score !== null && exp.sci_score !== undefined && (
                        <div className="text-[10px] text-zinc-500 mt-1">
                          SCI: <span className="text-zinc-300">{exp.sci_score.toFixed(2)}</span>
                        </div>
                      )}
                    </td>

                    {/* Column 5: Action Gate */}
                    <td className="py-3.5 px-4 align-top text-right whitespace-nowrap space-x-2">
                      {exp.readiness_state && exp.readiness_state !== 'ready' ? (
                        <div className="text-[10px] text-recovered mb-1 max-w-[14rem] text-right ml-auto whitespace-normal break-words">
                          <span className="block font-semibold">{exp.readiness_state}</span>
                          {exp.readiness_reasons?.map((reason, i) => <span className="block" key={i}>{reason}</span>)}
                        </div>
                      ) : null}
                      {approval ? (
                        <button
                          data-testid={`approve-script-${idx}`}
                          onClick={() => approveMutation.mutate(exp)}
                          disabled={approveMutation.isPending || exp.readiness_reasons?.includes(DRAFT)}
                          className="px-3 py-1.5 bg-cyan-700 hover:bg-cyan-600 disabled:opacity-60 disabled:cursor-not-allowed text-white font-medium rounded text-xs transition inline-flex items-center gap-1 shadow-sm"
                        >
                          <CheckCircle2 className="w-3 h-3" />
                          <span>Approve</span>
                        </button>
                      ) : (
                        <>
                          {exp.readiness_state != null && exp.readiness_state !== 'ready' && (
                            <button
                              onClick={() => approveMutation.mutate(exp)}
                              disabled={approveMutation.isPending}
                              title="Check readiness again. Nothing is injected."
                              className="px-3 py-1.5 bg-industrial-800 hover:bg-industrial-700 disabled:opacity-60 text-zinc-200 rounded text-xs transition inline-flex items-center gap-1"
                            >
                              <RotateCcw className="w-3 h-3" />
                              <span>Recheck</span>
                            </button>
                          )}
                          <button
                            data-testid={`arm-run-${idx}`}
                            onClick={() => {
                              void openArm(exp);
                            }}
                            disabled={
                              armChecking || armMutation.isPending ||
                              exp.arm_allowed === false ||
                              (exp.readiness_state != null && exp.readiness_state !== 'ready')
                            }
                            className="px-3 py-1.5 bg-cyan-600 hover:brightness-95 disabled:opacity-60 disabled:cursor-not-allowed text-accent-on font-medium rounded text-xs transition inline-flex items-center gap-1 shadow-sm"
                          >
                            <Play className="w-3 h-3 fill-current" />
                            <span>Arm & run</span>
                          </button>
                        </>
                      )}

                      <button
                        onClick={() => rejectMutation.mutate({ index: exp.index ?? pendingData.pending.indexOf(exp), id: exp.scenario_id })}
                        disabled={rejectMutation.isPending}
                        title="Remove single scenario from queue"
                        className="p-1.5 text-zinc-400 hover:text-collapsed hover:bg-industrial-950 rounded border border-transparent hover:border-industrial-700 transition inline-flex items-center"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </td>
                  </tr>
                ))}
                {hostRows.map(row => {
                  const id = row.plan.run_id;
                  const infraId = hostInfraId(row.profile_id);
                  const units = [...new Set(hostSteps(row).map(({ p }) => p.unit))];
                  return <tr key={id} data-testid={`host-queue-row-${id}`} className="hover:bg-industrial-850/50 transition-colors">
                    <td className="py-3.5 px-4 align-top max-w-sm">
                      <div className="font-semibold text-zinc-100">{hostTitle(row)}</div>
                      <HostSteps row={row} />
                    </td>
                    <td className="py-3.5 px-4 align-top whitespace-nowrap">
                      <div className="text-[11px] text-cyan-300">{labelForInfraId(connectedTargets, infraId)}<EnvBadge infraId={infraId} /></div>
                      <div className="text-[10px] text-zinc-500 mt-0.5 font-mono">{infraId}</div>
                    </td>
                    <td className="py-3.5 px-4 align-top whitespace-nowrap">
                      <div className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-industrial-950 border border-industrial-800 text-cyan-300">
                        <Cpu className="w-3 h-3 text-cyan-400" /><span>{units.join(', ')}</span>
                      </div>
                    </td>
                    <td className="py-3.5 px-4 align-top">
                      <div className="flex flex-wrap gap-1">{hostSteps(row).map(({ p, label }) => <span key={p.run_id}
                        className="px-2 py-0.5 rounded bg-industrial-850 text-zinc-300 border border-industrial-700 text-[10px]">{label} {p.fault}{hostDose(p)}</span>)}</div>
                    </td>
                    <td className="py-3.5 px-4 align-top whitespace-nowrap">
                      {row.origin?.kind === 'proposal'
                        ? <span data-testid="host-queue-origin" title={`Approved from proposal ${row.origin.proposal_id}`}
                            className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-cyan-950/70 border border-cyan-800 text-cyan-300 text-[10px]">
                            <Sparkles className="w-3 h-3 shrink-0" />{row.origin.trigger === 'auto' ? 'Auto' : 'Generate'} · {row.origin.source === 'model' ? row.origin.model ?? 'model' : 'rules'}</span>
                        : <span data-testid="host-queue-origin" className="inline-flex items-center gap-1 px-2 py-0.5 rounded border border-industrial-700 text-zinc-400 text-[10px]">
                            <Layers className="w-3 h-3" />Run builder</span>}
                      <div className="text-[10px] text-zinc-500 mt-1">queued by {row.queued_by} {clock(row.queued_at)}</div>
                    </td>
                    <td className="py-3.5 px-4 align-top text-right whitespace-nowrap space-x-2">
                      {row.state === 'queued' && !row.trusted && <div className="text-[10px] text-recovered mb-1 max-w-[14rem] text-right ml-auto whitespace-normal">
                        <span className="block font-semibold">not ready</span>The approval does not verify; queue it again.</div>}
                      {row.state === 'running' ? <>
                        <span className="text-[11px] text-running">running</span>
                        <button type="button" onClick={() => hostHalt.mutate(id)} disabled={hostHalt.isPending}
                          className="px-3 py-1.5 bg-collapsed-solid hover:brightness-95 border border-collapsed-border text-collapsed-on rounded text-xs">Halt</button>
                      </> : <>
                        <button type="button" data-testid={`arm-run-host-${id}`} onClick={() => openHostArm(row)}
                          disabled={!row.trusted || hostArm.isPending}
                          className="px-3 py-1.5 bg-cyan-600 hover:brightness-95 disabled:opacity-60 disabled:cursor-not-allowed text-accent-on font-medium rounded text-xs transition inline-flex items-center gap-1 shadow-sm">
                          <Play className="w-3 h-3 fill-current" /><span>Arm & run</span></button>
                        <button type="button" onClick={() => hostRemove.mutate(id)} disabled={hostRemove.isPending}
                          title="Remove single scenario from queue"
                          className="p-1.5 text-zinc-400 hover:text-collapsed hover:bg-industrial-950 rounded border border-transparent hover:border-industrial-700 transition inline-flex items-center">
                          <Trash2 className="w-3.5 h-3.5" /></button>
                      </>}
                    </td>
                  </tr>;
                })}
                {proposals.map(proposal => <ProposalRow key={proposal.id} proposal={proposal}
                  profileLabel={labelForInfraId(connectedTargets, proposalInfraId(proposal))}
                  onEdit={() => { loadGenerated(proposal.profile_id, proposal.scenario, proposal.id); navigate('/experiments?tab=run'); }}
                  onDone={message => { setNotice(message); queryClient.invalidateQueries({ queryKey: ['host-proposals'] });
                    queryClient.invalidateQueries({ queryKey: ['pending'] });
                    queryClient.invalidateQueries({ queryKey: ['host-faults'] }); queryClient.invalidateQueries({ queryKey: ['batch-templates'] });
                    queryClient.invalidateQueries({ queryKey: ['templates'] }); }}
                  onError={setArmError} />)}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {!approval && (
        <details className="ui-panel" data-testid="queue-placeholders">
          <summary>Planned, not available yet</summary>
          <ul className="space-y-1 text-[11px] text-zinc-400">
            {PLANNED.map(([feature, reason]) => (
              <li key={feature}><button type="button" disabled className="opacity-50 mr-2">{feature}</button>{reason}</li>
            ))}
          </ul>
        </details>
      )}

      {/* Arm Injection Confirmation Modal: one dialog for every environment, each kind's own checks behind Confirm */}
      {armView && (
        <div className="fixed inset-0 bg-scrim/80 backdrop-blur-sm z-50 flex items-center justify-center p-4">
          <div ref={armDialog} role="dialog" aria-modal="true" aria-labelledby="arm-dialog-heading" className="arm-dialog bg-industrial-900 border-2 border-recovered-border rounded-lg max-w-lg w-full p-6 shadow-2xl font-mono space-y-4">
            <div className="flex items-center gap-3 text-recovered">
              <ShieldAlert className="w-8 h-8 shrink-0" />
              <div>
                <h3 id="arm-dialog-heading" className="text-base font-bold uppercase tracking-wider text-zinc-100">
                  ARM INJECTION — THIS IS NOT A DRILL
                </h3>
                <p className="text-xs text-recovered">
                  Mission-critical human confirmation gate
                </p>
              </div>
            </div>

            <div className="p-3.5 rounded bg-industrial-950 border border-industrial-800 space-y-2 text-xs">
              <div>
                <span className="text-zinc-400">Experiment:</span>{' '}
                <span className="text-zinc-100 font-semibold">{armView.name}</span>
              </div>
              <div>
                <span className="text-zinc-400">Target Service:</span>{' '}
                <span className="text-cyan-300">{armView.target}</span>{' '}
                <span className="text-zinc-500">({armView.scope})</span>
              </div>
              <div>
                <span className="text-zinc-400">Fault Chain:</span>{' '}
                <span className="text-zinc-200">{armView.faults.join(', ')}</span>
                {armView.details.map((detail, i) => (
                  <div key={i} className="text-zinc-400 break-words">{detail}</div>
                ))}
              </div>
              <div>
                <span className="text-zinc-400">Execution profile:</span>{' '}
                <span className="text-cyan-300">
                  {labelForInfraId(connectedTargets, armView.infraId)}
                </span><EnvBadge infraId={armView.infraId} />
                <div className="text-[10px] text-zinc-500 mt-0.5">
                  {armView.infraId}
                </div>
              </div>
              {armView.pinWarning && (
                  <div className="text-zinc-200 text-[11px]" data-testid="arm-pin-target">
                    This runs on {labelForInfraId(connectedTargets, armView.infraId)}, not on the active
                    profile ({labelForInfraId(connectedTargets, activeInfraId)}): its cluster, tunnel and Lab Mesh.
                  </div>
                )}
              {armView.hypothesis && (
                <div>
                  <span className="text-zinc-400">Resilience Hypothesis:</span>
                  <p className="text-zinc-300 italic text-[11px] mt-0.5">
                    "{armView.hypothesis}"
                  </p>
                </div>
              )}
            </div>

            {/* Arming Checkbox */}
            <label className="flex items-start gap-3 p-3 rounded bg-recovered-muted border border-recovered-border text-xs text-zinc-200 cursor-pointer">
              <input
                type="checkbox"
                checked={armConfirmed}
                onChange={(e) => setArmConfirmed(e.target.checked)}
                className="mt-0.5 rounded border-industrial-600 text-cyan-600 focus-visible:ring-2 focus-visible:ring-cyan-500 focus-visible:ring-offset-0 bg-industrial-900 w-4 h-4"
              />
              <span>
                I verify the blast radius boundaries and target namespace.{' '}{armView.abort}
              </span>
            </label>

            {/* MODIFIED: Stage 4 — 409 conflict honesty surface */}
            {armError && (
              <div
                data-testid="error-banner"
                className="p-2.5 rounded bg-collapsed-muted border border-collapsed-border text-collapsed text-xs"
              >
                {armError}
              </div>
            )}

            {/* Modal Actions */}
            <div className="flex justify-end items-center gap-3 pt-2">
              <button
                type="button"
                onClick={() => { setSelectedExperiment(null); setSelectedHost(null); }}
                className="px-4 py-2 bg-industrial-800 hover:bg-industrial-700 text-zinc-300 rounded text-xs transition"
              >
                Abort / Cancel
              </button>
              <button
                type="button"
                disabled={!armConfirmed || armMutation.isPending || hostArm.isPending}
                onClick={() => selectedHost ? hostArm.mutate(selectedHost) : armMutation.mutate(selectedExperiment!)}
                className="px-5 py-2 bg-collapsed-solid hover:brightness-95 disabled:opacity-60 text-collapsed-on font-bold rounded text-xs transition flex items-center gap-2 shadow-lg"
              >
                {armMutation.isPending || hostArm.isPending ? (
                  <RotateCcw className="w-4 h-4 animate-spin" />
                ) : (
                  <Play className="w-4 h-4 fill-current" />
                )}
                <span>CONFIRM & INJECT</span>
              </button>
            </div>
          </div>
        </div>
      )}
  </div>;
}
