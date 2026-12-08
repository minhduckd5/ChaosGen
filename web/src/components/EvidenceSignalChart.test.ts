import { describe, expect, it } from 'vitest';
import { formatValue } from './EvidenceSignalChart';
import { changeText } from './EvidenceResults';

describe('changeText', () => {
  it('gives a throttled share change in percentage points', () => {
    expect(changeText({ unit: 'share', minimum: { value: 0.641 }, peak: { value: 0.75 },
      baseline_comparison: { p05: 0, p95: 0 } })).toBe('+75 points');
  });

  it('keeps the relative change for other units', () => {
    expect(changeText({ unit: 'cores', minimum: { value: 0.005 }, peak: { value: 0.012 },
      baseline_comparison: { p05: 0.005, p95: 0.008 } })).toBe('+0.004 cores (+50%)');
  });
});

describe('formatValue', () => {
  it('shows a throttled share as a percentage', () => {
    expect(formatValue(0.692, 'share')).toBe('69.2 %');
    expect(formatValue(0, 'share')).toBe('0 %');
  });

  it('keeps binary byte scaling and plain units', () => {
    expect(formatValue(2048, 'bytes')).toBe('2 KiB');
    expect(formatValue(0.006, 'cores')).toBe('0.006 cores');
  });
});
