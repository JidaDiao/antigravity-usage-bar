import type { CycleState, PreviousCycleSummary, WeeklyQuotaBreakdown, WeeklyQuotaBucketBreakdown } from '../types/api';
import { familyColorVar as modelColor, formatCurrency, formatExact, formatPercent, formatTokens } from './format';

export function formatCycleDateShanghai(value: string | null | undefined): string | null {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  return new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(date);
}

export function cycleResetSeconds(resetAt: string | null | undefined, nowMs: number): number | null {
  if (!resetAt) return null;
  const resetMs = Date.parse(resetAt);
  if (!Number.isFinite(resetMs)) return null;
  return Math.max(0, Math.ceil((resetMs - nowMs) / 1000));
}

export interface LiveBucketTiming {
  isExpired: boolean;
  resetInSeconds: number | null;
}

export function computeLiveBucketTiming(
  resetTime: string | null,
  fallbackExpired: boolean,
  fallbackSeconds: number | null,
  nowMs: number
): LiveBucketTiming {
  if (resetTime) {
    const resetMs = Date.parse(resetTime);
    if (!Number.isNaN(resetMs)) {
      if (resetMs <= nowMs) {
        return { isExpired: true, resetInSeconds: 0 };
      }
      return {
        isExpired: false,
        resetInSeconds: Math.max(0, Math.floor((resetMs - nowMs) / 1000)),
      };
    }
  }
  return {
    isExpired: fallbackExpired,
    resetInSeconds: fallbackSeconds,
  };
}

const families = ['gemini', 'claude_gpt', 'other'] as const;

export function familyKey(key: string) {
  return families.find((f) => f === key) ?? 'other';
}

export function familyLabel(key: string, compact = false) {
  switch (familyKey(key)) {
    case 'gemini': return 'Gemini';
    case 'claude_gpt': return compact ? 'Claude/GPT' : 'Claude / GPT';
    case 'other': return '其他';
  }
}

export function familyColorVar(key: string) {
  const family = familyKey(key);
  return modelColor(family === 'claude_gpt' ? 'claude' : family);
}

export function sortFamilies<T extends { family: string }>(items: readonly T[]) {
  return [...items].sort((a, b) => families.indexOf(familyKey(a.family)) - families.indexOf(familyKey(b.family)));
}

export function isMultiFamily(items?: readonly unknown[]) {
  return (items?.length ?? 0) >= 2;
}

export function formatPreviousCycle(prev: PreviousCycleSummary, compact: boolean) {
  const pct = formatPercent(prev.used_fraction);
  const usd = formatCurrency(prev.cycle_api_cost_usd, 'USD');
  const text = prev.cycle_tokens > 0
    ? `${prev.exhausted_at ? '上期用完 · ' : '上期'}实耗 ${formatTokens(prev.cycle_tokens, compact)} Token · ${usd}`
    : `上期用去 ${pct}`;
  const title = `上期 ${formatCycleDateShanghai(prev.cycle_start)} ~ ${formatCycleDateShanghai(prev.cycle_end)} · 用去 ${pct} · 实耗 ${formatExact(prev.cycle_tokens)} Token（≈ ${usd}）`;
  return { text, title };
}

export function resolveBucketCycleState(bucket: WeeklyQuotaBucketBreakdown, nowMs: number): CycleState {
  if (bucket.cycle_state === 'reset_idle' || bucket.cycle_state === 'calendar_week') return bucket.cycle_state;
  if (!bucket.cycle_state && bucket.cycle_source === 'calendar_week') return 'calendar_week';
  const reset = bucket.reset_time ?? bucket.cycle_reset_at ?? null;
  const timing = computeLiveBucketTiming(reset, !bucket.cycle_state && bucket.is_expired, bucket.reset_in_seconds, nowMs);
  if (timing.isExpired) return 'reset_idle';
  if (bucket.cycle_state) return bucket.cycle_state;
  if (!reset && bucket.remaining_fraction >= 0.9999) return 'reset_idle';
  return bucket.remaining_fraction === 0 ? 'exhausted' : 'active';
}

export function projectBucket(bucket: WeeklyQuotaBucketBreakdown, nowMs: number) {
  const cycle_state = resolveBucketCycleState(bucket, nowMs);
  const reset = bucket.reset_time ?? bucket.cycle_reset_at ?? null;
  if (cycle_state !== 'reset_idle') {
    return { ...bucket, cycle_state, reset_time: reset };
  }
  const expired = reset && Date.parse(reset) <= nowMs && bucket.cycle_state !== 'reset_idle';
  return {
    ...bucket, cycle_state, cycle_start: expired ? reset : bucket.cycle_start,
    is_exhausted: false, exhausted_at: null,
    reset_time: null, cycle_reset_at: null, reset_in_seconds: null,
    remaining_fraction: 1, used_fraction: 0, cycle_tokens: 0, cycle_api_cost_usd: 0, segments: [],
    estimated_full_week_tokens: null, estimated_full_week_api_cost_usd: null, low_confidence: false,
    previous_cycle: expired ? {
      cycle_start: bucket.cycle_start, cycle_end: reset, cycle_tokens: bucket.cycle_tokens,
      cycle_api_cost_usd: bucket.cycle_api_cost_usd, used_fraction: bucket.used_fraction,
      exhausted_at: bucket.exhausted_at ?? null,
    } : bucket.previous_cycle,
  };
}

// A local clock tick can close one family between responses. Remove only that
// family's contributions, preserving usage outside the reported quota buckets.
export function projectWeeklyQuota(wk: WeeklyQuotaBreakdown, nowMs: number) {
  const resolved = wk.buckets.map((b) => projectBucket(b, nowMs));
  const buckets = sortFamilies(resolved);
  const single = buckets.length === 1 ? buckets[0] : null;
  const multi = isMultiFamily(buckets);
  const projected = {
    ...wk, buckets,
    overall_used_fraction: multi ? null : single?.used_fraction ?? wk.overall_used_fraction,
    overall_remaining_fraction: multi ? null : single?.remaining_fraction ?? wk.overall_remaining_fraction,
  };
  const closed = wk.buckets.filter((b, index) => resolved[index].cycle_state === 'reset_idle'
    && (b.cycle_tokens > 0 || b.estimated_full_week_tokens != null || b.used_fraction > 0));
  if (!closed.length) return projected;

  const total = Math.max(0, wk.cycle_total_tokens - closed.reduce((n, b) => n + b.cycle_tokens, 0));
  const estimates = buckets.filter((b) => b.estimated_full_week_tokens != null);
  return {
    ...projected, cycle_total_tokens: total,
    cycle_api_cost_usd: Math.max(0, wk.cycle_api_cost_usd - closed.reduce((n, b) => n + b.cycle_api_cost_usd, 0)),
    estimated_full_week_tokens: estimates.length ? estimates.reduce((n, b) => n + (b.estimated_full_week_tokens ?? 0), 0) : null,
    estimated_full_week_api_cost_usd: estimates.length ? estimates.reduce((n, b) => n + (b.estimated_full_week_api_cost_usd ?? 0), 0) : null,
    is_partial_estimate: estimates.length > 0 && estimates.length < buckets.length,
    low_confidence: estimates.some((b) => b.low_confidence),
    effective_cost_per_million_tokens: null,
    participants: wk.participants.map((p) => {
      const by_family = { ...p.by_family };
      let tokens = p.cycle_tokens;
      let cost = p.cycle_api_cost_usd;
      for (const b of closed) {
        const stats = by_family[b.family] ?? b.segments.find((s) => s.user_id === p.user_id);
        tokens -= stats?.tokens ?? 0;
        cost -= stats?.api_cost_usd ?? 0;
        by_family[b.family] = { tokens: 0, api_cost_usd: 0, share_of_used: 0, share_of_quota: 0 };
      }
      return {
        ...p, by_family, cycle_tokens: Math.max(0, tokens), cycle_api_cost_usd: Math.max(0, cost),
        share_of_used: total ? Math.max(0, tokens) / total : 0,
        share_of_weekly_quota: single ? 0 : null, estimated_weekly_aa_cost: null,
      };
    }),
  };
}
