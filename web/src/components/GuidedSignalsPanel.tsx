import React, { useMemo, useState } from 'react';
import { ChevronDown, ChevronRight, RotateCcw } from 'lucide-react';
import type { DiscoveredSignal, GuidedCatalogResponse } from '../lib/guidedSignals';
import { BUCKET_LABELS, BUCKET_ORDER, previewQuery } from '../lib/guidedSignals';

type Props = {
  catalog: GuidedCatalogResponse | null;
  discovering: boolean;
  discoverError: string | null;
  selectedIds: Set<string>;
  onToggle: (id: string) => void;
  onSuggested: () => void;
  onSelectAll: () => void;
  onDeselectAll: () => void;
  onRediscover: () => void;
  ingestMode: 'default' | 'custom';
  onIngestModeChange: (mode: 'default' | 'custom') => void;
  // MODIFIED: legacy GUI — Check connection gates ingest mode + signal prefetch
  telemetryConnected: boolean;
  checking: boolean;
  checkStatus: string | null;
  onCheckConnection: () => void;
};

export const GuidedSignalsPanel: React.FC<Props> = ({
  catalog,
  discovering,
  discoverError,
  selectedIds,
  onToggle,
  onSuggested,
  onSelectAll,
  onDeselectAll,
  onRediscover,
  ingestMode,
  onIngestModeChange,
  telemetryConnected,
  checking,
  checkStatus,
  onCheckConnection,
}) => {
  // MODIFIED: entering Custom starts with every signal group collapsed.
  const [openBuckets, setOpenBuckets] = useState<Record<string, boolean>>({});

  const byBucket = useMemo(() => {
    const map: Record<string, DiscoveredSignal[]> = {
      traffic: [],
      errors: [],
      latency: [],
      saturation: [],
      logs: [],
    };
    for (const q of catalog?.queries || []) {
      const b = q.bucket in map ? q.bucket : 'traffic';
      map[b].push(q);
    }
    return map;
  }, [catalog]);

  const checkOk = telemetryConnected;

  return (
    <div
      className="bg-industrial-900 border border-industrial-800 rounded-lg p-4 font-mono text-xs space-y-3"
      data-testid="guided-signals-panel"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="font-semibold uppercase tracking-wider text-zinc-200">
            Ingest &amp; golden signals
          </div>
          <p className="text-[11px] text-zinc-500 mt-0.5">
            Check connection first (legacy GUI). Then choose Default packs or Custom Guided Discovery.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <label className="flex items-center gap-1.5 text-zinc-400">
            Ingest mode
            <select
              data-testid="ingest-mode-select"
              value={ingestMode}
              disabled={!telemetryConnected}
              onChange={(e) => {
                const mode = e.target.value as 'default' | 'custom';
                if (mode === 'custom') setOpenBuckets({});
                onIngestModeChange(mode);
              }}
              className="rounded border border-industrial-700 bg-industrial-950 px-2 py-1 text-zinc-200 disabled:opacity-40"
              title={
                telemetryConnected
                  ? undefined
                  : 'Run Check connection before changing ingest mode'
              }
            >
              <option value="default">Default (Enterprise Packs)</option>
              <option value="custom">Custom (Guided Discovery)</option>
            </select>
          </label>
          {ingestMode === 'custom' ? (
            <span className="rounded border border-amber-700/80 bg-amber-950/50 px-1.5 py-0.5 text-[10px] text-amber-300">
              Beta / Experimental
            </span>
          ) : null}
        </div>
      </div>

      {/* Legacy: Check connection before signals */}
      <div className="flex flex-wrap items-center gap-3 border-t border-industrial-800 pt-3">
        <button
          type="button"
          data-testid="telemetry-check-connection-btn"
          onClick={onCheckConnection}
          disabled={checking}
          className="rounded border border-cyan-800 bg-industrial-950 px-3 py-1.5 text-cyan-300 disabled:opacity-50"
        >
          {checking ? (
            <span className="inline-flex items-center gap-1">
              <RotateCcw className="w-3 h-3 animate-spin" /> Checking…
            </span>
          ) : (
            'Check connection'
          )}
        </button>
        {checkStatus ? (
          <span
            data-testid="telemetry-check-status"
            className={checkOk ? 'text-emerald-400' : 'text-amber-400'}
          >
            {checkStatus}
          </span>
        ) : (
          <span className="text-zinc-500" data-testid="telemetry-check-hint">
            Probe Prom/Loki from Lab Profile — required before Custom signals.
          </span>
        )}
      </div>

      {ingestMode === 'custom' && telemetryConnected ? (
        <div className="space-y-2" data-testid="guided-custom-panel">
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              data-testid="guided-rediscover-btn"
              onClick={onRediscover}
              disabled={discovering}
              className="rounded border border-industrial-700 px-2 py-1 text-zinc-300 disabled:opacity-50"
            >
              {discovering ? (
                <span className="inline-flex items-center gap-1">
                  <RotateCcw className="w-3 h-3 animate-spin" /> Discovering…
                </span>
              ) : (
                'Re-discover'
              )}
            </button>
            <button
              type="button"
              onClick={onSuggested}
              disabled={!catalog || discovering}
              className="rounded border border-industrial-700 px-2 py-1 text-zinc-300 disabled:opacity-40"
            >
              Suggested
            </button>
            <button
              type="button"
              onClick={onSelectAll}
              disabled={!catalog || discovering}
              className="rounded border border-industrial-700 px-2 py-1 text-zinc-300 disabled:opacity-40"
            >
              Select all
            </button>
            <button
              type="button"
              onClick={onDeselectAll}
              disabled={!catalog || discovering}
              className="rounded border border-industrial-700 px-2 py-1 text-zinc-300 disabled:opacity-40"
            >
              Deselect all
            </button>
            {discovering && !catalog ? (
              <span className="text-zinc-500" data-testid="guided-discovering-hint">
                Discovering live signals…
              </span>
            ) : catalog ? (
              <span className="text-zinc-500" data-testid="guided-catalog-summary">
                Discovered {catalog.query_count} candidates ({catalog.stack_summary || 'live'}) ·{' '}
                {catalog.suggested_count} suggested · selected {selectedIds.size}
              </span>
            ) : (
              <span className="text-zinc-500">
                Waiting for guided catalog after Check connection.
              </span>
            )}
          </div>

          {discoverError ? (
            <p className="text-rose-400" data-testid="guided-discover-error">
              {discoverError}
            </p>
          ) : null}

          {(catalog?.warnings || []).length > 0 ? (
            <p className="text-amber-400/90 text-[11px]">{catalog!.warnings.join(' · ')}</p>
          ) : null}

          {/* MODIFIED: distinguish live metric inventory from unverified query templates. */}
          {catalog ? (
            <p className="text-[11px] text-zinc-500">
              Metric names come from live discovery; query previews use generated templates and are not individually validated by Check connection.
            </p>
          ) : null}

          {catalog ? (
            <div className="rounded border border-industrial-800 overflow-hidden">
              <div className="grid grid-cols-[minmax(14rem,1.2fr)_minmax(0,2fr)] gap-2 bg-industrial-950 px-3 py-1.5 text-[10px] uppercase tracking-wider text-zinc-500 border-b border-industrial-800">
                <span>Signal</span>
                <span>Query preview</span>
              </div>
              {BUCKET_ORDER.map((bucket) => {
                const items = byBucket[bucket] || [];
                if (!items.length) return null;
                const open = Boolean(openBuckets[bucket]);
                return (
                  <div key={bucket} data-testid={`guided-bucket-${bucket}`}>
                    <button
                      type="button"
                      className="w-full flex items-center gap-2 px-3 py-1.5 text-left text-zinc-300 hover:bg-industrial-950 border-b border-industrial-800"
                      aria-expanded={open}
                      onClick={() =>
                        setOpenBuckets((prev) => ({ ...prev, [bucket]: !open }))
                      }
                    >
                      {open ? (
                        <ChevronDown className="w-3.5 h-3.5 text-zinc-500" />
                      ) : (
                        <ChevronRight className="w-3.5 h-3.5 text-zinc-500" />
                      )}
                      <span className="font-semibold">
                        {BUCKET_LABELS[bucket]} ({items.length})
                      </span>
                    </button>
                    {open
                      ? items.map((q) => (
                          <label
                            key={q.id}
                            className="grid grid-cols-[minmax(14rem,1.2fr)_minmax(0,2fr)] gap-2 px-3 py-1.5 border-b border-industrial-900 hover:bg-industrial-950/80 cursor-pointer"
                            title={q.query}
                          >
                            <span className="flex items-start gap-2 text-zinc-200">
                              <input
                                type="checkbox"
                                className="mt-0.5"
                                checked={selectedIds.has(q.id)}
                                onChange={() => onToggle(q.id)}
                                data-testid={`guided-signal-${q.id}`}
                              />
                              <span>
                                {q.metric}
                                {q.suggested ? (
                                  <span className="ml-1 text-amber-400">★ Suggested</span>
                                ) : null}
                              </span>
                            </span>
                            <span className="text-zinc-500 truncate">{previewQuery(q.query)}</span>
                          </label>
                        ))
                      : null}
                  </div>
                );
              })}
            </div>
          ) : null}
        </div>
      ) : (
        <p className="text-[11px] text-zinc-500" data-testid="ingest-default-hint">
          {!telemetryConnected
            ? 'Check connection to unlock ingest mode and Guided Discovery.'
            : 'Enterprise packs (telemetry_profile + extra_packs from Lab Profile / Settings ingest).'}
        </p>
      )}
    </div>
  );
};
