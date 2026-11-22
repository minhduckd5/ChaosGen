import React from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Layers, Sparkles } from 'lucide-react';
import { api } from '../lib/api';
import { ConfirmDialog } from './ConfirmDialog';

export interface ActionCardData {
  card_id: string;
  title: string;
  fault_type: string;
  target: string;
  duration: string;
  parameters: Record<string, unknown>;
  rationale: string;
  confidence: number;
  raw_ucal_yaml: string;
  namespace?: string | null;
}

interface ActionCardProps {
  card: ActionCardData;
}

function hatchBody(card: ActionCardData) {
  const fault: Record<string, unknown> = {
    fault_type: card.fault_type,
    duration: card.duration,
    ...(card.parameters || {}),
  };
  if (card.fault_type === 'network_latency' && card.parameters?.latency_ms != null) {
    fault.latency = `${card.parameters.latency_ms}ms`;
  }
  return {
    name: card.title,
    description: card.rationale,
    target: {
      type: 'service',
      name: card.target,
      namespace: card.namespace || 'default',
    },
    faults: [fault],
    rollback: true,
  };
}

export const ActionCard: React.FC<ActionCardProps> = ({ card }) => {
  const queryClient = useQueryClient();
  const [confirmOpen, setConfirmOpen] = React.useState(false);

  // MODIFIED: Stage 2b — Queue to HITL only (never approve / never run)
  const queueMutation = useMutation({
    mutationFn: () => api.queueChatAction(card),
    onSuccess: () => {
      setConfirmOpen(false);
      queryClient.invalidateQueries({ queryKey: ['pending'] });
      queryClient.invalidateQueries({ queryKey: ['status'] });
    },
  });

  return (
    <div
      data-testid="action-card"
      className="my-3 rounded-lg border border-emerald-700/60 bg-industrial-950 p-4 font-mono text-xs shadow-lg"
    >
      <div className="mb-2 flex items-center justify-between border-b border-industrial-800 pb-2">
        <span className="flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-wider text-emerald-400">
          <Sparkles className="h-3.5 w-3.5" />
          Actionable Chaos Spec
        </span>
        <span className="text-[10px] text-zinc-500">
          Confidence: {Math.round(card.confidence * 100)}%
        </span>
      </div>

      <h4 className="text-sm font-semibold text-zinc-100">{card.title}</h4>
      <p className="mt-1 text-[11px] italic text-zinc-400">{card.rationale}</p>

      <div className="mt-2 grid grid-cols-2 gap-2 rounded border border-industrial-800 bg-industrial-900 p-2">
        <div>
          <span className="text-zinc-500">Fault:</span>{' '}
          <span className="text-amber-300">{card.fault_type}</span>
        </div>
        <div>
          <span className="text-zinc-500">Target:</span>{' '}
          <span className="text-cyan-300">{card.target}</span>
        </div>
        <div>
          <span className="text-zinc-500">Duration:</span>{' '}
          <span className="text-zinc-200">{card.duration}</span>
        </div>
        <div>
          <span className="text-zinc-500">NS:</span>{' '}
          <span className="text-zinc-300">{card.namespace || 'default'}</span>
        </div>
      </div>

      <div className="mt-2 text-[10px] uppercase tracking-wider text-zinc-500">
        Hatch schema
      </div>
      <pre className="mt-1 max-h-40 overflow-auto rounded border border-industrial-800 bg-industrial-900 p-2 text-[10px] text-zinc-400">
        {JSON.stringify(hatchBody(card), null, 2)}
      </pre>

      <div className="mt-3 flex items-center gap-2">
        <button
          type="button"
          onClick={() => setConfirmOpen(true)}
          disabled={queueMutation.isPending}
          data-testid="queue-to-hitl"
          className="inline-flex items-center gap-1.5 rounded bg-emerald-700 px-3 py-1.5 text-[11px] font-medium text-white transition hover:bg-emerald-600 disabled:opacity-50"
        >
          <Layers className="h-3.5 w-3.5" />
          Queue to HITL Review
        </button>
        <span className="text-[10px] text-zinc-600">Chat never injects — HITL approve required</span>
      </div>

      {queueMutation.isSuccess && (
        <p className="mt-1.5 text-[11px] text-emerald-400">
          Staged to pending queue (injected=false). Approve it in Analyze, Pending approvals.
        </p>
      )}
      {queueMutation.isError && (
        <p className="mt-1.5 text-[11px] text-rose-400">
          Failed to queue: {(queueMutation.error as Error).message}
        </p>
      )}

      <ConfirmDialog
        open={confirmOpen}
        mode="primary"
        title="Queue Action Card to HITL"
        description={`Stage "${card.title}" into Pending approvals. This does not inject.`}
        confirmLabel="QUEUE TO HITL"
        requireArm
        armLabel="I understand this only stages a pending scenario; injection still requires Approve, then Arm & run."
        confirmDisabled={queueMutation.isPending}
        onCancel={() => setConfirmOpen(false)}
        onConfirm={() => queueMutation.mutate()}
      />
    </div>
  );
};
