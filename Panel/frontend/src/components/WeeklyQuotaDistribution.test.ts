import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { projectWeeklyQuota } from '../lib/cycle';
import { PoolChargeCard } from './QuotaCharge';
import { describe, expect, it } from 'vitest';
import type { WeeklyQuotaBreakdown, WeeklyQuotaBucketBreakdown } from '../types/api';
import { WeeklyQuotaDistribution, computeLiveBucketTiming, computeWeeklyBarLayout } from './WeeklyQuotaDistribution';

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

const nowMs = Date.parse('2026-12-01T10:00:00Z');
const gemini = makeBucket({
  bucket_id: 'gemini:weekly', family: 'gemini', label: 'Gemini', cycle_state: 'active',
  used_fraction: 0.0525, remaining_fraction: 0.9475, cycle_tokens: 105000,
  segments: [{ ...makeBucket().segments[0], tokens: 105000, share_of_used: 1, share_of_quota: 0.0525 }],
});
const idle = makeBucket({
  cycle_state: 'reset_idle', remaining_fraction: 1, used_fraction: 0, cycle_tokens: 0,
  cycle_api_cost_usd: 0, reset_time: null, segments: [],
  estimated_full_week_tokens: null, estimated_full_week_api_cost_usd: null,
  previous_cycle: {
    cycle_start: '2026-11-24T00:00:00Z', cycle_end: '2026-12-01T00:00:00Z',
    cycle_tokens: 1234, cycle_api_cost_usd: 3, used_fraction: 1, exhausted_at: '2026-11-30T12:00:00Z',
  },
});

function makeWeekly(...buckets: WeeklyQuotaBucketBreakdown[]): WeeklyQuotaBreakdown {
  return {
    has_weekly_quota: true, observed_at: null, observed_from_email: null, mismatch_warning: false,
    cycle_start: gemini.cycle_start, cycle_end: new Date(nowMs).toISOString(),
    cycle_total_tokens: buckets.reduce((n, b) => n + b.cycle_tokens, 0),
    cycle_api_cost_usd: buckets.reduce((n, b) => n + b.cycle_api_cost_usd, 0),
    overall_used_fraction: null, overall_remaining_fraction: null,
    estimated_full_week_tokens: buckets[0].estimated_full_week_tokens,
    estimated_full_week_api_cost_usd: buckets[0].estimated_full_week_api_cost_usd,
    is_partial_estimate: buckets.length > 1, low_confidence: buckets[0].low_confidence,
    weekly_subscription_cost: null, cost_currency: 'USD', effective_cost_per_million_tokens: null,
    buckets, five_hour_buckets: [], participants: [],
  };
}

function renderBuckets(...buckets: WeeklyQuotaBucketBreakdown[]) {
  const weeklyQuota = makeWeekly(...buckets);
  return renderToStaticMarkup(createElement(WeeklyQuotaDistribution, {
    weeklyQuota, liveQuota: null, monthlyCost: null, costCurrency: 'USD', compact: false, nowMs, participantCount: 2,
  }));
}

describe('weekly family cards', () => {
  it('keeps Gemini at 5.25% when Claude has just reset', () => {
    const html = renderBuckets(gemini, idle);
    const summary = html.split('周已用').pop()!;
    expect(summary).toMatch(/Gemini.*5.3%.*Claude\/GPT.*待消耗/s);
    expect(html).toContain('占整周 5.3%');
    expect(html).not.toContain('2.6%');
    expect(html).toContain('上期用完 · 实耗 1,234 Token · $3.00');
    expect(html.match(/border-dashed/g)).toHaveLength(1);
  });
});

describe('weekly display states', () => {
  it('uses locked actuals and keeps a full segmented bar at exhaustion', () => {
    const html = renderBuckets(makeBucket({
      cycle_state: 'exhausted', exhausted_at: '2026-12-01T00:00:00Z', used_fraction: 1, remaining_fraction: 0,
    }));
    expect(html).toContain('本期已用完 ·');
    expect(html).toContain('12/01 08:00 用完');
    expect(html).toContain('720,000 Token');
    expect(html).toContain('width:100%');
    expect(html).toContain('border-dashed');
    expect(html).not.toMatch(/≈|calculator|满周估/);
  });

  it('does not draw a fair share tick on reset or a track on calendar fallback', () => {
    expect(renderBuckets(idle)).not.toMatch(/border-dashed|满周估/);
    const calendar = renderBuckets(makeBucket({ cycle_state: 'calendar_week' }));
    expect(calendar).toContain('暂无实时周额度 · 按自然周一 00:00 起算');
    expect(calendar).not.toMatch(/border-dashed|占整周|满周估/);
  });

  it('uses a quiet sample hint and projects a stale snapshot', () => {
    const low = renderBuckets({ ...gemini, low_confidence: true });
    expect(low).toContain('已用不足 5%，满周估算波动较大');
    expect(low).not.toContain('样本&lt;5%');
    const stale = renderBuckets({ ...gemini, reset_time: new Date(nowMs).toISOString() });
    expect(stale).toContain('上期实耗 105,000 Token');
    expect(stale).toContain('剩 100% · 暂未消耗');
    expect(stale).not.toMatch(/border-dashed|满周估|占整周/);
  });
});

describe('pool projection', () => {
  it('removes only the just-closed family from totals and weekly estimates', () => {
    const expired = makeBucket({ cycle_state: 'active', reset_time: new Date(nowMs).toISOString() });
    const wk = makeWeekly(expired, gemini);
    wk.participants = [{
      user_id: 1, user_name: '小明', user_color: 'indigo', is_self: true,
      cycle_tokens: 645000, cycle_api_cost_usd: 9.45, share_of_used: 645 / 825,
      share_of_weekly_quota: null, estimated_weekly_aa_cost: 2,
      by_family: { gemini: { ...gemini.segments[0], api_cost_usd: 5.4 }, claude_gpt: expired.segments[0] },
    }];
    const projected = projectWeeklyQuota(wk, nowMs);
    expect(projected.cycle_total_tokens).toBe(105000);
    expect(projected.estimated_full_week_tokens).toBe(gemini.estimated_full_week_tokens);
    expect(projected.is_partial_estimate).toBe(true);
    expect(projected.participants[0]).toMatchObject({
      cycle_tokens: 105000, share_of_used: 1, estimated_weekly_aa_cost: null,
      by_family: { gemini: { share_of_quota: 0.0525 }, claude_gpt: { tokens: 0 } },
    });
    expect(wk.participants[0].by_family.claude_gpt.tokens).toBe(540000);
  });

  it('uses actuals on exhausted tanks and suppresses idle participant chips', () => {
    const tank = (weeklyQuota: WeeklyQuotaBreakdown) => renderToStaticMarkup(createElement(PoolChargeCard, {
      source: {
        id: 1, name: '家庭组', color: 'indigo', planType: 'ultra_20x', participantCount: 2,
        weeklyQuota, liveQuota: null, quotaWeekly: null, tokensWeek: 720000,
      },
      index: 0, nowMs, compact: true,
    }));
    const full = tank(makeWeekly(makeBucket({ cycle_state: 'exhausted', used_fraction: 1, remaining_fraction: 0 })));
    expect(full).toContain('本期额度已全部用完 · 实耗 720K Token · $5.40');
    expect(full).not.toMatch(/满周总估|≈|tank-low|calculator/);
    const reset = tank(makeWeekly(idle));
    expect(reset).toContain('额度已刷新，电量回满');
    expect(reset).not.toMatch(/border-dashed|本期参与成员/);
  });
});
