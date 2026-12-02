import { describe, expect, it } from 'vitest';
import type { WeeklyQuotaBucketBreakdown } from '../types/api';
import { computeLiveBucketTiming, computeWeeklyBarLayout } from './WeeklyQuotaDistribution';

function makeBucket(overrides: Partial<WeeklyQuotaBucketBreakdown> = {}): WeeklyQuotaBucketBreakdown {
  return {
    bucket_id: 'claude_gpt:weekly',
    label: 'Claude and GPT models',
    family: 'claude_gpt',
    remaining_fraction: 0.64,
    used_fraction: 0.36,
    reset_time: '2026-12-05T20:00:00Z',
    is_expired: false,
    reset_in_seconds: 300_000,
    cycle_start: '2026-11-28T20:00:00Z',
    cycle_tokens: 720_000,
    cycle_api_cost_usd: 5.4,
    estimated_full_week_tokens: 2_000_000,
    estimated_full_week_api_cost_usd: 15.0,
    low_confidence: false,
    unattributed_used_fraction: 0,
    segments: [
      {
        user_id: 1,
        user_name: '小明',
        user_color: 'indigo',
        is_self: true,
        tokens: 540_000,
        api_cost_usd: 4.05,
        share_of_used: 0.75,
        share_of_quota: 0.27,
      },
      {
        user_id: 2,
        user_name: '小红',
        user_color: 'coral',
        is_self: false,
        tokens: 180_000,
        api_cost_usd: 1.35,
        share_of_used: 0.25,
        share_of_quota: 0.09,
      },
    ],
    ...overrides,
  };
}

describe('computeWeeklyBarLayout', () => {
  it('bounds colored wrapper strictly to scraped used_fraction and splits inner segments by share_of_used', () => {
    const layout = computeWeeklyBarLayout(makeBucket(), false);
    expect(layout.usedWidthPct).toBeCloseTo(36, 5);
    expect(layout.remainingPct).toBeCloseTo(64, 5);
    expect(layout.unattributed).toBe(false);
    expect(layout.segments).toHaveLength(2);
    expect(layout.segments[0].widthPctInsideUsed).toBeCloseTo(75, 5);
    expect(layout.segments[1].widthPctInsideUsed).toBeCloseTo(25, 5);
    // Sum of inner widths equals 100% of the colored 36% wrapper (never inflates past 36%!)
    const innerSum = layout.segments.reduce((acc, s) => acc + s.widthPctInsideUsed, 0);
    expect(innerSum).toBeCloseTo(100, 5);
  });

  it('marks unattributed when scraped used_fraction > 0 but no logged family segments exist', () => {
    const layout = computeWeeklyBarLayout(
      makeBucket({ segments: [], cycle_tokens: 0, unattributed_used_fraction: 0.36 }),
      false
    );
    expect(layout.usedWidthPct).toBeCloseTo(36, 5);
    expect(layout.remainingPct).toBeCloseTo(64, 5);
    expect(layout.unattributed).toBe(true);
    expect(layout.segments).toHaveLength(0);
  });

  it('collapses used bar to 0% when weekly window has expired', () => {
    const layout = computeWeeklyBarLayout(makeBucket(), true);
    expect(layout.usedWidthPct).toBe(0);
    expect(layout.remainingPct).toBe(100);
    expect(layout.segments).toHaveLength(0);
  });

  it('computes live reset countdown and expired state from reset_time and nowMs', () => {
    const nowMs = Date.parse('2026-12-01T10:00:00Z');
    const active = computeLiveBucketTiming('2026-12-01T12:30:00Z', false, 10, nowMs);
    expect(active.isExpired).toBe(false);
    expect(active.resetInSeconds).toBe(2.5 * 3600);

    const expired = computeLiveBucketTiming('2026-12-01T09:59:00Z', false, 10, nowMs);
    expect(expired.isExpired).toBe(true);
    expect(expired.resetInSeconds).toBe(0);
  });
});
