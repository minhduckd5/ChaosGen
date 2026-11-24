import React, { useEffect, useMemo, useRef, useState } from 'react';
import type { TimelinePoint } from '../lib/analyzeReview';

type Props = {
  points: TimelinePoint[];
  highlightCluster?: number | null;
  initialInspectedTime?: string;
  height?: number;
};

/** Lightweight SVG anomaly score timeline (legacy Evidence graph parity). */
export const AnomalyTimelineGraph: React.FC<Props> = ({
  points,
  highlightCluster = null,
  initialInspectedTime,
  height = 230,
}) => {
  const [inspectedIndex, setInspectedIndex] = useState<number | null>(() => {
    const index = points.findIndex(point => point.t === initialInspectedTime);
    return index >= 0 ? index : null;
  });
  const viewport = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (initialInspectedTime) viewport.current?.focus();
  }, [initialInspectedTime]);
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
      .map((p, i) => `${i === 0 || p.breakBefore ? 'M' : 'L'} ${xOf(new Date(p.t).getTime()).toFixed(1)} ${yOf(p.score).toFixed(1)}`)
      .join(' ');
    const anomalies = points.filter((p) => p.anomalous);
    return { line, anomalies, xOf, yOf, sMin, sMax, tMin, tMax, times };
  }, [points, height]);

  if (!points.length) {
    return (
      <div
        className="rounded border border-industrial-800 bg-industrial-950 px-3 py-8 text-center text-[11px] text-zinc-500 font-mono"
        data-testid="anomaly-timeline-empty"
      >
        No timeline data was returned for this analysis.
      </div>
    );
  }

  if (!layout) return null;

  const inspected = inspectedIndex == null ? undefined : points[inspectedIndex];
  const inspectedX = inspected ? layout.xOf(new Date(inspected.t).getTime()) : 0;

  return (
    <div className="review-chart" data-testid="anomaly-timeline-graph">
      <div ref={viewport} className="review-chart-viewport" role="group" aria-label="Inspect timeline with the arrow keys" tabIndex={0}
        onBlur={() => setInspectedIndex(null)}
        onKeyDown={event => {
          if (event.key === 'Escape') {
            setInspectedIndex(null);
          } else if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
            event.preventDefault();
            const step = event.key === 'ArrowLeft' ? -1 : 1;
            setInspectedIndex(index => index == null ? 0 : Math.max(0, Math.min(points.length - 1, index + step)));
          }
        }}>
      <svg viewBox={`0 0 ${width} ${height}`} className="w-full min-w-[640px] h-auto" role="img" aria-label="Anomaly score timeline"
        onPointerLeave={() => setInspectedIndex(null)}
        onPointerMove={event => {
          const box = event.currentTarget.getBoundingClientRect();
          const x = (event.clientX - box.left) * width / box.width;
          if (x < pad.l || x > width - pad.r) {
            setInspectedIndex(null);
            return;
          }
          const nearest = layout.times.reduce((best, time, index) =>
            Math.abs(layout.xOf(time) - x) < Math.abs(layout.xOf(layout.times[best]) - x) ? index : best, 0);
          setInspectedIndex(nearest);
        }}>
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
              stroke="rgb(var(--c-industrial-700))"
              strokeWidth={1}
            />
          );
        })}
        <path d={layout.line} fill="none" stroke="rgb(var(--c-cyan-600))" strokeWidth={1.5} />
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
              fill={hi ? 'rgb(var(--c-amber-600))' : 'rgb(var(--c-rose-600))'}
              opacity={hi || highlightCluster == null ? 1 : 0.35}
            >
              <title>{`${p.cluster < 0 ? 'Ungrouped flag' : `Group ${p.cluster + 1}`}, score ${p.score.toFixed(3)}, ${p.t}`}</title>
            </circle>
          );
        })}
        {inspected && <g aria-hidden="true" pointerEvents="none">
          <line x1={inspectedX} x2={inspectedX} y1={pad.t} y2={height - pad.b}
            stroke="rgb(var(--c-zinc-500))" strokeDasharray="4 4" />
          <circle cx={inspectedX} cy={layout.yOf(inspected.score)} r={5}
            fill="rgb(var(--c-industrial-900))" stroke="rgb(var(--c-cyan-600))" strokeWidth={2} />
        </g>}
        <text x={pad.l} y={height - 8} fill="rgb(var(--c-zinc-500))" fontSize={10} fontFamily="ui-monospace, monospace">
          {new Date(layout.tMin).toISOString().slice(0, 16)}Z → {new Date(layout.tMax).toISOString().slice(0, 16)}Z
        </text>
        <text x={8} y={pad.t + 4} fill="rgb(var(--c-zinc-500))" fontSize={10} fontFamily="ui-monospace, monospace">
          {layout.sMax.toFixed(2)}
        </text>
        <text x={8} y={height - pad.b} fill="rgb(var(--c-zinc-500))" fontSize={10} fontFamily="ui-monospace, monospace">
          {layout.sMin.toFixed(2)}
        </text>
      </svg>
      </div>
      <div className="review-chart-footer">
        <div className="review-chart-legend">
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
        <div className="review-chart-reading">
          {inspected ? <>
            <strong>Score {inspected.score.toFixed(3)}</strong>
            <time dateTime={inspected.t}>{new Date(inspected.t).toISOString().slice(0, 16).replace('T', ' ')} UTC</time>
            {inspected.anomalous && <span>{inspected.cluster < 0 ? 'Ungrouped flag' : `Flag · Group ${inspected.cluster + 1}`}</span>}
          </> : <span>Hover or use ← → to inspect scores</span>}
        </div>
      </div>
    </div>
  );
};
