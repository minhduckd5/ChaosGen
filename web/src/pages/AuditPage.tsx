import { outcomeLabel, runOutcome } from '../lib/runOutcome';
import React, { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ScrollText, Download, ChevronRight } from 'lucide-react';
import { api } from '../lib/api';
import { AuditEvent } from '../types';
import { PeekPanel } from '../components/PeekPanel';
import { NarrativeVsFactsDiff } from '../components/NarrativeVsFactsDiff';
import {
  EVENT_TYPE_VALUES,
  PATH_USED_FILTER_GROUPS,
  PATH_USED_VALUES,
  pathUsedInGroup,
} from '../lib/auditEnums';
import { useInfraContext } from '../context/InfraContext';

export function infraHint(ev: AuditEvent): string {
  const ctx = ev.target_cluster_context as Record<string, unknown> | null | undefined;
  if (!ctx) return 'unknown';
  const env = String(ctx.environment_hint || ctx.cluster_type || '').toLowerCase();
  // host fault events carry infra_id connect-host:<profile> and hint bare_metal; the filter offers them as type host
  if (String(ctx.infra_id || '').startsWith('connect-host') || env.includes('bare_metal')) return 'host';
  if (env.includes('k8s') || env.includes('kube')) return 'kubernetes';
  if (env.includes('docker')) return 'docker';
  if (env.includes('broker') || env.includes('kafka')) return 'broker';
  if (env.includes('toxi')) return 'toxiproxy';
  return 'unknown';
}

function actorChannel(ev: AuditEvent): string {
  const path = ev.path_used || '';
  if (path.startsWith('cli_') || path === 'cli_approve_all_force') return 'cli';
  if (path.startsWith('api_') || path === 'ai_hitl' || path === 'operator_direct') return 'web_spa';
  if (path === 'module_direct' || path === 'skip_gatekeeper') return 'pipeline';
  return 'other';
}

function exportFiltered(events: AuditEvent[], format: 'jsonl' | 'csv') {
  // Gate 4: export ONLY the filtered set currently in view
  let blob: Blob;
  let filename: string;
  if (format === 'jsonl') {
    const body = events.map((e) => JSON.stringify(e)).join('\n');
    blob = new Blob([body ? body + '\n' : ''], { type: 'application/x-ndjson' });
    filename = `audit-filtered-${events.length}.jsonl`;
  } else {
    const headers = [
      'timestamp',
      'event_type',
      'actor',
      'path_used',
      'run_id',
      'experiment_name',
      'outcome',
      'notes',
    ];
    const rows = events.map((e) =>
      headers
        .map((h) => {
          const row = e as unknown as Record<string, unknown>;
          const v = row[h];
          const s = v == null ? '' : String(v);
          return `"${s.replace(/"/g, '""')}"`;
        })
        .join(',')
    );
    blob = new Blob([[headers.join(','), ...rows].join('\n')], { type: 'text/csv' });
    filename = `audit-filtered-${events.length}.csv`;
  }
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export const AuditPage: React.FC = () => {
  const { connectedTargets } = useInfraContext();
  const [selectedEvent, setSelectedEvent] = useState<AuditEvent | null>(null);
  const [infraFilter, setInfraFilter] = useState<string>('all');
  const [channelFilter, setChannelFilter] = useState<string>('all');
  const [pathFilter, setPathFilter] = useState<string>('all');
  const [eventTypeFilter, setEventTypeFilter] = useState<string>('all');

  const { data: summaryData } = useQuery({
    queryKey: ['audit', 'summary'],
    queryFn: api.getAuditSummary,
    refetchInterval: 5000,
  });

  const { data: auditData, isLoading } = useQuery({
    queryKey: ['audit', 'recent'],
    queryFn: () => api.getAuditRecent(200),
    refetchInterval: 5000,
  });

  const { data: historyData } = useQuery({
    queryKey: ['history'],
    queryFn: api.getHistory,
    refetchInterval: 10000,
  });

  const { data: verdict } = useQuery({
    queryKey: ['last-verdict'],
    queryFn: api.getLastVerdict,
    retry: false,
  });

  const events: AuditEvent[] = auditData?.events || [];
  const summary = summaryData || {
    all: 0,
    total: 0,
    pass: 0,
    fail: 0,
    partial: 0,
    no_target: 0,
    inconclusive: 0,
    success: 0,
    failure: 0,
    aborted: 0,
    blocked: 0,
  };

  const filteredEvents = useMemo(() => {
    return events.filter((ev) => {
      if (infraFilter !== 'all') {
        const hint = infraHint(ev);
        if (infraFilter === 'unknown') {
          if (hint !== 'unknown') return false;
        } else if (hint !== infraFilter) {
          return false;
        }
      }
      if (channelFilter !== 'all' && actorChannel(ev) !== channelFilter) return false;
      if (!pathUsedInGroup(ev.path_used, pathFilter)) return false;
      if (eventTypeFilter !== 'all' && ev.event_type !== eventTypeFilter) return false;
      return true;
    });
  }, [events, infraFilter, channelFilter, pathFilter, eventTypeFilter]);

  // Gate 3: pair ground truth by run_id only
  const pairedFacts = useMemo(() => {
    if (!selectedEvent?.run_id) return null;
    const rid = selectedEvent.run_id;
    const run = (historyData?.runs || []).find((r) => r.run_id === rid);
    if (run) {
      return {
        verdict: outcomeLabel(runOutcome(run)).toUpperCase(),
        duration_actual:
          run.duration_seconds != null ? `${run.duration_seconds}s` : null,
        steady_state_recovered: undefined,
        sli_status: 'UNKNOWN' as const,
        source: 'experiments/history',
        measured_latency_p99: null,
        error_rate_percentage: null,
      };
    }
    const v = verdict as Record<string, unknown> | undefined;
    if (v && (v.run_id === rid || String(v.run_id || '') === rid)) {
      return {
        verdict: String(v.verdict || v.outcome || 'UNKNOWN'),
        duration_actual: v.duration != null ? String(v.duration) : null,
        steady_state_recovered:
          typeof v.steady_state_recovered === 'boolean'
            ? v.steady_state_recovered
            : null,
        sli_status: 'UNKNOWN' as const,
        source: 'verdict/last',
        measured_latency_p99: v.latency_p99 != null ? String(v.latency_p99) : null,
        error_rate_percentage: v.error_rate != null ? String(v.error_rate) : null,
      };
    }
    return null;
  }, [selectedEvent, historyData, verdict]);

  const getEventTypeColor = (type: string) => {
    switch (type) {
      case 'queued':
        return 'text-cyan-400 bg-cyan-950/70 border-cyan-800';
      case 'script_approved':
        return 'text-cyan-300 bg-cyan-950/70 border-cyan-800';
      case 'approved':
        return 'text-emerald-400 bg-emerald-950/70 border-emerald-800';
      case 'rejected':
        return 'text-zinc-400 bg-zinc-900 border-zinc-700';
      case 'inject_started':
        return 'text-rose-400 bg-rose-950/70 border-rose-800 font-bold';
      case 'inject_finished':
        return 'text-purple-400 bg-purple-950/70 border-purple-800 font-semibold';
      case 'rollback':
        return 'text-amber-400 bg-amber-950/70 border-amber-800';
      case 'hatch_used':
        return 'text-orange-400 bg-orange-950/70 border-orange-800 font-bold';
      case 'orphan_sweep':
        return 'text-blue-400 bg-blue-950/70 border-blue-800';
      default:
        return 'text-zinc-400 bg-zinc-900 border-zinc-800';
    }
  };

  return (
    <div className="mx-auto max-w-7xl space-y-6 p-6 font-mono">
      <div className="flex flex-col gap-4 rounded-lg border border-industrial-800 bg-industrial-900 p-5 md:flex-row md:items-center md:justify-between">
        <div>
          <div className="flex items-center gap-2">
            <ScrollText className="h-5 w-5 text-emerald-400" />
            <h1 className="text-lg font-bold tracking-tight text-zinc-100">
              AUDIT TRAIL & INCIDENT TIMELINE
            </h1>
          </div>
          <p className="mt-1 max-w-2xl text-xs text-zinc-400">
            Append-only JSONL audit. Filters use live PathUsed enum (
            {PATH_USED_VALUES.length} values). Export respects the active filter set.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => exportFiltered(filteredEvents, 'jsonl')}
            className="inline-flex items-center gap-1.5 rounded border border-industrial-700 bg-industrial-850 px-3 py-1.5 text-xs text-zinc-300 hover:bg-industrial-800"
          >
            <Download className="h-3.5 w-3.5" />
            Export JSONL ({filteredEvents.length})
          </button>
          <button
            type="button"
            onClick={() => exportFiltered(filteredEvents, 'csv')}
            className="inline-flex items-center gap-1.5 rounded border border-industrial-700 bg-industrial-850 px-3 py-1.5 text-xs text-zinc-300 hover:bg-industrial-800"
          >
            <Download className="h-3.5 w-3.5" />
            Export CSV ({filteredEvents.length})
          </button>
        </div>
      </div>

      {/* Summary chips (outcome — orthogonal to path filters) */}
      <div className="space-y-1 text-[10px] uppercase tracking-wider text-zinc-500">
        <div>
          Run verdicts — pass {summary.pass} · fail {summary.fail} · partial {summary.partial} ·
          inconclusive {summary.inconclusive}
        </div>
        <div>
          Events — total {summary.total || summary.all || events.length} · succeeded {summary.success}{' '}
          · failed {summary.failure} · aborted {summary.aborted} · blocked {summary.blocked}
        </div>
      </div>

      {/* 3-axis filters */}
      <div className="grid gap-3 rounded-lg border border-industrial-800 bg-industrial-900 p-4 md:grid-cols-2 lg:grid-cols-4">
        <label className="space-y-1 text-[10px] uppercase tracking-wider text-zinc-500">
          Infra
          <select
            value={infraFilter}
            onChange={(e) => setInfraFilter(e.target.value)}
            className="mt-1 w-full rounded border border-industrial-700 bg-industrial-950 px-2 py-1.5 text-xs normal-case text-zinc-200"
          >
            <option value="all">All connected / unscoped</option>
            {connectedTargets
              .filter((t) => t.id !== 'all')
              .map((t) => (
                <option key={t.id} value={t.type}>
                  {t.label}
                </option>
              ))}
            <option value="unknown">Unscoped / unknown</option>
          </select>
        </label>

        <label className="space-y-1 text-[10px] uppercase tracking-wider text-zinc-500">
          Actor channel
          <select
            value={channelFilter}
            onChange={(e) => setChannelFilter(e.target.value)}
            className="mt-1 w-full rounded border border-industrial-700 bg-industrial-950 px-2 py-1.5 text-xs normal-case text-zinc-200"
          >
            <option value="all">All channels</option>
            <option value="web_spa">Web SPA / API</option>
            <option value="cli">CLI Operator</option>
            <option value="pipeline">Automated / module</option>
            <option value="other">Other</option>
          </select>
        </label>

        <label className="space-y-1 text-[10px] uppercase tracking-wider text-zinc-500">
          Path used (enum)
          <select
            value={pathFilter}
            onChange={(e) => setPathFilter(e.target.value)}
            className="mt-1 w-full rounded border border-industrial-700 bg-industrial-950 px-2 py-1.5 text-xs normal-case text-zinc-200"
          >
            {PATH_USED_FILTER_GROUPS.map((g) => (
              <option key={g.id} value={g.id}>
                {g.label}
                {g.id !== 'all' ? ` (${g.values.join(', ')})` : ''}
              </option>
            ))}
          </select>
        </label>

        <label className="space-y-1 text-[10px] uppercase tracking-wider text-zinc-500">
          Event type
          <select
            value={eventTypeFilter}
            onChange={(e) => setEventTypeFilter(e.target.value)}
            className="mt-1 w-full rounded border border-industrial-700 bg-industrial-950 px-2 py-1.5 text-xs normal-case text-zinc-200"
          >
            <option value="all">All event types</option>
            {EVENT_TYPE_VALUES.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
        </label>
      </div>

      <div className="overflow-hidden rounded-lg border border-industrial-800 bg-industrial-900">
        {isLoading ? (
          <div className="p-12 text-center text-xs text-zinc-500">Loading audit timeline...</div>
        ) : filteredEvents.length === 0 ? (
          <div className="p-12 text-center text-xs text-zinc-500">
            No audit records matching current filters ({filteredEvents.length} of {events.length}).
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-xs">
              <thead>
                <tr className="border-b border-industrial-800 bg-industrial-950 text-[11px] uppercase tracking-wider text-zinc-400">
                  <th className="px-4 py-3 font-medium">Timestamp</th>
                  <th className="px-4 py-3 font-medium">Event Type</th>
                  <th className="px-4 py-3 font-medium">Actor & Path</th>
                  <th className="px-4 py-3 font-medium">Experiment</th>
                  <th className="px-4 py-3 font-medium">Outcome</th>
                  <th className="px-4 py-3 text-right font-medium">Peek</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-industrial-800">
                {filteredEvents.map((ev) => (
                  <tr
                    key={ev.event_id}
                    onClick={() => setSelectedEvent(ev)}
                    className="cursor-pointer transition hover:bg-industrial-850/50"
                  >
                    <td className="whitespace-nowrap px-4 py-3 text-[11px] text-zinc-400">
                      {new Date(ev.timestamp).toLocaleString()}
                    </td>
                    <td className="whitespace-nowrap px-4 py-3">
                      <span
                        className={`rounded border px-2 py-0.5 font-mono text-[10px] uppercase ${getEventTypeColor(
                          ev.event_type
                        )}`}
                      >
                        {ev.event_type.replace(/_/g, ' ')}
                      </span>
                    </td>
                    <td className="whitespace-nowrap px-4 py-3">
                      <div className="font-medium text-zinc-200">{ev.actor}</div>
                      <div className="mt-0.5 text-[10px] text-purple-400">{ev.path_used}</div>
                    </td>
                    <td className="px-4 py-3 text-zinc-300">
                      {ev.experiment_name || <span className="italic text-zinc-600">—</span>}
                    </td>
                    <td className="whitespace-nowrap px-4 py-3">
                      {ev.outcome ? (
                        <span className="text-[11px] font-semibold text-zinc-300">
                          {ev.outcome.toUpperCase()}
                        </span>
                      ) : (
                        <span className="italic text-zinc-600">—</span>
                      )}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <span className="inline-flex items-center gap-1 text-[11px] text-zinc-500 hover:text-cyan-400">
                        View
                        <ChevronRight className="h-3.5 w-3.5" />
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <PeekPanel
        isOpen={!!selectedEvent}
        onClose={() => setSelectedEvent(null)}
        title={
          selectedEvent
            ? `Audit — ${selectedEvent.event_type}`
            : 'Audit detail'
        }
        badge={
          selectedEvent
            ? {
                text: selectedEvent.path_used,
                variant:
                  selectedEvent.path_used === 'api_halt'
                    ? 'danger'
                    : selectedEvent.outcome === 'success'
                      ? 'success'
                      : 'neutral',
              }
            : undefined
        }
        width="xl"
      >
        {selectedEvent && (
          <div className="space-y-4 font-mono text-xs">
            <NarrativeVsFactsDiff
              joinKey="run_id"
              runId={selectedEvent.run_id}
              hypothesis={{
                rationale: selectedEvent.notes || '',
                notes: selectedEvent.notes,
                experiment_name: selectedEvent.experiment_name,
                path_used: selectedEvent.path_used,
                outcome: selectedEvent.outcome,
              }}
              telemetryFacts={pairedFacts}
              unpairedReason={
                !selectedEvent.run_id
                  ? 'Event has no run_id — cannot join to history/verdict.'
                  : undefined
              }
            />

            <div className="space-y-2 rounded border border-industrial-800 bg-industrial-950 p-3 text-[11px]">
              <div className="font-semibold uppercase tracking-wider text-zinc-400">
                Provenance
              </div>
              <div className="flex justify-between border-b border-industrial-850 py-1">
                <span className="text-zinc-500">Event ID</span>
                <span className="select-all text-zinc-300">{selectedEvent.event_id}</span>
              </div>
              <div className="flex justify-between border-b border-industrial-850 py-1">
                <span className="text-zinc-500">Timestamp</span>
                <span className="text-zinc-300">{selectedEvent.timestamp}</span>
              </div>
              <div className="flex justify-between border-b border-industrial-850 py-1">
                <span className="text-zinc-500">Actor</span>
                <span className="font-semibold text-cyan-400">{selectedEvent.actor}</span>
              </div>
              {selectedEvent.blast_radius_ref && (
                <pre className="mt-2 overflow-x-auto rounded border border-industrial-800 p-2 text-[10px] text-zinc-400">
                  {JSON.stringify(selectedEvent.blast_radius_ref, null, 2)}
                </pre>
              )}
              {selectedEvent.target_cluster_context && (
                <pre className="mt-2 overflow-x-auto rounded border border-industrial-800 p-2 text-[10px] text-zinc-400">
                  {JSON.stringify(selectedEvent.target_cluster_context, null, 2)}
                </pre>
              )}
            </div>
          </div>
        )}
      </PeekPanel>
    </div>
  );
};
