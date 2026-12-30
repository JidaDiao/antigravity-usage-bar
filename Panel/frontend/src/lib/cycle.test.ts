import { describe, expect, it } from 'vitest';
import {
  cycleResetSeconds, formatCycleDateShanghai, familyColorVar, familyLabel,
  formatPreviousCycle, isMultiFamily, projectBucket, resolveBucketCycleState, sortFamilies,
} from './cycle';
import type { WeeklyQuotaBucketBreakdown } from '../types/api';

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

const now = Date.parse('2026-12-01T00:00:00Z');
const bucket: WeeklyQuotaBucketBreakdown = {
  bucket_id: 'gemini:weekly', family: 'gemini', label: 'Gemini', cycle_start: '2026-11-24T00:00:00Z',
  reset_time: '2026-12-01T00:00:00Z', is_expired: false, reset_in_seconds: 10,
  used_fraction: 0.4, remaining_fraction: 0.6, cycle_tokens: 2000, cycle_api_cost_usd: 1.5,
  estimated_full_week_tokens: 5000, estimated_full_week_api_cost_usd: 3.75,
  low_confidence: false, unattributed_used_fraction: 0, segments: [],
};

describe('bucket clocks', () => {
  it('derives legacy states in order and respects explicit states', () => {
    const state = (fields: Partial<WeeklyQuotaBucketBreakdown>) => resolveBucketCycleState({ ...bucket, ...fields }, now - 1);
    expect(state({})).toBe('active');
    expect(state({ remaining_fraction: 0 })).toBe('exhausted');
    expect(state({ remaining_fraction: 0.9999, reset_time: null })).toBe('reset_idle');
    expect(state({ reset_time: null, is_expired: true, remaining_fraction: 0 })).toBe('reset_idle');
    expect(state({ cycle_source: 'calendar_week', remaining_fraction: 0 })).toBe('calendar_week');
    expect(state({ cycle_state: 'active', reset_time: null, remaining_fraction: 1 })).toBe('active');
    expect(state({ cycle_state: 'exhausted', cycle_source: 'calendar_week' })).toBe('exhausted');
  });

  it('projects exhausted usage to idle at and after the reset boundary', () => {
    const exhausted = {
      ...bucket, cycle_state: 'exhausted' as const, remaining_fraction: 0, used_fraction: 1,
      is_exhausted: true, exhausted_at: '2026-11-30T12:00:00Z',
    };
    expect(resolveBucketCycleState(exhausted, now - 1)).toBe('exhausted');
    expect(resolveBucketCycleState(exhausted, now)).toBe('reset_idle');
    expect(projectBucket(exhausted, now + 1)).toMatchObject({
      cycle_state: 'reset_idle', cycle_tokens: 0, remaining_fraction: 1, is_exhausted: false, exhausted_at: null,
      previous_cycle: { cycle_tokens: 2000, exhausted_at: exhausted.exhausted_at },
    });
  });

  it('moves active usage to the previous statement exactly at reset', () => {
    const active = { ...bucket, cycle_state: 'active' as const };
    expect(resolveBucketCycleState(active, now - 1)).toBe('active');
    expect(resolveBucketCycleState(bucket, now)).toBe('reset_idle');
    const projected = projectBucket(active, now);
    expect(projected).toMatchObject({
      cycle_state: 'reset_idle', cycle_start: bucket.reset_time, reset_time: null, cycle_tokens: 0,
      used_fraction: 0, remaining_fraction: 1, estimated_full_week_tokens: null,
      previous_cycle: { cycle_end: bucket.reset_time, cycle_tokens: 2000 },
    });
    expect(projectBucket(projected, now + 1)).toEqual(projected);
    expect(active.cycle_tokens).toBe(2000);
  });

  it('formats closed usage, exhaustion, exact tooltip and missing logs', () => {
    const prev = projectBucket(bucket, now).previous_cycle!;
    expect(formatPreviousCycle(prev, false)).toEqual({
      text: '上期实耗 2,000 Token · $1.50',
      title: '上期 11/24 08:00 ~ 12/01 08:00 · 用去 40.0% · 实耗 2,000 Token（≈ $1.50）',
    });
    expect(formatPreviousCycle({ ...prev, exhausted_at: prev.cycle_end }, true).text).toBe('上期用完 · 实耗 2K Token · $1.50');
    expect(formatPreviousCycle({ ...prev, cycle_tokens: 0 }, true).text).toBe('上期用去 40.0%');
  });

  it('uses family count and the same order and colors on each surface', () => {
    const items = [{ family: 'other' }, { family: 'claude_gpt' }, { family: 'gemini' }];
    expect(isMultiFamily(undefined)).toBe(false);
    expect(isMultiFamily([bucket])).toBe(false);
    expect(isMultiFamily(items.slice(1))).toBe(true);
    expect(sortFamilies(items).map((b) => familyLabel(b.family, true))).toEqual(['Gemini', 'Claude/GPT', '其他']);
    expect(items[0].family).toBe('other');
    expect(familyColorVar('claude_gpt')).toBe('var(--fam-claude)');
  });
});
