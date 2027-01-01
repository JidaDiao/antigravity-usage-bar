import { useEffect, useMemo, useState, type ReactNode } from 'react';
import {
  AlertTriangle,
  Cpu,
  Info,
  Laptop,
  Layers,
  MonitorCheck,
  Plug,
  Server,
  ShieldAlert,
  Sparkles,
  Users,
  Wallet,
} from 'lucide-react';
import type { CostCurrency, SeriesBucket, ViewerPersonalDashboardResponse } from '../types/api';
import {
  detectModelFamily,
  familyColorVar,
  formatCurrency,
  formatExact,
  formatMultiCurrency,
  formatPercent,
  formatTokens,
  memberColorVar,
  planTypeLabel,
  relativeTime,
} from '../lib/format';
import { computeFairShareReference, formatQuotaPercent } from '../lib/quota';
import { TrendChart, type StackEntityMeta } from './TrendChart';
import { WeeklyQuotaDistribution } from './WeeklyQuotaDistribution';
import { QuotaChargeStrip, type ChargeSource } from './QuotaCharge';
import { AnimatedNumber } from './ui/AnimatedNumber';
import { computeQuotaBarSegments, QuotaBarLegend, QuotaShareBar } from './ui/QuotaShareBar';
import { SegmentedControl } from './ui/SegmentedControl';
import { PreviousCycle, SampleHint } from './ui/CycleStateTag';
import { FamilyShareDots } from './ui/FamilyShareDots';
import { hasQuotaTrack } from './ui/FamilyMeter';
import { familyLabel, isMultiFamily, projectWeeklyQuota, formatCycleDateShanghai } from '../lib/cycle';

interface ViewerDashboardProps {
  data: ViewerPersonalDashboardResponse;
  compact: boolean;
  nowMs: number;
  filterBar?: ReactNode;
  onToggleCompact: () => void;
  onOpenSetup: () => void;
}

export function ViewerDashboard({
  data,
  compact,
  nowMs,
  filterBar,
  onToggleCompact,
  onOpenSetup,
}: ViewerDashboardProps) {
  const [scrubBucket, setScrubBucket] = useState<SeriesBucket | null>(null);

  useEffect(() => {
    setScrubBucket(null);
  }, [data.range.key, data.range.from, data.range.to, data.source]);

  const activeTotals = scrubBucket ?? data.overall;
  const total = activeTotals.total_tokens;
  const inputPct = total > 0 ? (activeTotals.input_tokens / total) * 100 : 0;
  const outputPct = total > 0 ? (activeTotals.output_tokens / total) * 100 : 0;
  const cachePct = total > 0 ? (activeTotals.cache_read_tokens / total) * 100 : 0;
  const rangeLabel = data.range.key === 'cycle'
    ? `${formatCycleDateShanghai(data.range.cycle_start) ?? data.range.from} ~ ${formatCycleDateShanghai(data.range.cycle_reset_at) ?? data.range.to}`
    : `${data.range.from} ~ ${data.range.to}`;

  const hasCosts = Object.keys(data.user.estimated_costs_by_currency ?? {}).length > 0;

  const stackEntities = useMemo<StackEntityMeta[]>(() => {
    const items: StackEntityMeta[] = data.subscriptions.map((sub) => ({
      key: String(sub.pool_id),
      name: sub.pool_name,
      color: sub.pool_color,
    }));
    if (data.unassigned_usage && data.unassigned_usage.total_tokens > 0) {
      items.push({ key: 'unassigned', name: '待归池账号', color: 'amber' });
    }
    return items;
  }, [data.subscriptions, data.unassigned_usage]);

  const chargeSources = useMemo<ChargeSource[]>(
    () =>
      data.subscriptions.map((sub) => ({
        id: sub.pool_id,
        name: sub.pool_name,
        color: sub.pool_color,
        planType: sub.plan_type,
        participantCount: Math.max(
          sub.participant_count,
          sub.participants.length,
          sub.weekly_quota?.participants.length ?? 0
        ),
        weeklyQuota: sub.weekly_quota,
        liveQuota: sub.live_quota,
        quotaWeekly: sub.quota_weekly,
        tokensWeek: sub.tokens_week,
      })),
    [data.subscriptions]
  );

  return (
    <div className="space-y-4">
      <QuotaChargeStrip sources={chargeSources} nowMs={nowMs} compact={compact} />
      {filterBar}

      {/* 1. Personal Overview Hero */}
      <section className="panel-card p-5 sm:p-6 space-y-5 anim-rise" style={{ ['--i' as string]: 2 }}>
        <div className="flex flex-col lg:flex-row lg:items-start lg:justify-between gap-5">
          <div className="space-y-3 flex-1 min-w-0">
            <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
              <button
                type="button"
                onClick={onToggleCompact}
                className="num-display text-[40px] sm:text-[48px] leading-none font-semibold text-[var(--fg)] hover:opacity-80 transition-opacity cursor-pointer text-left"
                title={`精确值：${formatExact(activeTotals.total_tokens)} Token（点击切换显示格式）`}
              >
                {scrubBucket ? (
                  formatTokens(activeTotals.total_tokens, compact)
                ) : (
                  <AnimatedNumber value={activeTotals.total_tokens} format={(v) => formatTokens(v, compact)} flashOnChange />
                )}
              </button>
              <span className="text-[13px] text-[var(--muted)]">
                {scrubBucket
                  ? scrubBucket.detail_label
                  : `${rangeLabel} · 我的总消耗 Token`}
              </span>
            </div>

            <div className="space-y-2 max-w-[640px]">
              <div className="h-2.5 w-full rounded-full bg-[var(--segment-track)] overflow-hidden flex">
                {total > 0 && (
                  <>
                    <div
                      className="h-full fill-transition"
                      style={{ width: `${inputPct}%`, backgroundColor: 'var(--tok-input)' }}
                      title={`输入：${formatExact(activeTotals.input_tokens)}`}
                    />
                    <div
                      className="h-full fill-transition"
                      style={{ width: `${outputPct}%`, backgroundColor: 'var(--tok-output)' }}
                      title={`输出：${formatExact(activeTotals.output_tokens)}`}
                    />
                    <div
                      className="h-full fill-transition"
                      style={{ width: `${cachePct}%`, backgroundColor: 'var(--tok-cache)' }}
                      title={`缓存读取：${formatExact(activeTotals.cache_read_tokens)}`}
                    />
                  </>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-x-5 gap-y-1 text-[12px] text-[var(--muted)] tabular-nums">
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-2 h-2 rounded-full bg-[var(--tok-input)]" />
                  输入{' '}
                  <strong className="font-medium text-[var(--secondary)]">
                    {formatTokens(activeTotals.input_tokens, compact)}
                  </strong>
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-2 h-2 rounded-full bg-[var(--tok-output)]" />
                  输出{' '}
                  <strong className="font-medium text-[var(--secondary)]">
                    {formatTokens(activeTotals.output_tokens, compact)}
                  </strong>
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-2 h-2 rounded-full bg-[var(--tok-cache)]" />
                  缓存{' '}
                  <strong className="font-medium text-[var(--secondary)]">
                    {formatTokens(activeTotals.cache_read_tokens, compact)}
                  </strong>
                  {activeTotals.cache_share !== null && (
                    <span className="text-[var(--faint)]">· 命中 {formatPercent(activeTotals.cache_share)}</span>
                  )}
                </span>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[12px] text-[var(--muted)] tabular-nums">
              <span className="inline-flex items-center gap-1.5">
                <Cpu className="w-3.5 h-3.5 text-[var(--faint)]" />
                <span>{formatExact(activeTotals.responses)} 次模型调用</span>
                <span className="text-[var(--faint)]">·</span>
                <span>{formatExact(activeTotals.tool_calls)} 次工具调用</span>
                {activeTotals.user_prompts > 0 && (
                  <>
                    <span className="text-[var(--faint)]">·</span>
                    <span>提问 {formatExact(activeTotals.user_prompts)}</span>
                  </>
                )}
              </span>
            </div>
          </div>

          <div className="flex flex-wrap sm:flex-nowrap lg:flex-col gap-2 lg:w-[250px] shrink-0">
            <div className="flex-1 rounded-[14px] bg-[var(--bg-tint)] px-3.5 py-2 flex items-center justify-between gap-3">
              <div className="flex items-center gap-2 text-[12px] text-[var(--muted)]">
                <Layers className="w-4 h-4 text-[var(--accent)]" />
                <span>我拼的订阅</span>
              </div>
              <div className="text-right tabular-nums">
                <span className="text-[15px] font-semibold text-[var(--fg)]">
                  {data.user.subscribed_pool_count}
                </span>
                <span className="text-[12px] text-[var(--faint)]"> 个</span>
              </div>
            </div>

            <div className="flex-1 rounded-[14px] bg-[var(--bg-tint)] px-3.5 py-2 flex items-center justify-between gap-3">
              <div className="flex items-center gap-2 text-[12px] text-[var(--muted)]">
                <MonitorCheck className="w-4 h-4 text-[var(--green)]" />
                <span>我的设备</span>
              </div>
              <div className="text-right tabular-nums">
                <span className="text-[15px] font-semibold text-[var(--fg)]">
                  {data.user.online_device_count}
                </span>
                <span className="text-[12px] text-[var(--faint)]"> / {data.user.device_count} 在线</span>
              </div>
            </div>

            {hasCosts && (
              <div className="flex-1 rounded-[14px] bg-[var(--bg-tint)] px-3.5 py-2 flex items-center justify-between gap-3">
                <div className="flex items-center gap-2 text-[12px] text-[var(--muted)]">
                  <Wallet className="w-4 h-4 text-[var(--amber)]" />
                  <span>预计 AA</span>
                </div>
                <div className="text-right tabular-nums">
                  <span className="text-[14px] font-semibold text-[var(--accent)]">
                    {formatMultiCurrency(data.user.estimated_costs_by_currency)}
                  </span>
                </div>
              </div>
            )}
          </div>
        </div>

        {(data.user.daily_quota || data.user.monthly_quota) && (
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 pt-2 border-t border-[var(--separator)]">
            {data.user.daily_quota && (
              <div className="rounded-[14px] bg-[var(--bg-tint)] px-3.5 py-2.5 space-y-1.5 text-[12px]">
                <div className="flex items-center justify-between tabular-nums">
                  <span className="text-[var(--muted)] flex items-center gap-1">
                    {data.user.daily_quota.level !== 'ok' && (
                      <AlertTriangle className="w-3.5 h-3.5 text-[var(--amber)]" />
                    )}
                    今日个人警戒
                  </span>
                  <span className="font-medium text-[var(--secondary)]">
                    {formatTokens(data.user.daily_quota.used, compact)} /{' '}
                    {formatTokens(data.user.daily_quota.limit, compact)}（
                    {formatPercent(data.user.daily_quota.ratio)}）
                  </span>
                </div>
                <div className="h-1.5 rounded-full bg-[var(--segment-track)] overflow-hidden">
                  <div
                    className="h-full rounded-full"
                    style={{
                      width: `${Math.min(data.user.daily_quota.ratio * 100, 100)}%`,
                      backgroundColor:
                        data.user.daily_quota.level === 'exceeded'
                          ? 'var(--red)'
                          : data.user.daily_quota.level === 'warning'
                          ? 'var(--amber)'
                          : 'var(--accent)',
                    }}
                  />
                </div>
              </div>
            )}
            {data.user.monthly_quota && (
              <div className="rounded-[14px] bg-[var(--bg-tint)] px-3.5 py-2.5 space-y-1.5 text-[12px]">
                <div className="flex items-center justify-between tabular-nums">
                  <span className="text-[var(--muted)] flex items-center gap-1">
                    {data.user.monthly_quota.level !== 'ok' && (
                      <AlertTriangle className="w-3.5 h-3.5 text-[var(--amber)]" />
                    )}
                    本月个人警戒
                  </span>
                  <span className="font-medium text-[var(--secondary)]">
                    {formatTokens(data.user.monthly_quota.used, compact)} /{' '}
                    {formatTokens(data.user.monthly_quota.limit, compact)}（
                    {formatPercent(data.user.monthly_quota.ratio)}）
                  </span>
                </div>
                <div className="h-1.5 rounded-full bg-[var(--segment-track)] overflow-hidden">
                  <div
                    className="h-full rounded-full"
                    style={{
                      width: `${Math.min(data.user.monthly_quota.ratio * 100, 100)}%`,
                      backgroundColor:
                        data.user.monthly_quota.level === 'exceeded'
                          ? 'var(--red)'
                          : data.user.monthly_quota.level === 'warning'
                          ? 'var(--amber)'
                          : 'var(--accent)',
                    }}
                  />
                </div>
              </div>
            )}
          </div>
        )}

        {data.guard_summary && data.guard_summary.rules.length > 0 && (
          <div className="rounded-[14px] border border-[var(--separator)] bg-[var(--bg-tint)] px-3.5 py-3 space-y-2 text-[12px]">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-medium text-[var(--fg)] inline-flex items-center gap-1.5">
                <ShieldAlert
                  className="w-3.5 h-3.5"
                  style={{
                    color:
                      data.guard_summary.status === 'block'
                        ? 'var(--red)'
                        : data.guard_summary.status === 'warn'
                        ? 'var(--amber)'
                        : 'var(--accent)',
                  }}
                />
                我的预算护栏
                <span className="text-[11px] font-normal text-[var(--faint)]">
                  · {data.guard_summary.scope_note}
                </span>
              </span>
              <span
                className={`text-[11px] px-1.5 py-0.5 rounded font-medium ${
                  data.guard_summary.status === 'block'
                    ? 'bg-[var(--red-soft)] text-[var(--red)]'
                    : data.guard_summary.status === 'warn'
                    ? 'bg-[var(--amber-soft)] text-[var(--amber)]'
                    : data.guard_summary.status === 'disabled'
                    ? 'bg-[var(--segment-track)] text-[var(--muted)]'
                    : 'bg-[var(--green-soft)] text-[var(--green)]'
                }`}
              >
                {data.guard_summary.status === 'block'
                  ? '已触发本机拦截'
                  : data.guard_summary.status === 'warn'
                  ? '接近预算上限'
                  : data.guard_summary.status === 'disabled'
                  ? '全局拦截未开启'
                  : '预算正常'}
              </span>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              {data.guard_summary.rules.map((r) => (
                <div key={r.id} className="rounded-lg bg-[var(--card)]/70 border border-[var(--separator)] px-2.5 py-2 space-y-1">
                  <div className="flex items-center justify-between gap-2 tabular-nums">
                    <span className="truncate font-medium text-[var(--secondary)]">
                      {r.name}
                      <span className="text-[11px] font-normal text-[var(--faint)]">
                        （{r.scope_label} · {r.window_label} · {r.metric === 'weighted_usage' ? '加权 Tokens' : '总 Tokens'} · {r.action === 'block' ? '超额拦截' : '仅预警'}）
                      </span>
                    </span>
                    <span className="text-[11.5px] text-[var(--fg)] shrink-0">
                      {formatTokens(r.used, compact)} / {formatTokens(r.limit, compact)}（{(r.ratio * 100).toFixed(1)}%）
                    </span>
                  </div>
                  <div className="h-1.5 rounded-full bg-[var(--segment-track)] overflow-hidden">
                    <div
                      className="h-full rounded-full"
                      style={{
                        width: `${Math.min(r.ratio * 100, 100)}%`,
                        backgroundColor:
                          r.status === 'exceeded'
                            ? 'var(--red)'
                            : r.status === 'warning'
                            ? 'var(--amber)'
                            : 'var(--accent)',
                      }}
                    />
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}

        <div className="border-t border-[var(--separator)] pt-4">
          <TrendChart
            series={data.series}
            entities={stackEntities}
            entityField="by_pool"
            entityStackLabel="按我拼的订阅堆叠"
            compact={compact}
            allowEntityStack={stackEntities.length > 1}
            onHoverBucket={setScrubBucket}
          />
        </div>
      </section>

      {/* 2. My Shared Subscriptions (Core Focus!) */}
      <section className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2 px-1">
          <h2 className="section-title flex items-center gap-2">
            <Layers className="w-4 h-4 text-[var(--accent)]" />
            我拼的订阅（{data.subscriptions.length}）
          </h2>
        </div>

        {data.subscriptions.length === 0 ? (
          <div className="panel-card px-6 py-11 flex flex-col items-center text-center gap-3">
            <div className="h-11 w-11 rounded-2xl bg-[var(--accent-soft)] text-[var(--accent)] flex items-center justify-center">
              <Sparkles className="w-5 h-5" />
            </div>
            <div className="space-y-1 max-w-md">
              <h3 className="text-[14.5px] font-semibold">
                「{data.user.name}」目前还没有关联到任何订阅
              </h3>
              <p className="text-[12.5px] text-[var(--muted)]">
                先在你的电脑或开发机上配置客户端上报，再请车主在管理后台将你的设备或账号归属到「{data.user.name}」与对应订阅池，即可在这里实时查看拼车占比。
              </p>
            </div>
            <button
              type="button"
              onClick={onOpenSetup}
              className="press mt-1 h-9 px-4 rounded-[10px] bg-[var(--fg)] text-[var(--bg)] text-[13px] font-medium inline-flex items-center gap-1.5 hover:opacity-92 transition-opacity cursor-pointer"
            >
              <Plug className="w-3.5 h-3.5" />
              查看我的接入指引
            </button>
          </div>
        ) : (
          <div className="space-y-4">
            {data.subscriptions.map((sub) => {
              const pColor = memberColorVar(sub.pool_color);
              const showMonthlyCost = sub.monthly_cost !== null && sub.monthly_cost > 0;
              const wk = sub.weekly_quota && projectWeeklyQuota(sub.weekly_quota, nowMs);
              const multi = isMultiFamily(wk?.buckets);
              const useWeekly = Boolean(wk?.has_weekly_quota && (data.range.key === 'week' || data.range.key === 'cycle'));
              const wkParticipants = useWeekly ? (wk?.participants ?? []) : [];
              const myWk = useWeekly ? (wkParticipants.find((p) => p.is_self) ?? null) : null;
              const myDisplayedShare = useWeekly ? myWk?.share_of_used ?? 0 : sub.my_share;
              const myQuotaShare = useWeekly && myWk ? myWk.share_of_weekly_quota : null;
              const myDisplayedTokens = useWeekly ? myWk?.cycle_tokens ?? 0 : sub.my_usage.total_tokens;
              const poolDisplayedTokens = useWeekly && wk ? wk.cycle_total_tokens : sub.pool_total_tokens;
              const myDisplayedAa = useWeekly ? (myWk?.estimated_weekly_aa_cost ?? null) : sub.my_estimated_cost;
              const displayedParticipantCount = Math.max(
                sub.participant_count,
                useWeekly && wkParticipants.length > 0 ? wkParticipants.length : sub.participants.length
              );
              const fairShare = computeFairShareReference(displayedParticipantCount);

              return (
                <article key={sub.pool_id} className="panel-card overflow-hidden anim-rise" style={{ ['--i' as string]: 3 }}>
                  {/* Subscription Header */}
                  <div className="px-5 py-4 border-b border-[var(--separator)] flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                    <div className="min-w-0 space-y-1">
                      <div className="flex items-center gap-2 flex-wrap">
                        <span
                          className="w-2.5 h-2.5 rounded-full shrink-0"
                          style={{ backgroundColor: pColor }}
                        />
                        <h3 className="text-[15px] font-semibold text-[var(--fg)] truncate">
                          {sub.pool_name}
                        </h3>
                        <span className="px-1.5 py-0.5 rounded bg-[var(--accent-soft)] text-[var(--accent)] text-[11px] font-medium">
                          {planTypeLabel(sub.plan_type)}
                        </span>
                        <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-[var(--segment-track)] text-[11px] text-[var(--secondary)] tabular-nums">
                          <Users className="w-3 h-3 text-[var(--muted)]" />
                          {displayedParticipantCount} 人同拼
                        </span>
                      </div>
                      <p className="text-[12px] text-[var(--muted)] tabular-nums">
                        {useWeekly ? '本期' : '当期'} {formatTokens(poolDisplayedTokens, compact)}
                        {' · '}本月 {formatTokens(sub.tokens_month, compact)}
                        {showMonthlyCost &&
                          ` · 月费 ${formatCurrency(sub.monthly_cost, sub.cost_currency)}${
                            useWeekly && wk?.weekly_subscription_cost
                              ? `（${formatCurrency(wk.weekly_subscription_cost, sub.cost_currency)}/周）`
                              : ''
                          }`}
                      </p>
                    </div>

                    {/* Highlight: total-usage share is primary, weekly quota share is secondary */}
                    <div className="flex items-center gap-4 sm:text-right tabular-nums shrink-0 rounded-xl border border-[var(--accent)]/25 bg-[var(--accent-soft)]/35 px-3.5 py-2">
                      <div>
                        <div className="text-[11px] text-[var(--muted)]">
                          本期我占总用量
                        </div>
                        <div className="text-[20px] leading-tight font-semibold text-[var(--accent)]">
                          {formatPercent(myDisplayedShare, 1)}
                        </div>
                        {useWeekly && multi ? (
                          <div className="text-[11px] text-[var(--muted)]">
                            {myWk && myWk.cycle_tokens > 0
                              ? <FamilyShareDots source={myWk.by_family} separator={false} />
                              : '本期暂未消耗'}
                          </div>
                        ) : useWeekly && myQuotaShare !== null && wk?.buckets[0]?.cycle_state !== 'calendar_week' && (
                          <div className="text-[11px] text-[var(--muted)]">
                            占整周 {formatQuotaPercent(myQuotaShare)}
                            {fairShare ? ` · ${fairShare.label}` : ''}
                          </div>
                        )}
                      </div>
                      <div className="h-8 w-px bg-[var(--separator)]" />
                      <div>
                        <div className="text-[11px] text-[var(--muted)]">
                          {useWeekly ? '本期我用了 / 本订阅' : '当期我用了 / 本订阅'}
                        </div>
                        <div
                          className="text-[13.5px] font-semibold text-[var(--fg)]"
                          title={`我：${formatExact(myDisplayedTokens)} / 本订阅：${formatExact(poolDisplayedTokens)} Token`}
                        >
                          {formatTokens(myDisplayedTokens, compact)}
                          <span className="text-[var(--faint)] font-normal">
                            {' '}
                            / {formatTokens(poolDisplayedTokens, compact)}
                          </span>
                        </div>
                        {showMonthlyCost && myDisplayedAa !== null && (
                          <div className="text-[11px] font-medium text-[var(--accent)]">
                            {useWeekly ? '周分摊' : '预计 AA'} {formatCurrency(myDisplayedAa, sub.cost_currency)}
                          </div>
                        )}
                      </div>
                    </div>
                  </div>

                  {/* Body: Weekly Quota Colored-By-User Bars + Full-Week Estimates + Co-sharer Table */}
                  <div className="p-5 space-y-4">
                    {sub.weekly_quota && (
                      <WeeklyQuotaDistribution
                        weeklyQuota={sub.weekly_quota}
                        liveQuota={sub.live_quota}
                        monthlyCost={sub.monthly_cost}
                        costCurrency={sub.cost_currency}
                        compact={compact}
                        nowMs={nowMs}
                        participantCount={displayedParticipantCount}
                        showSourceEmail={false}
                      />
                    )}

                    {useWeekly && wk ? (
                      <WeeklyMembers
                        key={data.range.key}
                        wk={wk}
                        count={displayedParticipantCount}
                        compact={compact}
                        currency={showMonthlyCost ? sub.cost_currency : null}
                      />
                    ) : (
                      <div className="space-y-2">
                        <div className="text-[12px] text-[var(--muted)]">同车成员</div>
                        <div className="rounded-xl border border-[var(--separator)] divide-y divide-[var(--separator)] overflow-hidden">
                          {sub.participants.map((p) => {
                            const pSharePct = Math.min(
                              Math.max(p.share * 100, p.usage.total_tokens > 0 ? 1.5 : 0),
                              100
                            );
                            const participantColor = memberColorVar(p.user_color);
                            return (
                              <div
                                key={p.user_id ?? 'unassigned'}
                                className={`px-3.5 py-2.5 space-y-1.5 text-[12.5px] ${
                                  p.is_self ? 'bg-[var(--accent-soft)]/30' : 'bg-[var(--card)]'
                                }`}
                              >
                                <div className="flex items-center justify-between gap-2">
                                  <div className="flex items-center gap-2 min-w-0">
                                    <span
                                      className="w-2.5 h-2.5 rounded-full shrink-0"
                                      style={{ backgroundColor: participantColor }}
                                    />
                                    <span
                                      className={`truncate ${
                                        p.is_self
                                          ? 'font-semibold text-[var(--fg)]'
                                          : 'font-medium text-[var(--secondary)]'
                                      }`}
                                    >
                                      {p.user_name}
                                    </span>
                                    {p.is_self && (
                                      <span className="px-1.5 py-0.2 rounded bg-[var(--accent)] text-[var(--accent-fg)] text-[11px] font-medium shrink-0">
                                        我
                                      </span>
                                    )}
                                  </div>
                                  <div className="flex items-center gap-3 tabular-nums shrink-0">
                                    <span
                                      className="text-[12px] text-[var(--muted)]"
                                      title={`精确值：${formatExact(p.usage.total_tokens)} Token`}
                                    >
                                      {formatTokens(p.usage.total_tokens, compact)}
                                    </span>
                                    <span
                                      className={`text-[13px] font-semibold ${
                                        p.is_self
                                          ? 'text-[var(--accent)]'
                                          : p.usage.total_tokens > 0
                                          ? 'text-[var(--fg)]'
                                          : 'text-[var(--faint)]'
                                      }`}
                                    >
                                      占总用量 {formatPercent(p.share, 1)}
                                    </span>
                                    {showMonthlyCost && p.estimated_cost !== null && (
                                      <span className="text-[12px] font-medium text-[var(--secondary)]">
                                        AA {formatCurrency(p.estimated_cost, sub.cost_currency)}
                                      </span>
                                    )}
                                  </div>
                                </div>
                                <div className="h-1.5 w-full overflow-hidden" title="本期已消耗占比（非额度上限）">
                                  <div
                                    className="h-full rounded-full transition-all duration-300"
                                    style={{ width: `${pSharePct}%`, backgroundColor: participantColor }}
                                  />
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      </div>
                    )}

                    {sub.note && (
                      <div className="flex items-start gap-1.5 text-[12px] text-[var(--muted)]">
                        <Info className="w-3.5 h-3.5 shrink-0 mt-0.5 text-[var(--faint)]" />
                        <span>订阅备注：{sub.note}</span>
                      </div>
                    )}
                  </div>
                </article>
              );
            })}
          </div>
        )}

        {data.unassigned_usage && data.unassigned_usage.total_tokens > 0 && (
          <div className="rounded-xl border border-[var(--amber)]/35 bg-[var(--amber-soft)]/40 px-4 py-3 text-[12px] text-[var(--amber)] flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Info className="w-4 h-4 shrink-0" />
              <span>
                你名下另有 <strong>{formatTokens(data.unassigned_usage.total_tokens, compact)}</strong>{' '}
                Token 来自尚未归入订阅池的账号，待车主在后台归池后会自动计入对应订阅。
              </span>
            </div>
          </div>
        )}
      </section>

      {/* 3. My Devices & My Models (Strictly Personal) */}
      {(data.devices.length > 0 || data.models.length > 0) && (
        <section className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          {/* My Devices */}
          <div className="panel-card overflow-hidden">
            <div className="px-5 py-3.5 border-b border-[var(--separator)] flex items-center justify-between">
              <h3 className="section-title">我的设备（{data.devices.length} 台）</h3>
              <button
                type="button"
                onClick={onOpenSetup}
                className="text-[12px] text-[var(--accent)] hover:underline cursor-pointer"
              >
                接入新设备
              </button>
            </div>
            {data.devices.length === 0 ? (
              <div className="p-6 text-center text-[12px] text-[var(--faint)]">暂未绑定设备</div>
            ) : (
              <div className="divide-y divide-[var(--separator)]">
                {data.devices.map((dev) => (
                  <div
                    key={dev.device_id}
                    className="px-5 py-3 flex items-center justify-between gap-3 text-[12px]"
                  >
                    <div className="flex items-center gap-2.5 min-w-0">
                      <div className="h-8 w-8 rounded-lg bg-[var(--segment-track)] text-[var(--secondary)] flex items-center justify-center shrink-0">
                        {dev.platform === 'macos' ? (
                          <Laptop className="w-4 h-4" />
                        ) : (
                          <Server className="w-4 h-4" />
                        )}
                      </div>
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5 flex-wrap">
                          <span className="font-medium text-[var(--fg)] truncate">{dev.display_name}</span>
                          <span
                            className={`px-1.5 py-0.2 rounded text-[11px] ${
                              dev.is_online
                                ? 'bg-[var(--green-soft)] text-[var(--green)]'
                                : 'bg-[var(--segment-track)] text-[var(--faint)]'
                            }`}
                          >
                            {dev.is_online ? '在线' : '离线'}
                          </span>
                        </div>
                        <p className="text-[11px] text-[var(--faint)] truncate">
                          {dev.pool_name ?? '待归池'} · {relativeTime(dev.last_received_at, nowMs)}
                        </p>
                      </div>
                    </div>
                    <div className="text-right tabular-nums shrink-0">
                      <div className="font-semibold text-[var(--fg)]">
                        {formatTokens(dev.usage.total_tokens, compact)}
                      </div>
                      <div className="text-[11px] text-[var(--faint)]">
                        {formatExact(dev.usage.responses)} 调用
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* My Models */}
          <div className="panel-card overflow-hidden">
            <div className="px-5 py-3.5 border-b border-[var(--separator)]">
              <h3 className="section-title">我的模型分布</h3>
            </div>
            {data.models.length === 0 ? (
              <div className="p-6 text-center text-[12px] text-[var(--faint)]">当前时间范围无模型消耗</div>
            ) : (
              <div className="divide-y divide-[var(--separator)]">
                {data.models.slice(0, 8).map((m) => (
                  <div
                    key={`${m.model ?? '__null__'}-${m.display_name}`}
                    className="px-5 py-2.5 flex items-center justify-between gap-2 text-[12.5px]"
                  >
                    <div className="flex items-center gap-2 min-w-0">
                      <span
                        className="w-2 h-2 rounded-full shrink-0"
                        style={{
                          backgroundColor: familyColorVar(detectModelFamily(m.model, m.display_name)),
                        }}
                      />
                      <span className="truncate">{m.display_name}</span>
                    </div>
                    <div className="flex items-center gap-2.5 tabular-nums shrink-0">
                      <span className="font-medium">{formatTokens(m.total_tokens, compact)}</span>
                      <span className="text-[11px] text-[var(--muted)] w-12 text-right">
                        {formatPercent(m.share)}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </section>
      )}
    </div>
  );
}

function WeeklyMembers({ wk, count, compact, currency }: {
  wk: ReturnType<typeof projectWeeklyQuota>;
  count: number;
  compact: boolean;
  currency: CostCurrency | null;
}) {
  const [selected, setSelected] = useState('all');
  const multi = isMultiFamily(wk.buckets);
  const bucket = multi ? wk.buckets.find((b) => b.family === selected) : wk.buckets[0];
  const family = bucket && familyLabel(bucket.family);
  const filtered = multi && !!bucket;
  const selectionMissing = !multi || !bucket;
  const idle = bucket?.cycle_state === 'reset_idle';
  const exhausted = bucket?.cycle_state === 'exhausted';
  const quota = bucket && hasQuotaTrack(bucket.cycle_state);

  useEffect(() => {
    if (selectionMissing && selected !== 'all') setSelected('all');
  }, [selectionMissing, selected]);

  const rows = wk.participants.map((p) => {
    const stats = filtered ? p.by_family?.[bucket.family] : null;
    return {
      p,
      tokens: filtered ? stats?.tokens ?? 0 : p.cycle_tokens,
      cost: filtered ? stats?.api_cost_usd ?? 0 : p.cycle_api_cost_usd,
      used: filtered ? stats?.share_of_used ?? 0 : p.share_of_used,
      share: !quota ? null : filtered ? stats?.share_of_quota ?? null : p.share_of_weekly_quota,
    };
  }).sort((a, b) => b.tokens - a.tokens || a.p.user_name.localeCompare(b.p.user_name, 'zh-CN'));
  const fairShare = rows.some((row) => row.share != null) ? computeFairShareReference(count) : null;
  const empty = idle || !rows.some((row) => row.tokens > 0);
  const hasWeeklyShareBar = !empty && bucket != null && rows.some((row) => row.share != null);
  const hasOthersInRows =
    hasWeeklyShareBar &&
    bucket != null &&
    rows.some((row) => row.share != null && computeQuotaBarSegments(row.share, bucket.used_fraction).hasOthers);
  const fullTokens = exhausted ? bucket.cycle_tokens : bucket?.estimated_full_week_tokens;
  const missingUsage = bucket && quota && bucket.used_fraction > 0;

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] text-[var(--muted)]">
        <div className="flex flex-wrap items-center gap-2 min-w-0">
          <span>同车成员</span>
          {multi && (
            <SegmentedControl
              size="sm"
              className="max-w-full overflow-x-auto"
              ariaLabel="按模型族查看"
              options={[{ key: 'all', label: '全部' }, ...wk.buckets.map((b) => ({ key: b.family, label: familyLabel(b.family) }))]}
              value={bucket?.family ?? 'all'}
              onChange={setSelected}
            />
          )}
        </div>
        {hasWeeklyShareBar && (
          <QuotaBarLegend
            memberLabel="彩色 = 该成员占整周"
            showOthers={hasOthersInRows}
            fairShare={fairShare}
          />
        )}
      </div>
      {bucket && quota && !empty && (
        <div className="text-[11.5px] text-[var(--muted)] tabular-nums">
          {family} {exhausted ? '已用完' : `已用 ${formatPercent(bucket.used_fraction)}`}
          {fullTokens != null && (
            <span className={bucket.low_confidence ? 'font-medium text-[var(--secondary)]' : undefined}>
              <span className="inline-block">{exhausted ? ' · 实耗 ' : ' · 满周估 ≈ '}{formatTokens(fullTokens, compact)} Token</span>
              {count > 0 && (
                <span className="inline-block"> · 人均 {exhausted ? '' : '≈ '}{formatTokens(Math.round(fullTokens / count), compact)} Token</span>
              )}
              {bucket.low_confidence && <SampleHint />}
            </span>
          )}
        </div>
      )}
      <div className="rounded-xl border border-[var(--separator)] divide-y divide-[var(--separator)] overflow-hidden">
        {empty ? (
          <div role="status" className="py-5 px-2 text-center text-[12.5px] text-[var(--muted)]">
            {missingUsage ? `已用 ${formatPercent(bucket.used_fraction)}，暂缺对应上报日志，未细分到成员`
              : bucket ? `${family} ${bucket.cycle_state === 'calendar_week' ? '按自然周' : '已刷新'} · 本期暂未消耗`
              : '本期暂未消耗'}
            {bucket?.previous_cycle && (
              <div className="mt-1 truncate text-[11.5px]"><PreviousCycle prev={bucket.previous_cycle} compact={compact} /></div>
            )}
          </div>
        ) : rows.map(({ p, tokens, cost, used, share }) => {
          const color = memberColorVar(p.user_color);
          const width = share == null ? used * 100 : share * 100;
          return (
            <div key={p.user_id ?? 'unassigned'} className={`px-3.5 py-2.5 space-y-1.5 text-[12.5px] ${
              p.is_self ? 'bg-[var(--accent-soft)]/30' : 'bg-[var(--card)]'
            }`}>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2 min-w-0">
                  <span className="w-2.5 h-2.5 rounded-full shrink-0" style={{ backgroundColor: color }} />
                  <span className={`truncate ${tokens ? 'font-semibold' : 'text-[var(--faint)]'}`}>{p.user_name}</span>
                  {p.is_self && <span className="px-1.5 rounded bg-[var(--accent)] text-[var(--accent-fg)] text-[11px] shrink-0">我</span>}
                </div>
                <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[12px] text-[var(--muted)] tabular-nums">
                  {!tokens ? <span className="text-[var(--faint)]">{family ? `本期未用 ${family}` : '本期暂未消耗'}</span> : (
                    <>
                      <span title={`精确值：${formatExact(tokens)} Token`}>{formatTokens(tokens, compact)} Token</span>
                      <span className={`text-[13px] font-semibold ${p.is_self ? 'text-[var(--accent)]' : 'text-[var(--fg)]'}`}>
                        {filtered ? '占已用' : '占总用量'} {formatPercent(used)}
                      </span>
                      {multi && !filtered && <FamilyShareDots source={p.by_family} />}
                      {share != null && <span>· 占整周 {formatQuotaPercent(share)}</span>}
                      {cost > 0 && <span>API {formatCurrency(cost, 'USD')}</span>}
                      {!filtered && currency && p.estimated_weekly_aa_cost != null && (
                        <span>周AA {formatCurrency(p.estimated_weekly_aa_cost, currency)}</span>
                      )}
                    </>
                  )}
                </div>
              </div>
              {share != null && bucket ? (() => {
                const seg = computeQuotaBarSegments(share, bucket.used_fraction);
                return (
                  <QuotaShareBar
                    memberFraction={share}
                    poolUsedFraction={bucket.used_fraction}
                    color={color}
                    fairShare={fairShare}
                    exhausted={exhausted}
                    title={`${p.user_name}${p.is_self ? '（我）' : ''}：占整周 ${formatQuotaPercent(share)}${
                      seg.hasOthers ? ` · 同池他人 ${formatQuotaPercent(seg.others)}` : ''
                    }${fairShare ? ` · ${fairShare.label}` : ''}`}
                  />
                );
              })() : (
                <div className="relative py-[2px]">
                  <div className="relative h-2 rounded-full bg-[var(--segment-track)] overflow-hidden">
                    <div className="relative h-full rounded-full fill-transition" style={{ width: `${width}%`, backgroundColor: color }} />
                  </div>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
