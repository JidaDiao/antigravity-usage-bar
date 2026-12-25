import { describe, expect, it } from 'vitest';
import { cycleResetSeconds, formatCycleDateShanghai } from './cycle';

describe('cycle helpers', () => {
  it('formats cycle timestamps in Shanghai time', () => {
    expect(formatCycleDateShanghai('2026-12-29T00:00:00Z')).toBe('12/29 08:00');
    expect(formatCycleDateShanghai(null)).toBeNull();
    expect(formatCycleDateShanghai('invalid')).toBeNull();
  });

  it('returns a non-negative countdown and handles missing timestamps', () => {
    const now = Date.parse('2026-12-25T00:00:00Z');
    expect(cycleResetSeconds('2026-12-25T01:00:00Z', now)).toBe(3600);
    expect(cycleResetSeconds('2026-12-24T23:00:00Z', now)).toBe(0);
    expect(cycleResetSeconds(undefined, now)).toBeNull();
  });
});
