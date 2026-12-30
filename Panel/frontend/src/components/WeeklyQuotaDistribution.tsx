import { useState } from 'react';
import {
  Calculator,
  Lock,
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
import { CycleReading, CycleStateTag, SampleHint } from './ui/CycleStateTag';
import { FamilyDot } from './ui/FamilyShareDots';
import { hasQuotaTrack, remainingTone } from './ui/FamilyMeter';
import { formatCycleDateShanghai, computeLiveBucketTiming, familyLabel, isMultiFamily, projectWeeklyQuota } from '../lib/cycle';
export { computeLiveBucketTiming, type LiveBucketTiming } from '../lib/cycle';

function usedTone(used: number) {
  return used >= 0.8 ? 'font-semibold text-[var(--red)]'
    : used >= 0.5 ? 'font-semibold text-[var(--amber)]' : 'font-semibold text-[var(--fg)]';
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
  weeklyQuota: snapshot,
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
  const weeklyQuota = projectWeeklyQuota(snapshot, nowMs);
  const { buckets } = weeklyQuota;
  const active = buckets.some((b) => b.cycle_state === 'active');
  const hasTrack = buckets.some((b) => hasQuotaTrack(b.cycle_state));
  const summaryTokens = active ? weeklyQuota.estimated_full_week_tokens : weeklyQuota.cycle_total_tokens;
  const summaryUsd = active ? weeklyQuota.estimated_full_week_api_cost_usd : weeklyQuota.cycle_api_cost_usd;
  const estimateTone = active && weeklyQuota.low_confidence ? 'font-medium text-[var(--secondary)]' : 'font-semibold text-[var(--fg)]';
  const fairShare = hasTrack
    ? computeFairShareReference(Math.max(participantCount ?? 0, weeklyQuota.participants.length))
    : null;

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
              const state = bucket.cycle_state;
              const idle = state === 'reset_idle';
              const exhausted = state === 'exhausted';
              const label = familyLabel(bucket.family);
              const layout = computeWeeklyBarLayout(bucket, idle);
              const usedPctLabel = formatPercent(bucket.used_fraction);
              const remPctLabel = formatPercent(bucket.remaining_fraction);
              const time = formatCycleDateShanghai(bucket.exhausted_at);
              const title = idle ? `${label} 已刷新，本期暂未消耗`
                : exhausted ? `${label} 本期已用完${time ? `（${time}）` : ''}`
                : `${label}：已用 ${usedPctLabel}，剩余 ${remPctLabel}${fairShare ? `（${fairShare.label}）` : ''}`;

              return (
                <div
                  key={`${bucket.bucket_id}-${bucket.label}`}
                  className="rounded-[14px] bg-[var(--bg-tint)] p-3.5 space-y-2.5"
                >
                  {/* Bucket title + Used/Remaining % + Reset countdown */}
                  <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] tabular-nums">
                    <span className="font-semibold text-[var(--fg)]">{label}</span>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <CycleStateTag state={state} />
                      {idle && <span className="text-[var(--green)]">剩 100% · 暂未消耗</span>}
                      {state === 'active' && (
                        <>
                          <span className={usedTone(bucket.used_fraction)}>已用 {usedPctLabel}</span> ·
                          <span className={remainingTone(layout.remainingPct, false)}>剩 {remPctLabel}</span>
                        </>
                      )}
                      {hasQuotaTrack(state) && timing.resetInSeconds != null && timing.resetInSeconds > 0 && (
                        <span className="text-[var(--faint)]">· {formatCountdown(timing.resetInSeconds)}</span>
                      )}
                    </div>
                  </div>

                  {state !== 'calendar_week' && (
                    <div className="relative py-[2px]">
                      <div
                        className={`h-3 w-full rounded-full overflow-hidden relative flex ${exhausted ? 'bg-[var(--red-soft)]' : 'bg-[var(--segment-track)]'}`}
                        title={title}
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
                                  title={`${seg.userName}${seg.isSelf ? '（我）' : ''}：占已用 ${formatPercent(seg.shareOfUsed, 1)} · 占整周 ${formatQuotaPercent(seg.shareOfQuota)} · ${formatExact(seg.tokens)} Token（API 约 ${formatCurrency(seg.apiCostUsd, 'USD')}）`}
                                />
                              ))
                            )}
                          </div>
                        )}
                      </div>
                      {!idle && <FairShareTick fairShare={fairShare} />}
                    </div>
                  )}

                  {/* Per-user colored legend chips for this weekly bucket */}
                  {hasQuotaTrack(state) && layout.segments.length > 0 && (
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
                              占已用 {formatPercent(seg.shareOfUsed, 1)}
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
                              className="inline-flex max-w-full flex-wrap items-center gap-1 px-2 py-0.5 rounded-md border border-[var(--separator)] bg-[var(--card)] hover:border-[var(--accent)]/45 transition-colors cursor-pointer"
                            >
                              {content}
                            </button>
                          );
                        }
                        return (
                          <span
                            key={seg.key}
                            className={`inline-flex max-w-full flex-wrap items-center gap-1 px-2 py-0.5 rounded-md border ${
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

                  <CycleReading bucket={bucket} compact={compact} />
                </div>
              );
            })}
          </div>

          {/* Combined Full-Week Projection Summary Card */}
          <div className="@container rounded-xl border border-[var(--accent)]/25 bg-[var(--accent-soft)]/25 px-2 sm:px-3.5 py-3.5 space-y-2">
            <div className="flex flex-wrap items-center gap-1.5 text-[12px] font-semibold text-[var(--fg)]">
              {active && <Calculator className="w-3.5 h-3.5 text-[var(--accent)]" />}
              {!active && buckets.some((b) => b.cycle_state === 'exhausted') && <Lock className="w-3.5 h-3.5" />}
              <span>{active ? '满周估算' : '本期实耗'}</span>
              {active && weeklyQuota.is_partial_estimate && (
                <span className="px-1.5 py-0.2 rounded bg-[var(--amber-soft)] text-[var(--amber)] text-[11px] font-medium">
                  部分估算
                </span>
              )}
              {active && weeklyQuota.low_confidence && <SampleHint />}
            </div>

            <div className="grid grid-cols-2 @min-[600px]:grid-cols-4 gap-2.5 tabular-nums">
              <div className="rounded-lg bg-[var(--card)]/90 border border-[var(--separator)] px-3 py-2">
                <div className="text-[11px] text-[var(--muted)]">{active ? '满周' : '本期'} Token</div>
                <div className={`text-[15px] mt-0.5 break-all ${estimateTone}`}
                  title={summaryTokens == null ? undefined : `${formatExact(summaryTokens)} Token`}>
                  {summaryTokens == null ? '—' : `${active ? '≈ ' : ''}${formatTokens(summaryTokens, compact)}`}
                </div>
                {active && <div className="text-[11px] text-[var(--faint)] truncate">已用 {formatTokens(weeklyQuota.cycle_total_tokens, compact)}</div>}
              </div>
              <div className="rounded-lg bg-[var(--card)]/90 border border-[var(--separator)] px-3 py-2">
                <div className="text-[11px] text-[var(--muted)]">{active ? '满周' : '本期'} API 价值</div>
                <div className={`text-[15px] mt-0.5 break-all ${estimateTone}`}>
                  {summaryUsd == null ? '—' : `${active ? '≈ ' : ''}${formatCurrency(summaryUsd, 'USD')}`}
                </div>
                {active && <div className="text-[11px] text-[var(--faint)] truncate">已用 {formatCurrency(weeklyQuota.cycle_api_cost_usd, 'USD')}</div>}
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

              <div className="rounded-lg bg-[var(--card)]/90 border border-[var(--separator)] px-1.5 sm:px-3 py-2">
                <div className="text-[11px] text-[var(--muted)]">周已用</div>
                {isMultiFamily(buckets) ? (
                  <div className="mt-1 space-y-0.5" title={buckets.map((b) => `${familyLabel(b.family)} ${
                    b.cycle_state === 'reset_idle' ? '已刷新，暂未消耗' : b.cycle_state === 'calendar_week' ? '按自然周'
                      : `已用 ${formatPercent(b.used_fraction)} · 剩 ${formatPercent(b.remaining_fraction)}`
                  }`).join('\n')}>
                    {buckets.map((b) => (
                      <div key={b.family} className="flex items-center justify-between gap-1 text-[12px] leading-[18px]">
                        <span className="flex gap-1 items-center min-w-0 text-[var(--secondary)]">
                          <FamilyDot family={b.family} /><span className="truncate">{familyLabel(b.family, true)}</span>
                        </span>
                        <span className={`shrink-0 ${hasQuotaTrack(b.cycle_state) ? usedTone(b.used_fraction) : 'text-[var(--faint)]'}`}>
                          {b.cycle_state === 'active' ? formatPercent(b.used_fraction)
                            : b.cycle_state === 'reset_idle' ? '待消耗' : b.cycle_state === 'exhausted' ? '已用完' : '自然周'}
                        </span>
                      </div>
                    ))}
                  </div>
                ) : buckets[0]?.cycle_state === 'calendar_week' ? '按自然周' : (
                  <>
                    <div className="text-[15px] font-semibold text-[var(--fg)] mt-0.5">{formatPercent(weeklyQuota.overall_used_fraction)}</div>
                    <div className="text-[11px] text-[var(--faint)] truncate">剩 {formatPercent(weeklyQuota.overall_remaining_fraction)}</div>
                  </>
                )}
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
