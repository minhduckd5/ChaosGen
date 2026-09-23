import React from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  TELEMETRY_OUTPUT_LOG_KEY,
  type OutputLogLine,
} from '../lib/telemetryOutputLog';

type Props = {
  collapsed?: boolean;
  onToggle?: () => void;
};

export const TelemetryOutputLog: React.FC<Props> = ({ collapsed = false, onToggle }) => {
  const queryClient = useQueryClient();
  const { data: lines = [] } = useQuery({
    queryKey: TELEMETRY_OUTPUT_LOG_KEY,
    queryFn: async (): Promise<OutputLogLine[]> =>
      queryClient.getQueryData<OutputLogLine[]>(TELEMETRY_OUTPUT_LOG_KEY) ?? [],
    staleTime: Infinity,
    gcTime: 60 * 60_000,
    initialData: () =>
      queryClient.getQueryData<OutputLogLine[]>(TELEMETRY_OUTPUT_LOG_KEY) ?? [],
  });

  const tone = (level: OutputLogLine['level']) => {
    if (level === 'ok') return 'text-emerald-400';
    if (level === 'warn') return 'text-amber-400';
    if (level === 'error') return 'text-rose-400';
    return 'text-zinc-400';
  };

  return (
    <div
      className="rounded-lg border border-industrial-800 bg-industrial-900 font-mono text-xs overflow-hidden"
      data-testid="telemetry-output-log"
    >
      <div className="flex items-center justify-between px-3 py-2 border-b border-industrial-800 bg-industrial-950">
        <span className="text-[10px] uppercase tracking-wider text-zinc-500 font-semibold">
          Output
        </span>
        <div className="flex items-center gap-2">
          <button
            type="button"
            className="text-zinc-500 hover:text-zinc-300"
            onClick={() => queryClient.setQueryData(TELEMETRY_OUTPUT_LOG_KEY, [])}
          >
            Clear
          </button>
          {onToggle ? (
            <button type="button" className="text-zinc-500 hover:text-zinc-300" onClick={onToggle}>
              {collapsed ? 'Expand' : 'Collapse'}
            </button>
          ) : null}
        </div>
      </div>
      {!collapsed ? (
        <div className="max-h-48 overflow-y-auto p-3 space-y-1 bg-industrial-950/80">
          {lines.length === 0 ? (
            <p className="text-zinc-600">No output yet. Check connection / Analyze to stream status.</p>
          ) : (
            lines.map((l) => (
              <div key={l.id} className={`${tone(l.level)}`}>
                <span className="text-zinc-600 mr-2">{l.ts}</span>
                {l.message}
              </div>
            ))
          )}
        </div>
      ) : null}
    </div>
  );
};
