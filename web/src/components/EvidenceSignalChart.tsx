import { useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { SignalSeries } from '../lib/analyzeEvidence';

const BINARY = ['B', 'KiB', 'MiB', 'GiB', 'TiB'];

function scaleFor(magnitude: number, unit: string): { factor: number; suffix: string } {
  if (unit === 'bytes' || unit === 'bytes/second') {
    let index = 0;
    while (magnitude >= 1024 ** (index + 1) && index < BINARY.length - 1) index += 1;
    return { factor: 1024 ** index, suffix: BINARY[index] + (unit === 'bytes/second' ? '/s' : '') };
  }
  if (unit === 'share') return { factor: 0.01, suffix: '%' };
  return { factor: 1, suffix: unit };
}

function trim(value: number): string {
  const digits = Math.abs(value) >= 100 ? 0 : Math.abs(value) >= 10 ? 1 : Math.abs(value) >= 1 ? 2 : 3;
  return String(Number(value.toFixed(digits)));
}

export function formatValue(value: number, unit: string): string {
  const { factor, suffix } = scaleFor(Math.abs(value), unit);
  return `${trim(value / factor)} ${suffix}`;
}

function niceTicks(low: number, high: number, count = 4): number[] {
  const raw = (high - low) / count || Math.abs(high) / 10 || 1;
  const magnitude = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map(m => m * magnitude).find(s => s >= raw) ?? raw;
  const ticks: number[] = [];
  for (let tick = Math.floor(low / step) * step; tick <= Math.ceil(high / step) * step + step / 2; tick += step) {
    ticks.push(Number(tick.toPrecision(12)));
  }
  return ticks;
}

const TIME_STEPS = [5, 10, 15, 30, 60, 120, 180, 360, 720, 1440, 2880];

function timeTicks(start: number, end: number, most: number): number[] {
  const minutes = (end - start) / 60;
  const step = (TIME_STEPS.find(s => minutes / s <= most) ?? 2880) * 60;
  const ticks: number[] = [];
  for (let tick = Math.ceil(start / step) * step; tick <= end; tick += step) ticks.push(tick);
  return ticks;
}

function timeLabel(epoch: number, spanSeconds: number): string {
  const iso = new Date(epoch * 1000).toISOString();
  return spanSeconds > 86400 ? `${iso.slice(5, 10)} ${iso.slice(11, 16)}` : iso.slice(11, 16);
}

type Props = {
  signalLabel: string;
  unit: string;
  series: SignalSeries;
  start: number;
  end: number;
  p05?: number;
  p95?: number;
  threshold?: number | null;
};

const HEIGHT = 200;
const PAD = { l: 72, r: 16, t: 14, b: 26 };

// Draw at the container's own width so 11px text stays 11px instead of scaling with the viewBox.
function useWidth(fallback: number) {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(fallback);
  useLayoutEffect(() => {
    const element = ref.current;
    if (!element || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(300, Math.round(entry.contentRect.width))));
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  return [ref, width] as const;
}

export function EvidenceSignalChart({ signalLabel, unit, series, start, end, p05, p95, threshold }: Props) {
  const [inspected, setInspected] = useState<number | null>(null);
  // From zero by default, so a small step is not drawn as a cliff; zoom fits the axis to the data.
  const [zoomed, setZoomed] = useState(false);
  const [viewport, WIDTH] = useWidth(720);
  const layout = useMemo(() => {
    const values = series.points.map(([, value]) => value).filter((value): value is number => value !== null);
    if (!values.length) return null;
    let low = Math.min(...values, p05 ?? Infinity);
    let high = Math.max(...values, p95 ?? -Infinity);
    // A threshold far above the data would flatten the line; it is then named instead of drawn.
    const drawThreshold = threshold != null && threshold <= high + 2 * Math.max(high - low, Math.abs(high) * 0.1);
    if (drawThreshold) high = Math.max(high, threshold);
    const pad = (high - low) * 0.08 || Math.abs(high) * 0.1 || 1;
    low = zoomed ? Math.max(0, low - pad) : Math.min(0, low);
    high += pad;
    const { factor, suffix } = scaleFor(Math.max(Math.abs(low), Math.abs(high)), unit);
    const ticks = niceTicks(low / factor, high / factor).map(tick => tick * factor);
    const yLow = ticks[0];
    const yHigh = ticks[ticks.length - 1];
    const innerW = WIDTH - PAD.l - PAD.r;
    const innerH = HEIGHT - PAD.t - PAD.b;
    const xOf = (epoch: number) => PAD.l + ((epoch - start) / Math.max(end - start, 1)) * innerW;
    const yOf = (value: number) => PAD.t + innerH - ((value - yLow) / Math.max(yHigh - yLow, 1e-12)) * innerH;
    let path = '';
    let pen = false;
    for (const [epoch, value] of series.points) {
      if (value === null) { pen = false; continue; }
      path += `${pen ? 'L' : 'M'}${xOf(epoch).toFixed(1)} ${yOf(value).toFixed(1)}`;
      pen = true;
    }
    const bucket = series.bucket_minutes * 60;
    const flagged = threshold == null ? [] : series.points.filter(([, value]) => value !== null && value > threshold);
    return { path, ticks, factor, suffix, xOf, yOf, bucket, flagged, drawThreshold };
  }, [series, start, end, p05, p95, threshold, unit, WIDTH, zoomed]);

  if (!layout) {
    return <div ref={viewport} className="evidence-chart-empty">{signalLabel} has no usable samples in this window.</div>;
  }

  const point = inspected === null ? undefined : series.points[inspected];
  const span = end - start;
  const plotBottom = HEIGHT - PAD.b;
  const pick = (clientX: number, box: DOMRect) => {
    const x = (clientX - box.left) * WIDTH / box.width;
    const epoch = start + ((x - PAD.l) / (WIDTH - PAD.l - PAD.r)) * span;
    let best = 0;
    series.points.forEach(([time], index) => {
      if (Math.abs(time - epoch) < Math.abs(series.points[best][0] - epoch)) best = index;
    });
    setInspected(best);
  };

  return <figure className="evidence-chart">
    <div ref={viewport} className="evidence-chart-viewport" tabIndex={0} role="group"
      aria-label={`${signalLabel} over the observation window. Use the arrow keys to read values.`}
      onBlur={() => setInspected(null)}
      onKeyDown={event => {
        if (event.key === 'Escape') setInspected(null);
        if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
        event.preventDefault();
        const step = event.key === 'ArrowLeft' ? -1 : 1;
        setInspected(index => index === null ? 0 : Math.max(0, Math.min(series.points.length - 1, index + step)));
      }}>
      <svg viewBox={`0 0 ${WIDTH} ${HEIGHT}`} width={WIDTH} height={HEIGHT} role="img" aria-label={`${signalLabel} timeline`}
        onPointerMove={event => pick(event.clientX, event.currentTarget.getBoundingClientRect())}
        onPointerLeave={() => setInspected(null)}>
        {layout.ticks.map(tick => <g key={tick}>
          <line className="evidence-chart-grid" x1={PAD.l} x2={WIDTH - PAD.r} y1={layout.yOf(tick)} y2={layout.yOf(tick)} />
          <text className="evidence-chart-tick" x={PAD.l - 8} y={layout.yOf(tick) + 4} textAnchor="end">
            {trim(tick / layout.factor)} {layout.suffix}
          </text>
        </g>)}
        {p05 !== undefined && p95 !== undefined && <rect className="evidence-chart-band"
          x={PAD.l} width={WIDTH - PAD.l - PAD.r} y={layout.yOf(p95)} height={Math.max(1, layout.yOf(p05) - layout.yOf(p95))} />}
        {layout.flagged.map(([epoch]) => <rect key={epoch} className="evidence-chart-flag"
          x={layout.xOf(epoch - layout.bucket)} width={Math.max(2, layout.xOf(epoch) - layout.xOf(epoch - layout.bucket))}
          y={PAD.t} height={plotBottom - PAD.t} />)}
        {layout.drawThreshold && threshold != null && <g>
          <line className="evidence-chart-threshold" x1={PAD.l} x2={WIDTH - PAD.r} y1={layout.yOf(threshold)} y2={layout.yOf(threshold)} />
          <text className="evidence-chart-tick" x={WIDTH - PAD.r - 4} y={layout.yOf(threshold) - 5} textAnchor="end">Threshold</text>
        </g>}
        <line className="evidence-chart-baseline" x1={PAD.l} x2={WIDTH - PAD.r} y1={plotBottom} y2={plotBottom} />
        <path className="evidence-chart-line" d={layout.path} />
        {timeTicks(start, end, Math.max(2, Math.floor((WIDTH - PAD.l) / 110))).map(tick => <text key={tick} className="evidence-chart-tick" x={layout.xOf(tick)} y={HEIGHT - 8}
          textAnchor={layout.xOf(tick) < PAD.l + 24 ? 'start' : layout.xOf(tick) > WIDTH - PAD.r - 24 ? 'end' : 'middle'}>
          {timeLabel(tick, span)}
        </text>)}
        {point && <g aria-hidden="true" pointerEvents="none">
          <line className="evidence-chart-cursor" x1={layout.xOf(point[0])} x2={layout.xOf(point[0])} y1={PAD.t} y2={plotBottom} />
          {point[1] !== null && <circle className="evidence-chart-dot" cx={layout.xOf(point[0])} cy={layout.yOf(point[1])} r={4} />}
        </g>}
      </svg>
    </div>
    <figcaption className="evidence-chart-footer">
      <span className="evidence-chart-legend">
        <span><i className="swatch-line" />{signalLabel}</span>
        {p05 !== undefined && p95 !== undefined && <span><i className="swatch-band" />Normal range (p05 to p95)</span>}
        {layout.drawThreshold && <span><i className="swatch-threshold" />Threshold</span>}
        {layout.flagged.length > 0 && <span><i className="swatch-flag" />Above the threshold</span>}
        <button type="button" className="evidence-chart-zoom" aria-pressed={zoomed} onClick={() => setZoomed(value => !value)}>
          {zoomed ? 'Axis from zero' : 'Zoom to data'}</button>
      </span>
      <span className="evidence-chart-reading" aria-live="polite">
        {point ? <>
          <strong>{point[1] === null ? 'No sample' : formatValue(point[1], unit)}</strong>
          {' at '}<time dateTime={new Date(point[0] * 1000).toISOString()}>{timeLabel(point[0], span)} UTC</time>
          {series.bucket_minutes > 1 && point[1] !== null && `, highest of ${series.bucket_minutes} min`}
        </> : !layout.drawThreshold && threshold != null
          ? `Threshold ${formatValue(threshold, unit)} is above this scale.`
          : series.bucket_minutes > 1 ? `Each point is the highest of ${series.bucket_minutes} minutes.` : null}
      </span>
    </figcaption>
  </figure>;
}
