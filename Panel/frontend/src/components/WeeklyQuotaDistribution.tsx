import { useState } from 'react';
import {
  Calculator,
  ChevronDown,
  ChevronRight,
  Clock,
  ShieldAlert,
  TrendingUp,
} from 'lucide-react';
import type {
  CostCurrency,
  FiveHourQuotaBucket,
  LiveQuotaSnapshot,
  WeeklyQuotaBreakdown,
  WeeklyQuotaBucketBreakdown,
} from '../types/api';
import {
  formatCountdown,
  formatCurrency,
  formatExact,
  formatPercent,
  formatTokens,
  memberColorVar,
  relativeTime,
} from '../lib/format';
import { computeFairShareReference, formatQuotaPercent } from '../lib/quota';
import { groupLiveQuotaBuckets } from './LiveQuotaPanel';
import { FairShareTick } from './ui/FairShareTick';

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

export interface WeeklyBarLayout {
  usedWidthPct: number;
  remainingPct: number;
  segments: Array<{
    key: string;
    userId: number | null;
    userName: string;
    userColor: string;
    isSelf: boolean;
    widthPctInsideUsed: number;
    shareOfUsed: number;
    shareOfQuota: number;
    tokens: number;
    apiCostUsd: number;
  }>;
  unattributed: boolean;
}

/**
 * Pure layout calculator for a scraped Weekly Quota bar:
 * - Outer track = 100% of weekly quota.
 * - Colored wrapper width = exact scraped `used_fraction * 100%` (0 when expired).
 * - Inside the colored wrapper, each user occupies `share_of_used * 100%`, so the
 *   colored segments sum strictly to `used_fraction` and never overstate consumption.
 */
export function computeWeeklyBarLayout(
  bucket: WeeklyQuotaBucketBreakdown,
  isExpired: boolean
): WeeklyBarLayout {
  if (isExpired) {
    return { usedWidthPct: 0, remainingPct: 100, segments: [], unattributed: false };
  }
  const usedFrac = Math.max(0, Math.min(1, bucket.used_fraction));
  const usedWidthPct = usedFrac * 100;
  const remainingPct = Math.max(0, 100 - usedWidthPct);

  if (usedFrac <= 0) {
    return { usedWidthPct: 0, remainingPct: 100, segments: [], unattributed: false };
  }

  if (bucket.segments.length === 0) {
    return {
      usedWidthPct,
      remainingPct,
      segments: [],
      unattributed: true,
    };
  }

  const segments = bucket.segments
    .filter((seg) => seg.tokens > 0 && seg.share_of_used > 0)
    .map((seg) => ({
      key: seg.user_id !== null ? String(seg.user_id) : 'unassigned',
      userId: seg.user_id,
      userName: seg.user_name,
      userColor: seg.user_color,
      isSelf: seg.is_self,
      widthPctInsideUsed: Math.max(0, Math.min(100, seg.share_of_used * 100)),
      shareOfUsed: seg.share_of_used,
      shareOfQuota: seg.share_of_quota,
      tokens: seg.tokens,
      apiCostUsd: seg.api_cost_usd,
    }));

  return {
    usedWidthPct,
    remainingPct,
    segments,
    unattributed: segments.length === 0,
  };
}

interface WeeklyQuotaDistributionProps {
  weeklyQuota: WeeklyQuotaBreakdown;
  liveQuota: LiveQuotaSnapshot | null;
  monthlyCost: number | null;
  costCurrency: CostCurrency;
  compact: boolean;
  nowMs: number;
  participantCount?: number;
  showSourceEmail?: boolean;
  onSelectUser?: (userId: number) => void;
}

export function WeeklyQuotaDistribution({
  weeklyQuota,
  liveQuota,
  monthlyCost,
  costCurrency,
  compact,
  nowMs,
  participantCount,
  showSourceEmail = false,
  onSelectUser,
}: WeeklyQuotaDistributionProps) {
  const [show5h, setShow5h] = useState(false);
  const fairShare = computeFairShareReference(
    Math.max(participantCount ?? 0, weeklyQuota.participants.length)
  );

  // Consolidate 5h buckets (handles legacy 7-row snapshots cleanly when expanded)
  const fiveHourDisplayBuckets: Array<{
    key: string;
    label: string;
    remainingFraction: number;
    resetTime: string | null;
    isExpired: boolean;
    resetInSeconds: number | null;
  }> = (() => {
    if (liveQuota && liveQuota.buckets.length > 0) {
      const grouped = groupLiveQuotaBuckets(liveQuota, nowMs);
      const out: Array<{
        key: string;
        label: string;
        remainingFraction: number;
        resetTime: string | null;
        isExpired: boolean;
        resetInSeconds: number | null;
      }> = [];
      for (const g of grouped.groups) {
        for (const b of g.buckets) {
          if (b.window === '5h') {
            out.push({
              key: `${g.groupLabel}-${b.bucketId}`,
              label: g.groupLabel,
              remainingFraction: b.remainingFraction,
              resetTime: b.resetTime,
              isExpired: b.isExpired,
              resetInSeconds: b.resetInSeconds,
            });
          }
        }
      }
      if (out.length > 0) return out;
    }
    return weeklyQuota.five_hour_buckets.map((b: FiveHourQuotaBucket) => {
      const timing = computeLiveBucketTiming(b.reset_time, b.is_expired, b.reset_in_seconds, nowMs);
      return {
        key: `${b.label}-${b.bucket_id}`,
        label: b.label,
        remainingFraction: b.remaining_fraction,
        resetTime: b.reset_time,
        isExpired: timing.isExpired,
        resetInSeconds: timing.resetInSeconds,
      };
    });
  })();

  const hasMonthlyCost = monthlyCost !== null && monthlyCost > 0;

  if (!weeklyQuota.has_weekly_quota && fiveHourDisplayBuckets.length === 0) {
    return null;
  }

  return (
    <div className="space-y-3.5">
      {weeklyQuota.has_weekly_quota && (
        <>
          {/* Header row */}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5 text-[12.5px] font-semibold text-[var(--secondary)]">
              <TrendingUp className="w-3.5 h-3.5 text-[var(--accent)]" />
              <span>本期周额度</span>
              {fairShare && (
                <span className="text-[11px] font-normal text-[var(--faint)]">
                  · {fairShare.participantCount} 人同拼 · 虚线为人均参考 {fairShare.pctText}
                </span>
              )}
            </div>
            {weeklyQuota.observed_at && (
              <span className="text-[11px] text-[var(--faint)] tabular-nums">
                {showSourceEmail && weeklyQuota.observed_from_email
                  ? `${weeklyQuota.observed_from_email} · `
                  : ''}
                {relativeTime(weeklyQuota.observed_at, nowMs)}
              </span>
            )}
          </div>

          {weeklyQuota.mismatch_warning && (
            <div className="flex items-center gap-1.5 text-[12px] text-[var(--amber)] bg-[var(--amber-soft)] rounded-lg px-3 py-2">
              <ShieldAlert className="w-3.5 h-3.5 shrink-0" />
              池内账号周剩余比例差异较大，请核对归池设置
            </div>
          )}
          {/* Per-Family Weekly Quota Bars */}
          <div className="space-y-3">
            {weeklyQuota.buckets.map((bucket) => {
              const timing = computeLiveBucketTiming(
                bucket.reset_time,
                bucket.is_expired,
                bucket.reset_in_seconds,
                nowMs
              );
              const layout = computeWeeklyBarLayout(bucket, timing.isExpired);
              const isTinyUsed = !timing.isExpired && layout.usedWidthPct > 0 && layout.usedWidthPct < 1;
              const usedPctInt = Math.round(layout.usedWidthPct);
              const remPctInt = Math.max(0, 100 - usedPctInt);
              const usedPctLabel = isTinyUsed ? '<1%' : `${usedPctInt}%`;
              const remPctLabel = isTinyUsed ? '>99%' : `${remPctInt}%`;
              const usedTone = timing.isExpired
                ? 'text-[var(--faint)]'
                : usedPctInt >= 80
                ? 'text-[var(--red)]'
                : usedPctInt >= 50
                ? 'text-[var(--amber)]'
                : 'text-[var(--fg)]';

              return (
                <div
                  key={`${bucket.bucket_id}-${bucket.label}`}
                  className="rounded-[14px] bg-[var(--bg-tint)] p-3.5 space-y-2.5"
                >
                  {/* Bucket title + Used/Remaining % + Reset countdown */}
                  <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] tabular-nums">
                    <span className="font-semibold text-[var(--fg)]">{bucket.label}</span>
                    <div className="flex items-center gap-1.5 text-[12px]">
                      {timing.isExpired ? (
                        <span className="text-[var(--faint)]">已重置</span>
                      ) : (
                        <>
                          <span className={`font-semibold ${usedTone}`}>已用 {usedPctLabel}</span>
                          <span className="text-[var(--faint)]">·</span>
                          <span className="text-[var(--muted)]">剩 {remPctLabel}</span>
                          {timing.resetInSeconds !== null && timing.resetInSeconds > 0 && (
                            <span className="text-[var(--faint)]">
                              · {formatCountdown(timing.resetInSeconds)}
                            </span>
                          )}
                        </>
                      )}
                    </div>
                  </div>

                  {/* Signature 100%-wide Weekly Bar: colored used segments + gray remaining */}
                  <div className="relative py-[2px]">
                    <div
                      className="h-3 w-full rounded-full bg-[var(--segment-track)] overflow-hidden relative flex"
                      title={
                        timing.isExpired
                          ? `${bucket.label} 周窗口已重置`
                          : `${bucket.label}：已用 ${usedPctLabel}，剩余 ${remPctLabel}${fairShare ? `（${fairShare.label}）` : ''}`
                      }
                    >
                      {layout.usedWidthPct > 0 && (
                        <div
                          className="h-full flex overflow-hidden transition-all duration-300"
                          style={{
                            width: `${layout.usedWidthPct}%`,
                            borderTopLeftRadius: '9999px',
                            borderBottomLeftRadius: '9999px',
                            borderTopRightRadius: layout.usedWidthPct >= 99.5 ? '9999px' : '3px',
                            borderBottomRightRadius: layout.usedWidthPct >= 99.5 ? '9999px' : '3px',
                          }}
                        >
                          {layout.unattributed ? (
                            <div
                              className="h-full w-full bg-[var(--accent)]/45"
                              title={`已用 ${usedPctLabel}（暂缺对应模型上报日志，未细分到成员）`}
                            />
                          ) : (
                            layout.segments.map((seg) => (
                              <div
                                key={seg.key}
                                className="h-full border-r border-[var(--card)]/75 last:border-r-0 transition-all duration-300"
                                style={{
                                  width: `${seg.widthPctInsideUsed}%`,
                                  backgroundColor: memberColorVar(seg.userColor),
                                }}
                        title={`${seg.userName}${seg.isSelf ? '（我）' : ''}：占总用量 ${formatPercent(seg.shareOfUsed, 1)} · 占整周 ${formatQuotaPercent(seg.shareOfQuota)} · ${formatExact(seg.tokens)} Token（API 约 ${formatCurrency(seg.apiCostUsd, 'USD')}）`}
                              />
                            ))
                          )}
                        </div>
                      )}
                    </div>
                    {!timing.isExpired && <FairShareTick fairShare={fairShare} />}
                  </div>

                  {/* Per-user colored legend chips for this weekly bucket */}
                  {!timing.isExpired && layout.segments.length > 0 && (
                    <div className="flex flex-wrap items-center gap-1.5 text-[11px] tabular-nums">
                      {layout.segments.map((seg) => {
                        const content = (
                          <>
                            <span
                              className="w-2 h-2 rounded-full shrink-0"
                              style={{ backgroundColor: memberColorVar(seg.userColor) }}
                            />
                            <span className={seg.isSelf ? 'font-semibold text-[var(--fg)]' : 'font-medium text-[var(--secondary)]'}>
                              {seg.userName}
                            </span>
                            {seg.isSelf && (
                              <span className="px-1 rounded bg-[var(--accent)] text-[var(--accent-fg)] text-[10.5px] font-medium">
                                我
                              </span>
                            )}
                            <span className={seg.isSelf ? 'font-semibold text-[var(--accent)]' : 'font-semibold text-[var(--fg)]'}>
                              占总用量 {formatPercent(seg.shareOfUsed, 1)}
                            </span>
                            <span className="text-[var(--faint)]">
                              (占整周 {formatQuotaPercent(seg.shareOfQuota)} · {formatTokens(seg.tokens, compact)})
                            </span>
                          </>
                        );
                        if (seg.userId !== null && onSelectUser) {
                          return (
                            <button
                              key={seg.key}
                              type="button"
                              onClick={() => onSelectUser(seg.userId!)}
                              className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md border border-[var(--separator)] bg-[var(--card)] hover:border-[var(--accent)]/45 transition-colors cursor-pointer"
                            >
                              {content}
                            </button>
                          );
                        }
                        return (
                          <span
                            key={seg.key}
                            className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-md border ${
                              seg.isSelf
                                ? 'border-[var(--accent)]/35 bg-[var(--accent-soft)]/35'
                                : 'border-[var(--separator)] bg-[var(--card)]'
                            }`}
                          >
                            {content}
                          </span>
                        );
                      })}
                    </div>
                  )}

                  {/* Per-family Full-Week (100%) Projection line */}
                  {bucket.estimated_full_week_tokens !== null && !timing.isExpired && (
                    <div className="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-[var(--separator)]/70 text-[12px] text-[var(--muted)] tabular-nums">
                      <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                        <span className="inline-flex items-center gap-1 text-[var(--secondary)] font-medium">
                          <Calculator className="w-3 h-3 text-[var(--accent)]" />
                          满周估算
                        </span>
                        <span
                          className="font-semibold text-[var(--fg)]"
                          title={`估算满周精确值：${formatExact(bucket.estimated_full_week_tokens)} Token`}
                        >
                          ≈ {formatTokens(bucket.estimated_full_week_tokens, compact)}
                        </span>
                        <span className="text-[var(--faint)]">·</span>
                        <span className="font-semibold text-[var(--accent)]">
                          ≈ {formatCurrency(bucket.estimated_full_week_api_cost_usd, 'USD')}
                        </span>
                        <span className="text-[var(--faint)]">
                          （已用 {formatTokens(bucket.cycle_tokens, compact)} /{' '}
                          {formatCurrency(bucket.cycle_api_cost_usd, 'USD')}）
                        </span>
                        {bucket.low_confidence && (
                          <span className="px-1.5 py-0.2 rounded bg-[var(--amber-soft)] text-[var(--amber)] text-[11px]">
                            样本&lt;5%
                          </span>
                        )}
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>

          {/* Combined Full-Week Projection Summary Card */}
          <div className="rounded-xl border border-[var(--accent)]/25 bg-[var(--accent-soft)]/25 p-3.5 space-y-2">
            <div className="flex flex-wrap items-center gap-1.5 text-[12px] font-semibold text-[var(--fg)]">
              <Calculator className="w-3.5 h-3.5 text-[var(--accent)]" />
              <span>满周估算</span>
              {weeklyQuota.is_partial_estimate && (
                <span className="px-1.5 py-0.2 rounded bg-[var(--amber-soft)] text-[var(--amber)] text-[11px] font-medium">
                  部分估算
                </span>
              )}
              {weeklyQuota.low_confidence && (
                <span className="px-1.5 py-0.2 rounded bg-[var(--amber-soft)] text-[var(--amber)] text-[11px] font-medium">
                  样本&lt;5%
                </span>
              )}
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5 tabular-nums">
              <div className="rounded-lg bg-[var(--card)]/90 border border-[var(--separator)] px-3 py-2">
                <div className="text-[11px] text-[var(--muted)]">满周 Token</div>
                <div
                  className="text-[15px] font-semibold text-[var(--fg)] mt-0.5"
                  title={
                    weeklyQuota.estimated_full_week_tokens !== null
                      ? `${formatExact(weeklyQuota.estimated_full_week_tokens)} Token`
                      : undefined
                  }
                >
                  {weeklyQuota.estimated_full_week_tokens !== null
                    ? `≈ ${formatTokens(weeklyQuota.estimated_full_week_tokens, compact)}`
                    : '—'}
                </div>
                <div className="text-[11px] text-[var(--faint)] truncate">
                  已用 {formatTokens(weeklyQuota.cycle_total_tokens, compact)}
                </div>
              </div>

              <div className="rounded-lg bg-[var(--card)]/90 border border-[var(--separator)] px-3 py-2">
                <div className="text-[11px] text-[var(--muted)]">满周 API 价值</div>
                <div className="text-[15px] font-semibold text-[var(--accent)] mt-0.5">
                  {weeklyQuota.estimated_full_week_api_cost_usd !== null
                    ? `≈ ${formatCurrency(weeklyQuota.estimated_full_week_api_cost_usd, 'USD')}`
                    : '—'}
                </div>
                <div className="text-[11px] text-[var(--faint)] truncate">
                  已用 {formatCurrency(weeklyQuota.cycle_api_cost_usd, 'USD')}
                </div>
              </div>

              <div className="rounded-lg bg-[var(--card)]/90 border border-[var(--separator)] px-3 py-2">
                <div className="text-[11px] text-[var(--muted)]">周费</div>
                <div className="text-[15px] font-semibold text-[var(--fg)] mt-0.5">
                  {hasMonthlyCost && weeklyQuota.weekly_subscription_cost !== null
                    ? `${formatCurrency(weeklyQuota.weekly_subscription_cost, costCurrency)}/周`
                    : '—'}
                </div>
                <div className="text-[11px] text-[var(--faint)] truncate">
                  {hasMonthlyCost
                    ? weeklyQuota.effective_cost_per_million_tokens !== null
                      ? `${formatCurrency(weeklyQuota.effective_cost_per_million_tokens, costCurrency)}/M`
                      : `月费 ${formatCurrency(monthlyCost, costCurrency)}`
                    : '未设月费'}
                </div>
              </div>

              <div className="rounded-lg bg-[var(--card)]/90 border border-[var(--separator)] px-3 py-2">
                <div className="text-[11px] text-[var(--muted)]">周已用</div>
                <div className="text-[15px] font-semibold text-[var(--fg)] mt-0.5">
                  {weeklyQuota.overall_used_fraction !== null
                    ? formatPercent(weeklyQuota.overall_used_fraction)
                    : '—'}
                </div>
                <div className="text-[11px] text-[var(--faint)] truncate">
                  {weeklyQuota.overall_remaining_fraction !== null
                    ? `剩 ${formatPercent(weeklyQuota.overall_remaining_fraction)}`
                    : '—'}
                </div>
              </div>
            </div>
          </div>
        </>
      )}

      {/* Optional Collapsible 5h Window (collapsed by default!) */}
      {fiveHourDisplayBuckets.length > 0 && (
        <div className="rounded-xl border border-[var(--separator)] bg-[var(--bg)]/35 overflow-hidden">
          <button
            type="button"
            onClick={() => setShow5h((v) => !v)}
            className="w-full px-3.5 py-2 flex items-center justify-between gap-2 text-[12px] text-[var(--muted)] hover:text-[var(--fg)] hover:bg-[var(--hover)]/60 transition-colors cursor-pointer"
          >
            <span className="inline-flex items-center gap-1.5">
              {show5h ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
              <Clock className="w-3 h-3 text-[var(--faint)]" />
              <span>5h 窗口</span>
            </span>
            <span className="text-[11px] text-[var(--faint)] tabular-nums truncate">
              {fiveHourDisplayBuckets
                .map((b) => {
                  const shortName =
                    b.label === 'Claude and GPT models'
                      ? 'Claude/GPT'
                      : b.label === 'Gemini Models'
                      ? 'Gemini'
                      : b.label;
                  const pct = Math.round(b.remainingFraction * 100);
                  return `${shortName} ${b.isExpired ? '已重置' : `剩 ${pct}%`}`;
                })
                .join(' · ')}
            </span>
          </button>

          {show5h && (
            <div className="px-3.5 pb-3 pt-1 border-t border-[var(--separator)] space-y-2">
              {fiveHourDisplayBuckets.map((b) => {
                const remPct = Math.round(b.remainingFraction * 100);
                const usedPct = b.isExpired ? 0 : Math.max(0, 100 - remPct);
                const barColor = b.isExpired
                  ? 'var(--faint)'
                  : remPct <= 20
                  ? 'var(--red)'
                  : remPct <= 50
                  ? 'var(--amber)'
                  : 'var(--green)';
                return (
                  <div key={b.key} className="space-y-1 text-[12px] tabular-nums">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[var(--secondary)] font-medium">{b.label} (5h)</span>
                      <span className="text-[var(--muted)]">
                        {b.isExpired ? (
                          '窗口已重置（待下次上报）'
                        ) : (
                          <>
                            已用 {usedPct}% · 剩 {remPct}%
                            {b.resetInSeconds !== null && b.resetInSeconds > 0
                              ? ` · ${formatCountdown(b.resetInSeconds)}`
                              : ''}
                          </>
                        )}
                      </span>
                    </div>
                    <div className="h-1.5 rounded-full bg-[var(--segment-track)] overflow-hidden">
                      <div
                        className="h-full rounded-full transition-all duration-300"
                        style={{ width: `${usedPct}%`, backgroundColor: barColor }}
                      />
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
