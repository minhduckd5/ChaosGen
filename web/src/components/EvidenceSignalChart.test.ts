import { describe, expect, it } from 'vitest';
import { formatValue } from './EvidenceSignalChart';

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
