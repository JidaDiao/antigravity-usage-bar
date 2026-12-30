import { useMemo, useState } from 'react';
import { Calculator, ChevronRight, PlugZap } from 'lucide-react';
import type { LiveQuotaSnapshot, PoolPlanType, QuotaStatus, WeeklyQuotaBreakdown, WeeklyQuotaBucketBreakdown, WeeklyQuotaParticipant } from '../types/api';
import { formatCurrency, formatExact, formatPercent, formatTokens, memberColorVar, memberInitial, planTypeShortLabel, relativeTime } from '../lib/format';
import {
  computeFairShareReference,
  formatDurationZh,
  formatQuotaPercent,
  shortFamilyLabel,
  type FairShareReference,
} from '../lib/quota';
import { groupLiveQuotaBuckets } from './LiveQuotaPanel';
import { computeLiveBucketTiming, computeWeeklyBarLayout } from './WeeklyQuotaDistribution';
import { familyLabel, isMultiFamily, projectWeeklyQuota } from '../lib/cycle';
import { CycleReading, CycleStateTag, PreviousCycle, SampleHint } from './ui/CycleStateTag';
import { FamilyShareDots } from './ui/FamilyShareDots';
import { hasQuotaTrack, remainingTone } from './ui/FamilyMeter';
import { AnimatedNumber } from './ui/AnimatedNumber';

/** Normalised pool input so the admin overview and the viewer dashboard share one component. */
export interface ChargeSource {
  id: number;
  name: string;
  color: string;
  planType: PoolPlanType;
  participantCount?: number;
  weeklyQuota?: WeeklyQuotaBreakdown | null;
  liveQuota: LiveQuotaSnapshot | null;
  quotaWeekly: QuotaStatus | null;
  tokensWeek: number;
}

interface TankSegment {
  key: string;
  userId: number | null;
  name: string;
  color: string;
  isSelf: boolean;
  widthPct: number;
  shareOfUsed: number;
  shareOfQuota: number;
  tokens: number;
}

interface TankRow {
  key: string;
  label: string;
  windowLabel: string;
  usedPct: number;
  isExpired: boolean;
  resetInSeconds: number | null;
  segments: TankSegment[];
  bucket?: WeeklyQuotaBucketBreakdown;
}

interface Participant {
  key: string;
  userId: number | null;
  name: string;
  color: string;
  isSelf: boolean;
  shareOfUsed: number;
  shareOfWeeklyQuota: number | null;
  byFamily?: WeeklyQuotaParticipant['by_family'];
  tokens: number;
}

function buildRows(src: ChargeSource, nowMs: number): { rows: TankRow[]; fiveHour: TankRow[] } {
  const rows: TankRow[] = [];
  const fiveHour: TankRow[] = [];
  const wq = src.weeklyQuota;

  if (wq?.has_weekly_quota) {
    for (const bucket of wq.buckets) {
      const timing = computeLiveBucketTiming(bucket.reset_time, bucket.is_expired, bucket.reset_in_seconds, nowMs);
      const idle = bucket.cycle_state === 'reset_idle';
      const layout = computeWeeklyBarLayout(bucket, idle);
      rows.push({
        key: `w-${bucket.bucket_id}`,
        label: familyLabel(bucket.family),
        windowLabel: '本期',
        usedPct: layout.usedWidthPct,
        isExpired: idle,
        resetInSeconds: timing.resetInSeconds,
        segments: layout.segments.map((s) => ({
          key: s.key,
          userId: s.userId,
          name: s.userName,
          color: s.userColor,
          isSelf: s.isSelf,
          widthPct: s.widthPctInsideUsed,
          shareOfUsed: s.shareOfUsed,
          shareOfQuota: s.shareOfQuota,
          tokens: s.tokens,
        })),
        bucket,
      });
    }
  }

  if (src.liveQuota && src.liveQuota.buckets.length > 0) {
    const grouped = groupLiveQuotaBuckets(src.liveQuota, nowMs);
    const noWeeklyRows = rows.length === 0;
    for (const group of grouped.groups) {
      for (const b of group.buckets) {
        const row: TankRow = {
          key: `l-${group.groupLabel}-${b.bucketId}`,
          label: shortFamilyLabel(group.groupLabel),
          windowLabel: b.window === '5h' ? '5h' : b.window === 'weekly' ? '本期' : b.window,
          usedPct: b.isExpired ? 0 : Math.max(0, Math.min(100, (1 - b.remainingFraction) * 100)),
          isExpired: b.isExpired,
          resetInSeconds: b.resetInSeconds,
          segments: [],
        };
        if (b.window === '5h') fiveHour.push(row);
        else if (noWeeklyRows) rows.push(row);
      }
    }
    // Legacy clients only report 5h windows: promote them to the main tanks.
    if (rows.length === 0 && fiveHour.length > 0) {
      rows.push(...fiveHour.splice(0, fiveHour.length));
    }
  }

  return { rows, fiveHour };
}

function participantsOf(src: ChargeSource): Participant[] {
  const list = src.weeklyQuota?.participants ?? [];
  return list
    .filter((p) => p.cycle_tokens > 0)
    .map((p) => ({
      key: p.user_id !== null ? String(p.user_id) : 'unassigned',
      userId: p.user_id,
      name: p.user_name,
      color: p.user_color,
      isSelf: p.is_self,
      shareOfUsed: p.share_of_used,
      shareOfWeeklyQuota: isMultiFamily(src.weeklyQuota?.buckets) ? null : p.share_of_weekly_quota,
      byFamily: isMultiFamily(src.weeklyQuota?.buckets) ? p.by_family : undefined,
      tokens: p.cycle_tokens,
    }));
}

function Tank({
  row,
  index,
  compact,
  fairShare,
}: {
  row: TankRow;
  index: number;
  compact: boolean;
  fairShare: FairShareReference | null;
}) {
  const [hover, setHover] = useState<{ seg: TankSegment; centerPct: number } | null>(null);
  const remainingPct = row.isExpired ? 100 : Math.max(0, 100 - row.usedPct);
  const state = row.bucket?.cycle_state ?? (row.isExpired ? 'reset_idle' : 'active');
  const low = state === 'active' && remainingPct > 0 && remainingPct <= 20;
  const idleLabel = row.bucket ? '已刷新' : '已重置';
  const tinyUsed = !row.isExpired && row.usedPct > 0 && row.usedPct < 1;
  const showFairShare = row.windowLabel === '本期' && !row.isExpired && fairShare !== null;

  let cursor = 0;
  const placed = row.segments.map((seg) => {
    const startPct = (cursor / 100) * row.usedPct;
    cursor += seg.widthPct;
    const widthAbs = (seg.widthPct / 100) * row.usedPct;
    return { seg, centerPct: startPct + widthAbs / 2 };
  });

  if (state === 'calendar_week' && row.bucket) {
    return (
      <div className="flex flex-wrap gap-2 items-center text-[13px]">
        {row.label} 本期 <CycleStateTag state={state} />
        <CycleReading bucket={row.bucket} compact={compact} tank />
      </div>
    );
  }

  return (
    <div className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1.5">
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 col-span-2 sm:col-span-1">
        <span className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-[var(--fg)]">
          {row.label}
          <span className="text-[12px] font-normal text-[var(--faint)]">{row.windowLabel}</span>
          {row.bucket && <CycleStateTag state={state} />}
        </span>
        <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[12px] tabular-nums">
          {row.bucket && <CycleReading bucket={row.bucket} compact={compact} tank />}
          <span className="sm:hidden text-[var(--muted)]">
            {row.isExpired ? (row.bucket ? '' : idleLabel) : formatDurationZh(row.resetInSeconds) ? `${formatDurationZh(row.resetInSeconds)}后重置` : ''}
          </span>
        </div>
      </div>
      <div className="hidden sm:block" />

      {/* The battery */}
      <div className="relative flex items-center gap-[3px] min-w-0" onMouseLeave={() => setHover(null)}>
        <div
          className={`relative flex-1 h-10 rounded-[12px] border-2 ${state === 'exhausted' ? 'border-[var(--red)]/50 bg-[var(--red-soft)]' : 'border-[var(--tank-shell)] bg-[var(--tank-empty)]'} p-[3px] ${
            low ? 'tank-low' : ''
          }`}
          role="meter"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={Math.round(remainingPct)}
          aria-label={`${row.label} ${row.windowLabel}剩余 ${Math.round(remainingPct)}%`}
        >
          <div className="relative h-full w-full rounded-[8px] overflow-hidden">
            {/* cell dividers give the battery its reading scale */}
            {[25, 50, 75]
              .filter((p) => !showFairShare || Math.abs(p - fairShare!.pct) >= 2)
              .map((p) => (
                <span
                  key={p}
                  aria-hidden="true"
                  className="absolute top-1.5 bottom-1.5 w-px bg-[var(--line)]"
                  style={{ left: `${p}%` }}
                />
              ))}
            {showFairShare && fairShare && (
              <span
                aria-hidden="true"
                title={`${fairShare.participantCount} 人同拼 · 单人人均周额度参考 ${fairShare.pctText}`}
                className="pointer-events-none absolute top-0.5 bottom-0.5 z-10 border-l-[1.5px] border-dashed border-[var(--secondary)]/55"
                style={{ left: `${fairShare.pct}%` }}
              />
            )}
            {row.usedPct > 0 && (
              <div
                className="tank-seg fill-transition absolute inset-y-0 left-0 flex rounded-[7px] overflow-hidden"
                style={{ width: `${row.usedPct}%`, ['--i' as string]: index }}
              >
                {placed.length === 0 ? (
                  <div className="h-full w-full bg-[var(--accent)] opacity-70" />
                ) : (
                  placed.map(({ seg, centerPct }) => (
                    <div
                      key={seg.key}
                      className="h-full border-r-2 border-[var(--tank-empty)] last:border-r-0 transition-[filter,width] duration-300"
                      style={{
                        width: `${seg.widthPct}%`,
                        backgroundColor: memberColorVar(seg.color),
                        filter: hover && hover.seg.key !== seg.key ? 'saturate(0.35) opacity(0.55)' : 'none',
                      }}
                      onMouseEnter={() => setHover({ seg, centerPct })}
                    />
                  ))
                )}
              </div>
            )}
          </div>
        </div>
        <span aria-hidden="true" className="w-[5px] h-4 rounded-r-[3px] bg-[var(--tank-shell)] shrink-0" />

        {hover && !row.isExpired && (
          <div
            className="anim-pop pointer-events-none absolute top-full mt-2 z-20 -translate-x-1/2 whitespace-nowrap rounded-[10px] bg-[var(--fg)] text-[var(--bg)] px-2.5 py-1.5 text-[12px] tabular-nums"
            style={{ left: `${Math.min(92, Math.max(8, hover.centerPct))}%`, boxShadow: 'var(--shadow-pop)' }}
          >
            <span className="font-semibold">{hover.seg.name}</span>
            {hover.seg.isSelf && ' (我)'} · 占已用 {formatPercent(hover.seg.shareOfUsed, 1)} · 占整周 {formatQuotaPercent(hover.seg.shareOfQuota)} · {formatTokens(hover.seg.tokens, compact)}
          </div>
        )}
      </div>

      {/* Readout */}
      <div className="text-right tabular-nums leading-none min-w-[92px]">
        <div className={`num-display text-[26px] font-semibold ${remainingTone(remainingPct, row.isExpired)}`}>
          <AnimatedNumber value={Math.round(remainingPct)} format={(v) => (tinyUsed ? '>99' : String(v))} />
          <span className="text-[15px] ml-0.5">%</span>
        </div>
        <div className="hidden sm:block mt-1 text-[11.5px] text-[var(--muted)]">
          {row.isExpired
            ? idleLabel
            : formatDurationZh(row.resetInSeconds)
            ? `${formatDurationZh(row.resetInSeconds)}后重置`
            : '剩余'}
        </div>
      </div>
    </div>
  );
}

interface PoolChargeCardProps {
  source: ChargeSource;
  nowMs: number;
  compact: boolean;
  index: number;
  onOpen?: (poolId: number) => void;
  onSelectUser?: (userId: number) => void;
}

export function PoolChargeCard({ source, nowMs, compact, index, onOpen, onSelectUser }: PoolChargeCardProps) {
  const { rows, fiveHour, participants, wq } = useMemo(() => {
    const wq = source.weeklyQuota && projectWeeklyQuota(source.weeklyQuota, nowMs);
    const projected = { ...source, weeklyQuota: wq };
    return { ...buildRows(projected, nowMs), participants: participantsOf(projected), wq };
  }, [source, nowMs]);
  const allIdle = rows.length > 0 && rows.every((r) => r.isExpired);
  const allExhausted = rows.length > 0 && rows.every((r) => r.bucket?.cycle_state === 'exhausted');
  const displayedParticipants = allIdle ? [] : participants;
  const fairShare = useMemo(
    () => computeFairShareReference(Math.max(source.participantCount ?? 0, wq?.participants.length ?? 0)),
    [source.participantCount, wq?.participants.length]
  );
  const hasFairShareTrack = rows.some((r) => r.windowLabel === '本期' && !r.isExpired && hasQuotaTrack(r.bucket?.cycle_state));
  const hasFullWeekEstimate =
    Boolean(wq?.has_weekly_quota) &&
    wq?.estimated_full_week_tokens !== null &&
    wq?.estimated_full_week_tokens !== undefined &&
    rows.some((r) => r.bucket?.cycle_state === 'active');
  const observedAt = source.weeklyQuota?.observed_at ?? source.liveQuota?.observed_at ?? null;
  const mismatch = Boolean(source.weeklyQuota?.mismatch_warning || source.liveQuota?.mismatch_warning);

  return (
    <article className="panel-card p-5 flex flex-col gap-4 anim-rise" style={{ ['--i' as string]: index }}>
      <header className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2 min-w-0">
            <span
              className="w-2.5 h-2.5 rounded-full shrink-0"
              style={{ backgroundColor: memberColorVar(source.color) }}
              aria-hidden="true"
            />
            <h3 className="section-title truncate">{source.name}</h3>
            <span className="px-1.5 py-[1px] rounded-md bg-[var(--segment-track)] text-[11px] font-semibold text-[var(--secondary)] shrink-0">
              {planTypeShortLabel(source.planType)}
            </span>
          </div>
          <p className="mt-1 text-[12px] text-[var(--faint)] tabular-nums">
            {observedAt ? `余量同步于 ${relativeTime(observedAt, nowMs)}` : '本期已用 ' + formatTokens(wq?.cycle_total_tokens ?? source.tokensWeek, compact)}
            {fairShare && hasFairShareTrack && (
              <> · {fairShare.participantCount} 人同拼 <span className="inline-block">· 虚线为人均参考 {fairShare.pctText}</span></>
            )}
          </p>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          {displayedParticipants.length > 0 && !onSelectUser && (
            <div className="flex -space-x-1.5" aria-label="本期参与成员">
              {displayedParticipants.slice(0, 5).map((p) => (
                <span
                  key={p.key}
                  title={
                    p.shareOfWeeklyQuota !== null
                      ? `${p.name} · 占总用量 ${formatPercent(p.shareOfUsed, 1)} · 占整周 ${formatQuotaPercent(p.shareOfWeeklyQuota)}`
                      : `${p.name} · 占总用量 ${formatPercent(p.shareOfUsed, 1)}`
                  }
                  className="h-6 w-6 rounded-full ring-2 ring-[var(--card)] flex items-center justify-center text-[10.5px] font-semibold text-white dark:text-[#17161a]"
                  style={{ backgroundColor: memberColorVar(p.color) }}
                >
                  {memberInitial(p.name)}
                </span>
              ))}
            </div>
          )}
          {onOpen && (
            <button
              type="button"
              onClick={() => onOpen(source.id)}
              className="press h-8 pl-2.5 pr-1.5 rounded-[10px] text-[12.5px] text-[var(--muted)] hover:text-[var(--fg)] hover:bg-[var(--hover)] inline-flex items-center gap-0.5 cursor-pointer"
            >
              详情
              <ChevronRight className="w-3.5 h-3.5" />
            </button>
          )}
        </div>
      </header>

      {rows.length > 0 ? (
        <div className="space-y-3.5">
          {rows.map((row, i) => (
            <Tank key={row.key} row={row} index={index * 2 + i} compact={compact} fairShare={fairShare} />
          ))}
        </div>
      ) : (
        <div className="rounded-[14px] border border-dashed border-[var(--line)] px-4 py-4 flex items-start gap-3">
          <PlugZap className="w-4 h-4 mt-0.5 text-[var(--faint)] shrink-0" />
          <div className="text-[12.5px] text-[var(--muted)] leading-relaxed">
            暂无实时余量。成员的客户端开启余量上报后，这里会显示还剩多少、什么时候重置。
            {source.quotaWeekly && (
              <span className="block mt-1 text-[var(--secondary)] tabular-nums">
                本周警戒线已用 {formatPercent(source.quotaWeekly.ratio, 0)}（
                {formatTokens(source.quotaWeekly.used, compact)} / {formatTokens(source.quotaWeekly.limit, compact)}）
              </span>
            )}
          </div>
        </div>
      )}

      {(fiveHour.length > 0 || hasFullWeekEstimate || allIdle || allExhausted || mismatch || (displayedParticipants.length > 0 && onSelectUser)) && (
        <footer className="flex flex-col gap-2 pt-3 border-t border-[var(--separator)]">
          {hasFullWeekEstimate && wq && wq.estimated_full_week_tokens !== null && (
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[12px] text-[var(--muted)] tabular-nums">
              <span className="inline-flex items-center gap-1 text-[var(--secondary)] font-medium">
                <Calculator className="w-3.5 h-3.5 text-[var(--accent)]" />
                满周总估
              </span>
              <span
                className={wq.low_confidence ? 'font-medium text-[var(--secondary)]' : 'font-semibold text-[var(--fg)]'}
                title={`按当前已用比例推算整池满周可用 ${formatExact(wq.estimated_full_week_tokens)} Token`}
              >
                ≈ {formatTokens(wq.estimated_full_week_tokens, compact)} Token
              </span>
              {wq.estimated_full_week_api_cost_usd !== null && (
                <>
                  <span className="text-[var(--faint)]">·</span>
                  <span className={wq.low_confidence ? 'font-medium text-[var(--secondary)]' : 'font-semibold text-[var(--accent)]'}>
                    ≈ {formatCurrency(wq.estimated_full_week_api_cost_usd, 'USD')}
                  </span>
                </>
              )}
              <span className="text-[var(--faint)]">
                （本期已用 {formatTokens(wq.cycle_total_tokens, compact)} · {formatCurrency(wq.cycle_api_cost_usd, 'USD')}）
              </span>
              {wq.is_partial_estimate && (
                <span className="px-1.5 py-0.2 rounded bg-[var(--amber-soft)] text-[var(--amber)] text-[11px] font-medium">
                  部分估算
                </span>
              )}
              {wq.low_confidence && <SampleHint />}
            </div>
          )}
          {allIdle && (
            <div className="text-[12.5px] leading-snug text-[var(--muted)]">
              {wq?.has_weekly_quota ? '额度已刷新，电量回满' : '额度已重置，电量回满'}
              {rows.map((row) => row.bucket?.previous_cycle && (
                <div key={row.key} className="flex gap-1 text-[11px] text-[var(--faint)]">
                  {row.label} <PreviousCycle prev={row.bucket.previous_cycle} compact={compact} />
                </div>
              ))}
            </div>
          )}
          {allExhausted && wq && (
            <p className="text-[12.5px] text-[var(--secondary)]">
              本期额度已全部用完 · 实耗 {formatTokens(wq.cycle_total_tokens, compact)} Token · {formatCurrency(wq.cycle_api_cost_usd, 'USD')}
            </p>
          )}
          {mismatch && (
            <p className="text-[12px] text-[var(--amber)]">池内账号的剩余比例差异较大，可能有账号归错池</p>
          )}
          {fiveHour.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5 text-[12px] tabular-nums">
              <span className="text-[var(--faint)] mr-0.5">5h 窗口</span>
              {fiveHour.map((r) => {
                const rem = r.isExpired ? 100 : Math.round(100 - r.usedPct);
                return (
                  <span
                    key={r.key}
                    className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full border ${
                      rem <= 20
                        ? 'border-[var(--red)]/30 bg-[var(--red-soft)] text-[var(--red)]'
                        : 'border-[var(--line)] text-[var(--secondary)]'
                    }`}
                  >
                    {r.label} 剩 {rem}%
                    {!r.isExpired && r.resetInSeconds ? (
                      <span className="text-[var(--faint)]">· {formatDurationZh(r.resetInSeconds)}</span>
                    ) : null}
                  </span>
                );
              })}
            </div>
          )}
          {displayedParticipants.length > 0 && onSelectUser && (
            <div className="flex flex-wrap gap-1.5">
              {displayedParticipants.map((p) =>
                p.userId !== null ? (
                  <button
                    key={p.key}
                    type="button"
                    onClick={() => onSelectUser(p.userId!)}
                    title={
                      p.shareOfWeeklyQuota !== null
                        ? `${p.name}：占总用量 ${formatPercent(p.shareOfUsed, 1)} · 占整周额度 ${formatQuotaPercent(p.shareOfWeeklyQuota)} · ${formatExact(p.tokens)} Token`
                        : `${p.name}：占总用量 ${formatPercent(p.shareOfUsed, 1)} · ${formatExact(p.tokens)} Token`
                    }
                    className="press inline-flex max-w-full items-center gap-1.5 px-2 py-0.5 rounded-full text-[12px] text-[var(--secondary)] hover:bg-[var(--hover)] cursor-pointer tabular-nums"
                  >
                    <span className="w-2 h-2 rounded-full" style={{ backgroundColor: memberColorVar(p.color) }} />
                    <span className="truncate">{p.name}</span>
                    <span className="text-[var(--faint)]">
                      {p.shareOfWeeklyQuota !== null
                        ? `占总用量 ${formatPercent(p.shareOfUsed, 1)} · 占整周 ${formatQuotaPercent(p.shareOfWeeklyQuota, 0)}`
                        : `占总用量 ${formatPercent(p.shareOfUsed, 1)}`}
                    </span>
                    {p.byFamily && <FamilyShareDots source={p.byFamily} />}
                  </button>
                ) : null
              )}
            </div>
          )}
        </footer>
      )}
    </article>
  );
}

interface QuotaChargeStripProps {
  sources: ChargeSource[];
  nowMs: number;
  compact: boolean;
  onOpenPool?: (poolId: number) => void;
  onSelectUser?: (userId: number) => void;
}

/** First thing on the page: how much shared charge each subscription has left. */
export function QuotaChargeStrip({ sources, nowMs, compact, onOpenPool, onSelectUser }: QuotaChargeStripProps) {
  if (sources.length === 0) return null;
  return (
    <section
      aria-label="共享额度"
      className={`grid gap-4 ${sources.length === 1 ? '' : 'lg:grid-cols-2'} items-start`}
    >
      {sources.map((src, i) => (
        <PoolChargeCard
          key={src.id}
          source={src}
          nowMs={nowMs}
          compact={compact}
          index={i}
          onOpen={onOpenPool}
          onSelectUser={onSelectUser}
        />
      ))}
    </section>
  );
}
