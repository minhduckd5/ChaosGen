import React, { useEffect, useRef, useState } from 'react';
import { MessageSquare, Send, X, RotateCcw } from 'lucide-react';
import { api } from '../lib/api';
import { useInfraContext } from '../context/InfraContext';
import { ActionCard, ActionCardData } from './ActionCard';

interface ChatTurn {
  role: 'user' | 'assistant';
  content: string;
  cards?: ActionCardData[];
}

interface AIChatDrawerProps {
  open: boolean;
  onClose: () => void;
}

export const AIChatDrawer: React.FC<AIChatDrawerProps> = ({ open, onClose }) => {
  const { activeTarget } = useInfraContext();
  const [input, setInput] = useState('');
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [busy, setBusy] = useState(false);
  const [stubbed, setStubbed] = useState(false);
  // MODIFIED: restore chat error state used by send() and the drawer banner.
  const [error, setError] = useState<string | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (open) bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [open, turns, busy]);

  if (!open) return null;

  const send = async (override?: string) => {
    const text = (override ?? input).trim();
    if (!text || busy) return;
    setInput('');
    setError(null);
    const nextTurns: ChatTurn[] = [...turns, { role: 'user', content: text }];
    setTurns(nextTurns);
    setBusy(true);
    try {
      const res = await api.chat({
        messages: nextTurns.map((t) => ({ role: t.role, content: t.content })),
        target_context: activeTarget.label,
      });
      setStubbed(Boolean(res.stubbed));
      setTurns([
        ...nextTurns,
        {
          role: 'assistant',
          content: res.message.content,
          cards: res.action_cards || [],
        },
      ]);
    } catch (err: any) {
      setError(err.message || 'Chat request failed');
    } finally {
      setBusy(false);
    }
  };

  return (
    <aside
      data-testid="ai-chat-drawer"
      className="flex h-full w-[420px] shrink-0 flex-col border-l border-industrial-800 bg-industrial-900 font-mono shadow-2xl"
    >
      <div className="flex items-center justify-between border-b border-industrial-800 px-4 py-3">
        <div className="flex items-center gap-2 text-cyan-300">
          <MessageSquare className="h-4 w-4" />
          <div>
            <div className="text-xs font-bold uppercase tracking-wider text-zinc-100">
              AI Chaos Copilot
            </div>
            <div className="text-[10px] text-zinc-500">
              View filter context: {activeTarget.label}. Execution uses the saved execution profile.
            </div>
          </div>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="rounded p-1 text-zinc-500 hover:bg-industrial-800 hover:text-zinc-200"
          aria-label="Close chat"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="flex-1 space-y-3 overflow-y-auto p-4 text-xs">
        {turns.length === 0 && (
          <p className="text-zinc-500">
            Chat to pin target, namespace, fault, and duration. Use Chốt to emit the hatch
            script. Queue to HITL — chat never injects.
          </p>
        )}
        {stubbed && (
          <p className="rounded border border-amber-800 bg-amber-950/40 p-2 text-amber-200">
            STUB MODE (CHAOSGEN_CHAT_STUB) — not a live model.
          </p>
        )}
        {turns.map((t, idx) => (
          <div
            key={idx}
            className={`rounded border p-3 ${
              t.role === 'user'
                ? 'border-cyan-900/60 bg-cyan-950/30 text-zinc-200'
                : 'border-industrial-800 bg-industrial-950 text-zinc-300'
            }`}
          >
            <div className="mb-1 text-[10px] uppercase tracking-wider text-zinc-500">{t.role}</div>
            <div className="whitespace-pre-wrap leading-relaxed">{t.content}</div>
            {t.cards?.map((card) => (
              <ActionCard key={card.card_id} card={card} />
            ))}
          </div>
        ))}
        {busy && (
          <div className="flex items-center gap-2 text-zinc-500">
            <RotateCcw className="h-3.5 w-3.5 animate-spin" />
            Generating suggestion…
          </div>
        )}
        {error && <div className="rounded border border-rose-800 bg-rose-950/50 p-2 text-rose-300">{error}</div>}
        <div ref={bottomRef} />
      </div>

      <form
        className="border-t border-industrial-800 p-3"
        onSubmit={(e) => {
          e.preventDefault();
          void send();
        }}
      >
        <div className="flex gap-2">
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Describe anomaly or ask for a fault scenario…"
            className="flex-1 rounded border border-industrial-700 bg-industrial-950 px-3 py-2 text-xs text-zinc-200 focus:border-cyan-600 focus:outline-none"
            disabled={busy}
          />
          <button
            type="button"
            disabled={busy}
            onClick={() => {
              void send(
                'CONFIRM. Emit exactly one ucal-action-card hatch script from the parameters we agreed. Do not inject.'
              );
            }}
            className="rounded border border-emerald-800 px-2 py-2 text-[11px] text-emerald-300 hover:bg-emerald-950 disabled:opacity-40"
          >
            Chốt script
          </button>
          <button
            type="submit"
            disabled={busy || !input.trim()}
            className="inline-flex items-center gap-1 rounded bg-cyan-700 px-3 py-2 text-xs font-semibold text-white hover:bg-cyan-600 disabled:opacity-40"
          >
            <Send className="h-3.5 w-3.5" />
            Send
          </button>
        </div>
      </form>
    </aside>
  );
};
