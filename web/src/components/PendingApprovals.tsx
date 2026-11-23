import { useEffect, useRef, useState } from 'react';
import { Link, useLocation, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ShieldAlert, Trash2, Play, RotateCcw, CheckCircle2, Cpu, Sparkles, Layers } from 'lucide-react';
import { api } from '../lib/api';
import { PendingExperiment, QueueStage } from '../types';
import { inStage, stageOf } from '../lib/queueStage';
import { ConfirmDialog } from './ConfirmDialog';
import { BatchQueue } from './BatchQueue';
import { QueryFeedback } from './QueryFeedback';
import { useInfraContext } from '../context/InfraContext';
import { labelForInfraId } from '../lib/connectedEnvironments';
import { resolvePrimaryInfraId } from '../lib/primaryConnect';

const DRAFT = 'Frozen Review draft; target and readiness require separate verification.';
const PLANNED: Array<[string, string]> = [
  ['Several services in parallel', 'A batch can hold a parallel stage, but it cannot be armed until a live two-target HALT test passes.'],
  ['Several faults on one service', 'Refused by the server, because the cause of an effect could not be told apart.'],
  ['Disk I/O fault', 'No disk actuator exists.'],
  ['Memory percent dose', 'Refused by the server, because percent means percent of all available memory.'],
  ['Scheduled batch', 'Not built yet. Every run is armed by a person watching it.'],
];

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
  const [approvedName, setApprovedName] = useState<string | null>(null);
  const { data: settingsData } = useQuery({ queryKey: ['settings'], queryFn: api.getSettings });
  const primaryInfraId = resolvePrimaryInfraId(settingsData?.settings || {});
  const pendingQuery = useQuery({ queryKey: ['pending'], queryFn: api.getPending, refetchInterval: 3000 });
  const { data: pendingData } = pendingQuery;
  const staged = inStage(pendingData?.pending || [], stage);
  const experiments = staged.filter(exp => !exp.batch); // batch steps are armed as a batch, below
  const activeInfraId = pendingData?.active_infra_id ?? primaryInfraId;
  const mismatched = experiments.filter(e => e.infra_id && activeInfraId && e.infra_id !== activeInfraId);
  // HITL Queue State
  const [selectedExperiment, setSelectedExperiment] = useState<{
    index: number;
    exp: PendingExperiment;
  } | null>(null);
  const [armConfirmed, setArmConfirmed] = useState(false);
  const [armError, setArmError] = useState<string | null>(null);
  const [armChecking, setArmChecking] = useState(false);
  const armDialog = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!selectedExperiment || !armDialog.current) return;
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
  }, [selectedExperiment]);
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
      setApprovedName(null);
      const fresh = await api.getPending();
      queryClient.setQueryData(['pending'], fresh);
      const matches = fresh.pending.filter(exp => selected.scenario_id && exp.scenario_id === selected.scenario_id && stageOf(exp) === stage);
      if (matches.length !== 1) throw new Error('The queue changed. Review the current scenario and try again.');
      const exp = matches[0];
      return api.approveScript(exp.index ?? fresh.pending.indexOf(exp), exp.scenario_id!);
    },
    onSuccess: (res, selected) => {
      if (!res.approved) setArmError(res.reason || 'The script was not approved.');
      else if (approval) setApprovedName(selected.name);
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
  const rejectAllMutation = useMutation({
    mutationFn: () => api.rejectAllPending(stage),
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
  return <div className="approval-workspace">
    {armChecking && <p role="status">Checking the current pending queue…</p>}
    {approvedName && <p role="status">{approvedName} moved to the pending queue. Nothing was injected. <Link className="underline" to="/experiments?tab=queue">Open pending queue</Link></p>}
      {/* HITL Table Section */}
      <div id={approval ? 'approvals' : 'pending-queue'} ref={panel} className="bg-industrial-900 border border-industrial-800 rounded-lg overflow-hidden">
        {/* Table Header Controls */}
        <div className="p-4 border-b border-industrial-800 flex justify-between items-center bg-industrial-950">
          <div className="flex items-center gap-2">
            <ShieldAlert className="w-4 h-4 text-amber-400" />
            <h2 className="text-sm font-semibold font-mono text-zinc-200 uppercase tracking-wider">
              {title}
            </h2>
            <span className="text-[11px] text-zinc-500">
              {approval ? 'Approve moves a script to the pending queue. It never injects.' : 'Arm & run injects the fault.'}
            </span>
          </div>

          {staged.length > 0 && (
            <button
              onClick={() => setRejectAllOpen(true)}
              disabled={rejectAllMutation.isPending}
              className="flex items-center gap-1.5 px-3 py-1 bg-industrial-800 hover:bg-rose-950 text-zinc-400 hover:text-rose-300 border border-industrial-700 hover:border-rose-800 rounded text-xs font-mono transition"
            >
              <Trash2 className="w-3.5 h-3.5" />
              <span>Reject All</span>
            </button>
          )}
        </div>

        {/* MODIFIED: MS-Q1 — pin≠Active inject banner (Settings Active, not Dashboard filter) */}
        {mismatched.length > 0 && (
          <div
            className="px-4 py-3 bg-amber-950/50 border-b border-amber-800 text-xs font-mono text-amber-100"
            data-testid="queue-pin-mismatch-banner"
          >
            <span className="font-semibold text-amber-300">{mismatched.length}</span> queued
            item(s) pinned to a different execution profile than the saved selection (
            <span className="text-zinc-200">
              {labelForInfraId(connectedTargets, activeInfraId)}
            </span>
            ). Arm will return 409 until you restore the matching execution profile in Settings — no silent
            retarget (MS-Q0/Q1).
          </div>
        )}

        <ConfirmDialog
          open={rejectAllOpen}
          mode="danger"
          title={approval ? 'Reject All Pending Approvals' : 'Clear Pending Queue'}
          description={`Remove ${staged.length} script(s) from ${title}, batch steps included. The other list is not changed.`}
          confirmLabel="REJECT ALL"
          requireArm
          armLabel={`I confirm clearing ${title}.`}
          confirmDisabled={rejectAllMutation.isPending}
          onCancel={() => setRejectAllOpen(false)}
          onConfirm={() => rejectAllMutation.mutate()}
        />

        <QueryFeedback label={approval ? 'Approval queue' : 'Pending queue'} query={pendingQuery} />
        {!approval && <div className="p-4"><BatchQueue rows={staged} /></div>}
        {armError && !selectedExperiment && <p role="alert" className="p-4 text-rose-400">{armError}</p>}
        {/* Table Content */}
        {!pendingData || (experiments.length === 0 && staged.length > 0) ? null : experiments.length === 0 ? (
          <div className="p-12 text-center font-mono space-y-2">
            <CheckCircle2 className="w-8 h-8 text-zinc-600 mx-auto" />
            <div className="text-xs text-zinc-400">{approval ? 'Approval queue' : 'Pending queue'} is empty. Orchestrator status: {pendingData?.state ?? 'unknown'}.</div>
            <div className="text-[11px] text-zinc-600">
              {approval ? 'Generated scripts appear here.' : 'Approve a script in Analyze, add one from the Catalog, or send a batch from Run.'}
            </div>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left font-mono text-xs border-collapse">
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
                    className={`hover:bg-industrial-850/50 transition-colors${requested && exp.scenario_id === requested ? ' bg-amber-950/40' : ''}`}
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
                        className={`text-[11px] ${
                          exp.infra_id && activeInfraId && exp.infra_id !== activeInfraId
                            ? 'text-amber-300'
                            : 'text-cyan-300'
                        }`}
                        data-testid={`queue-pin-${idx}`}
                      >
                        {labelForInfraId(connectedTargets, exp.infra_id)}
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
                            className="px-2 py-0.5 rounded bg-rose-950/60 text-rose-300 border border-rose-900 text-[10px]"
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
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-purple-950/70 border border-purple-800 text-purple-300 text-[10px]">
                            <Layers className="w-3 h-3" />
                            Catalog
                          </span>
                        )}

                        {exp.readiness_reasons?.includes(DRAFT) ? (
                          <span className="text-[11px] text-zinc-400">unvalidated draft</span>
                        ) : exp.confidence !== null && exp.confidence !== undefined && (
                          <span className="text-[11px] font-semibold text-emerald-400">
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
                        <div className="text-[10px] text-amber-400/90 mb-1 max-w-[14rem] text-right ml-auto whitespace-normal break-words">
                          <span className="block font-semibold">{exp.readiness_state}</span>
                          {exp.readiness_reasons?.map((reason, i) => <span className="block" key={i}>{reason}</span>)}
                        </div>
                      ) : null}
                      {approval ? (
                        <button
                          data-testid={`approve-script-${idx}`}
                          onClick={() => approveMutation.mutate(exp)}
                          disabled={approveMutation.isPending || exp.readiness_reasons?.includes(DRAFT)}
                          className="px-3 py-1.5 bg-cyan-700 hover:bg-cyan-600 disabled:opacity-40 disabled:cursor-not-allowed text-white font-medium rounded text-xs transition inline-flex items-center gap-1 shadow-sm"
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
                              className="px-3 py-1.5 bg-industrial-800 hover:bg-industrial-700 disabled:opacity-40 text-zinc-200 rounded text-xs transition inline-flex items-center gap-1"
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
                            className="px-3 py-1.5 bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 disabled:cursor-not-allowed text-white font-medium rounded text-xs transition inline-flex items-center gap-1 shadow-sm"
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
                        className="p-1.5 text-zinc-400 hover:text-rose-400 hover:bg-industrial-950 rounded border border-transparent hover:border-industrial-700 transition inline-flex items-center"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </td>
                  </tr>
                ))}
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

      {/* Arm Injection Confirmation Modal */}
      {selectedExperiment && (
        <div className="fixed inset-0 bg-scrim/80 backdrop-blur-sm z-50 flex items-center justify-center p-4">
          <div ref={armDialog} role="dialog" aria-modal="true" aria-labelledby="arm-dialog-heading" className="arm-dialog bg-industrial-900 border-2 border-amber-500 rounded-lg max-w-lg w-full p-6 shadow-2xl font-mono space-y-4">
            <div className="flex items-center gap-3 text-amber-400">
              <ShieldAlert className="w-8 h-8 shrink-0" />
              <div>
                <h3 id="arm-dialog-heading" className="text-base font-bold uppercase tracking-wider text-zinc-100">
                  ARM INJECTION — THIS IS NOT A DRILL
                </h3>
                <p className="text-xs text-amber-300">
                  Mission-critical human confirmation gate
                </p>
              </div>
            </div>

            <div className="p-3.5 rounded bg-industrial-950 border border-industrial-800 space-y-2 text-xs">
              <div>
                <span className="text-zinc-400">Experiment:</span>{' '}
                <span className="text-zinc-100 font-semibold">{selectedExperiment.exp.name}</span>
              </div>
              <div>
                <span className="text-zinc-400">Target Service:</span>{' '}
                <span className="text-cyan-300">{selectedExperiment.exp.target}</span>{' '}
                <span className="text-zinc-500">
                  ({selectedExperiment.exp.namespace || 'default'})
                </span>
              </div>
              <div>
                <span className="text-zinc-400">Fault Chain:</span>{' '}
                <span className="text-rose-300">
                  {selectedExperiment.exp.fault_types.join(', ')}
                </span>
                {selectedExperiment.exp.fault_details?.map((detail, i) => (
                  <div key={i} className="text-zinc-400 break-words">{detail}</div>
                ))}
              </div>
              <div>
                <span className="text-zinc-400">Execution profile:</span>{' '}
                <span className="text-cyan-300">
                  {labelForInfraId(connectedTargets, selectedExperiment.exp.infra_id)}
                </span>
                <div className="text-[10px] text-zinc-500 mt-0.5">
                  {selectedExperiment.exp.infra_id}
                </div>
              </div>
              {selectedExperiment.exp.infra_id &&
                activeInfraId &&
                selectedExperiment.exp.infra_id !== activeInfraId && (
                  <div className="text-amber-300 text-[11px]">
                    Saved execution profile is {labelForInfraId(connectedTargets, activeInfraId)} —
                    Arm will be blocked (409) until the execution profile matches the pin.
                  </div>
                )}
              {selectedExperiment.exp.hypothesis && (
                <div>
                  <span className="text-zinc-400">Resilience Hypothesis:</span>
                  <p className="text-zinc-300 italic text-[11px] mt-0.5">
                    "{selectedExperiment.exp.hypothesis}"
                  </p>
                </div>
              )}
            </div>

            {/* Arming Checkbox */}
            <label className="flex items-start gap-3 p-3 rounded bg-amber-950/40 border border-amber-900 text-xs text-amber-200 cursor-pointer">
              <input
                type="checkbox"
                checked={armConfirmed}
                onChange={(e) => setArmConfirmed(e.target.checked)}
                className="mt-0.5 rounded border-amber-600 text-amber-500 focus:ring-0 focus:ring-offset-0 bg-industrial-900 w-4 h-4"
              />
              <span>
                I verify the blast radius boundaries and target namespace.{' '}
                {selectedExperiment.exp.automatic_abort
                  ? 'An automatic abort condition is set, and I will still watch the run.'
                  : 'There is NO automatic abort: I will watch the run and press HALT myself.'}
              </span>
            </label>

            {/* MODIFIED: Stage 4 — 409 conflict honesty surface */}
            {armError && (
              <div
                data-testid="error-banner"
                className="p-2.5 rounded bg-rose-950 border border-rose-800 text-rose-300 text-xs"
              >
                {armError}
              </div>
            )}

            {/* Modal Actions */}
            <div className="flex justify-end items-center gap-3 pt-2">
              <button
                type="button"
                onClick={() => setSelectedExperiment(null)}
                className="px-4 py-2 bg-industrial-800 hover:bg-industrial-700 text-zinc-300 rounded text-xs transition"
              >
                Abort / Cancel
              </button>
              <button
                type="button"
                disabled={!armConfirmed || armMutation.isPending}
                onClick={() => armMutation.mutate(selectedExperiment)}
                className="px-5 py-2 bg-rose-600 hover:bg-rose-500 disabled:opacity-40 text-white font-bold rounded text-xs transition flex items-center gap-2 shadow-lg"
              >
                {armMutation.isPending ? (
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
