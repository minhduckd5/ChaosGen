import React, { useMemo } from 'react';
import type { TimelinePoint } from '../lib/analyzeReview';

type Props = {
  points: TimelinePoint[];
  highlightCluster?: number | null;
  height?: number;
};

/** Lightweight SVG anomaly score timeline (legacy Evidence graph parity). */
export const AnomalyTimelineGraph: React.FC<Props> = ({
  points,
  highlightCluster = null,
  height = 180,
}) => {
  const width = 920;
  const pad = { l: 44, r: 12, t: 12, b: 28 };

  const layout = useMemo(() => {
    if (!points.length) return null;
    const times = points.map((p) => new Date(p.t).getTime());
    const scores = points.map((p) => p.score);
    const tMin = Math.min(...times);
    const tMax = Math.max(...times);
    const sMin = Math.min(...scores);
    const sMax = Math.max(...scores);
    const tSpan = Math.max(tMax - tMin, 1);
    const sSpan = Math.max(sMax - sMin, 1e-6);
    const innerW = width - pad.l - pad.r;
    const innerH = height - pad.t - pad.b;
    const xOf = (t: number) => pad.l + ((t - tMin) / tSpan) * innerW;
    const yOf = (s: number) => pad.t + innerH - ((s - sMin) / sSpan) * innerH;
    const line = points
      .map((p, i) => `${i === 0 ? 'M' : 'L'} ${xOf(new Date(p.t).getTime()).toFixed(1)} ${yOf(p.score).toFixed(1)}`)
      .join(' ');
    const anomalies = points.filter((p) => p.anomalous);
    return { line, anomalies, xOf, yOf, sMin, sMax, tMin, tMax };
  }, [points, height]);

  if (!points.length) {
    return (
      <div
        className="rounded border border-industrial-800 bg-industrial-950 px-3 py-8 text-center text-[11px] text-zinc-500 font-mono"
        data-testid="anomaly-timeline-empty"
      >
        No timeline points — feature windows empty or detector skipped.
      </div>
    );
  }

  if (!layout) return null;

  return (
    <div className="rounded border border-industrial-800 bg-industrial-950 overflow-x-auto" data-testid="anomaly-timeline-graph">
      <svg viewBox={`0 0 ${width} ${height}`} className="w-full min-w-[640px] h-auto" role="img" aria-label="Anomaly score timeline">
        <rect x={0} y={0} width={width} height={height} fill="transparent" />
        {/* grid */}
        {[0.25, 0.5, 0.75].map((f) => {
          const y = pad.t + (height - pad.t - pad.b) * (1 - f);
          return (
            <line
              key={f}
              x1={pad.l}
              x2={width - pad.r}
              y1={y}
              y2={y}
              stroke="#27272a"
              strokeWidth={1}
            />
          );
        })}
        <path d={layout.line} fill="none" stroke="#22d3ee" strokeWidth={1.5} />
        {layout.anomalies.map((p, i) => {
          const cx = layout.xOf(new Date(p.t).getTime());
          const cy = layout.yOf(p.score);
          const hi = highlightCluster != null && p.cluster === highlightCluster;
          return (
            <circle
              key={`${p.t}-${i}`}
              cx={cx}
              cy={cy}
              r={hi ? 4.5 : 3}
              fill={hi ? '#fbbf24' : '#f43f5e'}
              opacity={hi || highlightCluster == null ? 1 : 0.35}
            >
              <title>{`cluster=${p.cluster} score=${p.score.toFixed(3)} @ ${p.t}`}</title>
            </circle>
          );
        })}
        <text x={pad.l} y={height - 8} fill="#71717a" fontSize={10} fontFamily="ui-monospace, monospace">
          {new Date(layout.tMin).toISOString().slice(0, 16)}Z → {new Date(layout.tMax).toISOString().slice(0, 16)}Z
        </text>
        <text x={8} y={pad.t + 4} fill="#71717a" fontSize={10} fontFamily="ui-monospace, monospace">
          {layout.sMax.toFixed(2)}
        </text>
        <text x={8} y={height - pad.b} fill="#71717a" fontSize={10} fontFamily="ui-monospace, monospace">
          {layout.sMin.toFixed(2)}
        </text>
      </svg>
      <div className="px-3 py-1.5 text-[10px] text-zinc-500 font-mono border-t border-industrial-800 flex gap-4">
        <span>
          <span className="inline-block w-2 h-2 rounded-full bg-cyan-400 mr-1" /> score
        </span>
        <span>
          <span className="inline-block w-2 h-2 rounded-full bg-rose-500 mr-1" /> anomalous window
        </span>
        {highlightCluster != null ? (
          <span>
            <span className="inline-block w-2 h-2 rounded-full bg-amber-400 mr-1" /> cluster {highlightCluster}
          </span>
        ) : null}
      </div>
    </div>
  );
};
