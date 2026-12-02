import { useMemo, useState } from 'react';
import {
  AlertTriangle,
  ArrowUpDown,
  ChevronDown,
  ChevronRight,
  Layers,
  ShieldAlert,
  Sparkles,
  Users,
} from 'lucide-react';
import type {
  PoolOverviewItem,
  PoolPlanType,
  QuotaStatus,
  UnassignedPoolSummary,
  ViewMode,
} from '../types/api';
import {
  accountRoleLabel,
  formatCurrency,
  formatExact,
  formatPercent,
  formatTokens,
  memberColorVar,
  planTypeLabel,
} from '../lib/format';
import { LiveQuotaCompactBadges } from './LiveQuotaPanel';

type PoolSortKey = 'tokens' | 'remaining' | 'tokens_5h';

interface PoolLeaderboardProps {
  pools: PoolOverviewItem[];
  unassignedPool: UnassignedPoolSummary | null;
  userCount: number;
  viewMode: ViewMode;
  compact: boolean;
  nowMs: number;
  onViewModeChange: (mode: ViewMode) => void;
  onSelectPool: (poolId: number) => void;
  onSelectUser?: (userId: number) => void;
  onOpenAdminTab: (tab: 'pools' | 'accounts' | 'devices') => void;
}

function WindowMetricPill({
  label,
  tokens,
  quota,
  compact,
}: {
  label: string;
  tokens: number;
  quota: QuotaStatus | null;
  compact: boolean;
}) {
  const tone =
    quota?.level === 'exceeded'
      ? 'border-[var(--red)]/40 bg-[var(--red-soft)] text-[var(--red)]'
      : quota?.level === 'warning'
      ? 'border-[var(--amber)]/40 bg-[var(--amber-soft)] text-[var(--amber)]'
      : 'border-[var(--separator)] bg-[var(--bg)]/70 text-[var(--secondary)]';

  return (
    <span
      className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md border text-[11px] tabular-nums ${tone}`}
      title={
        quota
          ? `${label}已用 ${formatExact(quota.used)} / 警戒线 ${formatExact(quota.limit)}（${formatPercent(quota.ratio)}）`
          : `${label}实际消耗 ${formatExact(tokens)} Token`
      }
    >
      <span className="text-[var(--muted)]">{label}</span>
      <strong className="font-medium">{formatTokens(tokens, compact)}</strong>
      {quota && (
        <span className="opacity-85">({Math.round(quota.ratio * 100)}%)</span>
      )}
    </span>
  );
}

const PLAN_FILTER_ORDER: PoolPlanType[] = ['ultra_20x', 'ultra_5x', 'ultra', 'pro', 'free', 'custom'];

export function PoolLeaderboard({
  pools,
  unassignedPool,
  userCount,
  viewMode,
  compact,
  nowMs,
  onViewModeChange,
  onSelectPool,
  onSelectUser,
  onOpenAdminTab,
}: PoolLeaderboardProps) {
  const [expandedPoolIds, setExpandedPoolIds] = useState<Record<number, boolean>>({});
  const [expandUnassigned, setExpandUnassigned] = useState(false);
  const [planFilter, setPlanFilter] = useState<'all' | PoolPlanType>('all');
  const [sortBy, setSortBy] = useState<PoolSortKey>('tokens');

  const toggleExpand = (poolId: number) => {
    setExpandedPoolIds((prev) => ({ ...prev, [poolId]: !prev[poolId] }));
  };

  const planCounts = useMemo(() => {
    const counts = new Map<PoolPlanType, number>();
    for (const p of pools) {
      counts.set(p.plan_type, (counts.get(p.plan_type) ?? 0) + 1);
    }
    return PLAN_FILTER_ORDER.filter((pt) => (counts.get(pt) ?? 0) > 0).map((pt) => ({
      planType: pt,
      count: counts.get(pt) ?? 0,
    }));
  }, [pools]);

  const effectivePlanFilter =
    planFilter !== 'all' && !planCounts.some((item) => item.planType === planFilter) ? 'all' : planFilter;

  const displayedPools = useMemo(() => {
    const filtered =
      effectivePlanFilter === 'all' ? [...pools] : pools.filter((p) => p.plan_type === effectivePlanFilter);
    if (sortBy === 'remaining') {
      filtered.sort((a, b) => {
        const ra = a.live_quota?.min_remaining_fraction ?? -1;
        const rb = b.live_quota?.min_remaining_fraction ?? -1;
        if (rb !== ra) return rb - ra;
        if (a.tokens_5h !== b.tokens_5h) return a.tokens_5h - b.tokens_5h;
        return a.name.localeCompare(b.name);
      });
    } else if (sortBy === 'tokens_5h') {
      filtered.sort((a, b) => {
        if (b.tokens_5h !== a.tokens_5h) return b.tokens_5h - a.tokens_5h;
        if (b.usage.total_tokens !== a.usage.total_tokens) return b.usage.total_tokens - a.usage.total_tokens;
        return a.name.localeCompare(b.name);
      });
    }
    return filtered;
  }, [pools, effectivePlanFilter, sortBy]);

  return (
    <section className="panel-card overflow-hidden">
      {/* Shared Dual-View Header */}
      <div className="px-5 py-4 border-b border-[var(--separator)] space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-[14px] font-semibold tracking-tight">主账号订阅池</h2>

          <div
            className="inline-flex items-center p-0.5 rounded-lg bg-[var(--segment-track)] border border-[var(--line)] shrink-0"
            role="tablist"
            aria-label="统计视角"
          >
            <button
              type="button"
              role="tab"
              aria-selected={viewMode === 'users'}
              onClick={() => onViewModeChange('users')}
              className={`px-2.5 py-1 rounded-[6px] text-[12px] inline-flex items-center gap-1.5 transition-all cursor-pointer ${
                viewMode === 'users'
                  ? 'bg-[var(--segment-thumb)] text-[var(--fg)] font-medium shadow-xs'
                  : 'text-[var(--muted)] hover:text-[var(--fg)]'
              }`}
            >
              <Users className="w-3.5 h-3.5" />
              按使用人 ({userCount})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={viewMode === 'pools'}
              onClick={() => onViewModeChange('pools')}
              className={`px-2.5 py-1 rounded-[6px] text-[12px] inline-flex items-center gap-1.5 transition-all cursor-pointer ${
                viewMode === 'pools'
                  ? 'bg-[var(--segment-thumb)] text-[var(--fg)] font-medium shadow-xs'
                  : 'text-[var(--muted)] hover:text-[var(--fg)]'
              }`}
            >
              <Layers className="w-3.5 h-3.5" />
              按主账号池 ({pools.length})
            </button>
          </div>
        </div>

        {/* Multi-Subscription Tier Filter & Sort Controls */}
        {pools.length >= 2 && (
          <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5">
            <div className="flex flex-wrap items-center gap-1">
              {planCounts.length >= 2 && (
                <>
                  <button
                    type="button"
                    onClick={() => setPlanFilter('all')}
                    className={`px-2 py-0.5 rounded-md text-[11.5px] transition-colors cursor-pointer ${
                      effectivePlanFilter === 'all'
                        ? 'bg-[var(--accent-soft)] text-[var(--accent)] font-medium'
                        : 'bg-[var(--segment-track)] text-[var(--muted)] hover:text-[var(--fg)]'
                    }`}
                  >
                    全部 ({pools.length})
                  </button>
                  {planCounts.map(({ planType, count }) => (
                    <button
                      key={planType}
                      type="button"
                      onClick={() => setPlanFilter(planType)}
                      className={`px-2 py-0.5 rounded-md text-[11.5px] transition-colors cursor-pointer ${
                        effectivePlanFilter === planType
                          ? 'bg-[var(--accent-soft)] text-[var(--accent)] font-medium'
                          : 'bg-[var(--segment-track)] text-[var(--muted)] hover:text-[var(--fg)]'
                      }`}
                    >
                      {planTypeLabel(planType)} ({count})
                    </button>
                  ))}
                </>
              )}
            </div>

            <div className="inline-flex items-center gap-1 text-[11.5px] text-[var(--muted)]">
              <ArrowUpDown className="w-3 h-3 text-[var(--faint)]" />
              <div className="inline-flex p-0.5 rounded-md bg-[var(--segment-track)] border border-[var(--line)]">
                {(
                  [
                    { key: 'tokens', label: '按消耗' },
                    { key: 'remaining', label: '按余量最多' },
                    { key: 'tokens_5h', label: '按 5h 用量' },
                  ] as const
                ).map((opt) => (
                  <button
                    key={opt.key}
                    type="button"
                    onClick={() => setSortBy(opt.key)}
                    className={`px-2 py-0.5 rounded text-[11px] transition-colors cursor-pointer ${
                      sortBy === opt.key
                        ? 'bg-[var(--segment-thumb)] text-[var(--fg)] font-medium'
                        : 'text-[var(--muted)] hover:text-[var(--fg)]'
                    }`}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>
          </div>
        )}
      </div>

      {pools.length === 0 && !unassignedPool ? (
        <div className="px-6 py-12 flex flex-col items-center text-center gap-3">
          <div className="h-11 w-11 rounded-2xl bg-[var(--accent-soft)] text-[var(--accent)] flex items-center justify-center">
            <Sparkles className="w-5 h-5" />
          </div>
          <div className="space-y-1 max-w-md">
            <h3 className="text-[14.5px] font-semibold">还没有配置主账号订阅池</h3>
            <p className="text-[12.5px] text-[var(--muted)]">
              前往管理控制台为每个独立的 Ultra 20x / Ultra 5x / Pro 订阅创建订阅池，并归入对应主号与家庭子账号，即可按池计算拼车占比与实时余量。
            </p>
          </div>
          <button
            type="button"
            onClick={() => onOpenAdminTab('pools')}
            className="mt-1 h-9 px-4 rounded-lg bg-[var(--accent)] text-[var(--accent-fg)] text-[13px] font-medium cursor-pointer"
          >
            去配置主账号池
          </button>
        </div>
      ) : (
        <div className="divide-y divide-[var(--separator)]">
          {displayedPools.map((pool) => {
            const total = pool.usage.total_tokens;
            const colorCss = memberColorVar(pool.color);
            const isExpanded = Boolean(expandedPoolIds[pool.id]);
            const hasAlert =
              pool.quota_5h?.level === 'exceeded' ||
              pool.quota_weekly?.level === 'exceeded' ||
              pool.quota_monthly?.level === 'exceeded';

            return (
              <div key={pool.id} className="transition-colors">
                <div className="px-5 py-4 hover:bg-[var(--hover)]/65 transition-colors space-y-3">
                  <div className="flex flex-col lg:flex-row lg:items-start gap-3 lg:gap-4">
                    {/* Left: Pool identity */}
                    <div className="flex items-start gap-3 min-w-0 lg:w-[270px] shrink-0">
                      <button
                        type="button"
                        onClick={() => toggleExpand(pool.id)}
                        className="mt-1 h-6 w-6 rounded-md hover:bg-[var(--segment-track)] text-[var(--muted)] flex items-center justify-center cursor-pointer shrink-0"
                        title={isExpanded ? '收起主/子账号明细' : '展开主/子账号明细'}
                      >
                        {isExpanded ? (
                          <ChevronDown className="w-4 h-4" />
                        ) : (
                          <ChevronRight className="w-4 h-4" />
                        )}
                      </button>

                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-1.5 flex-wrap">
                          <span
                            className="w-2.5 h-2.5 rounded-full shrink-0"
                            style={{ backgroundColor: colorCss }}
                          />
                          <button
                            type="button"
                            onClick={() => onSelectPool(pool.id)}
                            className="text-[14px] font-semibold text-[var(--fg)] hover:text-[var(--accent)] truncate cursor-pointer text-left"
                          >
                            {pool.name}
                          </button>
                          <span className="px-1.5 py-0.5 rounded bg-[var(--accent-soft)] text-[var(--accent)] text-[10.5px] font-medium">
                            {planTypeLabel(pool.plan_type)}
                          </span>
                          {hasAlert && (
                            <AlertTriangle className="w-3.5 h-3.5 text-[var(--red)] shrink-0" />
                          )}
                          {pool.tier_mismatch_count > 0 && (
                            <span
                              className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-[var(--red-soft)] text-[var(--red)] text-[10px] font-medium"
                              title={`池内有 ${pool.tier_mismatch_count} 个账号实测套餐与当前池档位（${planTypeLabel(pool.plan_type)}）不符，请展开核对`}
                            >
                              <ShieldAlert className="w-2.5 h-2.5" />
                              套餐不符 ({pool.tier_mismatch_count})
                            </span>
                          )}
                        </div>
                        <p className="text-[11.5px] text-[var(--muted)] truncate mt-0.5">
                          {pool.primary_account_email ? `主号 ${pool.primary_account_email}` : '未指定主账号'}
                          {' · '}
                          {pool.participant_count} 人拼 · {pool.account_count} 号 · {pool.online_device_count}/{pool.device_count} 在线
                        </p>
                      </div>
                    </div>

                    {/* Middle: Total + Pool Member Split Bar + 5h/Week pills + Live Quota */}
                    <div className="flex-1 min-w-0 space-y-2">
                      <div
                        className="flex flex-wrap items-center justify-between gap-2 text-[12px] tabular-nums cursor-pointer"
                        onClick={() => onSelectPool(pool.id)}
                      >
                        <div className="flex items-center gap-2">
                          <span
                            className="text-[15px] font-semibold text-[var(--fg)]"
                            title={`当前范围精确值：${formatExact(total)} Token`}
                          >
                            {formatTokens(total, compact)}
                          </span>
                          <span className="text-[11px] text-[var(--faint)]">
                            本池总计
                          </span>
                        </div>
                        <div className="flex flex-wrap items-center gap-1.5">
                          <WindowMetricPill label="近 5h" tokens={pool.tokens_5h} quota={pool.quota_5h} compact={compact} />
                          <WindowMetricPill label="本周" tokens={pool.tokens_week} quota={pool.quota_weekly} compact={compact} />
                        </div>
                      </div>

                      {/* Stacked usage bar + strictly aligned member chips (both weekly or both selected range) */}
                      {(() => {
                        const wk = pool.weekly_quota;
                        const hasWkFrac = Boolean(wk?.has_weekly_quota && wk.overall_used_fraction !== null);
                        const wkUsedPct = hasWkFrac
                          ? Math.max(0, Math.min(100, (wk!.overall_used_fraction ?? 0) * 100))
                          : 100;
                        const barUsers = hasWkFrac
                          ? (wk?.participants ?? [])
                              .filter((p) => p.cycle_tokens > 0)
                              .map((p) => ({
                                key: p.user_id ?? 'unassigned',
                                name: p.user_name,
                                color: p.user_color,
                                shareOfUsed: p.share_of_used,
                                tokens: p.cycle_tokens,
                                quotaShare: p.share_of_weekly_quota,
                              }))
                          : pool.user_breakdown
                              .filter((u) => u.usage.total_tokens > 0)
                              .map((u) => ({
                                key: u.user_id ?? 'unassigned',
                                name: u.user_name,
                                color: u.user_color,
                                shareOfUsed: u.share,
                                tokens: u.usage.total_tokens,
                                quotaShare: null as number | null,
                              }));

                        const chipUsers = hasWkFrac
                          ? (wk?.participants ?? []).map((p) => ({
                              userId: p.user_id,
                              userName: p.user_name,
                              userColor: p.user_color,
                              share: p.share_of_used,
                              active: p.cycle_tokens > 0,
                              cost: p.estimated_weekly_aa_cost,
                              costSuffix: '/周',
                            }))
                          : pool.user_breakdown.map((u) => ({
                              userId: u.user_id,
                              userName: u.user_name,
                              userColor: u.user_color,
                              share: u.share,
                              active: u.usage.total_tokens > 0,
                              cost: u.estimated_cost,
                              costSuffix: '',
                            }));

                        return (
                          <>
                            <div className="space-y-1">
                              <div
                                className="h-2.5 w-full rounded-full bg-[var(--segment-track)] overflow-hidden flex cursor-pointer"
                                onClick={() => onSelectPool(pool.id)}
                                title={
                                  hasWkFrac
                                    ? `本周综合已用 ${Math.round(wkUsedPct)}%（彩色按各用户占已用比例切分，灰色为剩余周额度）`
                                    : '池内各使用人拼车占比分布（点击查看详情）'
                                }
                              >
                                {wkUsedPct > 0 && (
                                  <div
                                    className="h-full flex overflow-hidden transition-all duration-300"
                                    style={{ width: `${barUsers.length > 0 || hasWkFrac ? wkUsedPct : total > 0 ? 100 : 0}%` }}
                                  >
                                    {barUsers.length > 0 ? (
                                      barUsers.map((u) => (
                                        <div
                                          key={u.key}
                                          className="h-full border-r border-[var(--card)]/70 last:border-r-0 transition-all duration-300"
                                          style={{
                                            width: `${u.shareOfUsed * 100}%`,
                                            backgroundColor: memberColorVar(u.color),
                                          }}
                                          title={`${u.name}：占已用 ${formatPercent(u.shareOfUsed)}${
                                            u.quotaShare !== null ? ` · 占整周 ${formatPercent(u.quotaShare)}` : ''
                                          }（${formatExact(u.tokens)} Token）`}
                                        />
                                      ))
                                    ) : (
                                      <div
                                        className="h-full w-full transition-all duration-300"
                                        style={{ backgroundColor: colorCss, opacity: hasWkFrac ? 0.5 : 1 }}
                                      />
                                    )}
                                  </div>
                                )}
                              </div>

                              {wk?.has_weekly_quota && wk.estimated_full_week_tokens !== null && (
                                <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-[var(--muted)] tabular-nums">
                                  <span>
                                    满周估算 <strong className="text-[var(--fg)]">≈ {formatTokens(wk.estimated_full_week_tokens, compact)}</strong>
                                  </span>
                                  {wk.estimated_full_week_api_cost_usd !== null && (
                                    <>
                                      <span className="text-[var(--faint)]">·</span>
                                      <strong className="text-[var(--accent)]">≈ {formatCurrency(wk.estimated_full_week_api_cost_usd, 'USD')}</strong>
                                    </>
                                  )}
                                  {wk.weekly_subscription_cost !== null && (
                                    <>
                                      <span className="text-[var(--faint)]">·</span>
                                      <span>周费 {formatCurrency(wk.weekly_subscription_cost, pool.cost_currency)}</span>
                                    </>
                                  )}
                                </div>
                              )}
                            </div>

                            {/* Inline Carpool Member Share Chips (strictly same time scope as bar above) */}
                            {chipUsers.length > 0 && (
                              <div className="flex flex-wrap items-center gap-1.5 text-[11px] tabular-nums">
                                {chipUsers.map((u) => {
                                  const chipContent = (
                                    <>
                                      <span
                                        className="w-1.5 h-1.5 rounded-full shrink-0"
                                        style={{ backgroundColor: memberColorVar(u.userColor) }}
                                      />
                                      <span className="font-medium text-[var(--fg)]">{u.userName}</span>
                                      <span
                                        className={
                                          u.active ? 'text-[var(--secondary)] font-medium' : 'text-[var(--faint)]'
                                        }
                                      >
                                        {formatPercent(u.share)}
                                      </span>
                                      {u.cost !== null && pool.monthly_cost !== null && pool.monthly_cost > 0 && (
                                        <span className="text-[var(--accent)]">
                                          {formatCurrency(u.cost, pool.cost_currency)}
                                          {u.costSuffix}
                                        </span>
                                      )}
                                    </>
                                  );
                                  return u.userId !== null && onSelectUser ? (
                                    <button
                                      key={u.userId}
                                      type="button"
                                      onClick={() => onSelectUser(u.userId!)}
                                      className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-[var(--bg)]/75 border border-[var(--separator)] hover:border-[var(--accent)]/40 transition-colors cursor-pointer"
                                    >
                                      {chipContent}
                                    </button>
                                  ) : (
                                    <span
                                      key={u.userId ?? 'unassigned'}
                                      className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-[var(--bg)]/75 border border-[var(--separator)]"
                                    >
                                      {chipContent}
                                    </span>
                                  );
                                })}
                              </div>
                            )}
                          </>
                        );
                      })()}

                      {/* Live local quota snapshot (grouped canonical weekly + 5h) */}
                      <LiveQuotaCompactBadges snapshot={pool.live_quota} nowMs={nowMs} />
                    </div>

                    {/* Right: Pool cost & drilldown trigger */}
                    <button
                      type="button"
                      onClick={() => onSelectPool(pool.id)}
                      className="flex items-center justify-between lg:justify-end gap-3 lg:w-[130px] shrink-0 cursor-pointer text-left lg:text-right pt-0.5"
                    >
                      <div className="tabular-nums">
                        {pool.monthly_cost !== null && pool.monthly_cost > 0 ? (
                          <>
                            <div className="text-[13.5px] font-semibold text-[var(--fg)]">
                              {formatCurrency(pool.monthly_cost, pool.cost_currency)}
                            </div>
                            <div className="text-[11px] text-[var(--faint)]">
                              {pool.active_participant_count > 0
                                ? `${pool.active_participant_count} 人分摊`
                                : '当期闲置'}
                            </div>
                          </>
                        ) : (
                          <div className="text-[11.5px] text-[var(--muted)]">
                            查看池明细
                          </div>
                        )}
                      </div>
                      <ChevronRight className="w-4 h-4 text-[var(--faint)] shrink-0" />
                    </button>
                  </div>
                </div>

                {/* Expandable Primary + Family Sub-accounts Breakdown */}
                {isExpanded && (
                  <div className="px-5 pb-3.5 pt-1 bg-[var(--bg)]/45 border-t border-[var(--separator)]/70">
                    {pool.accounts.length === 0 ? (
                      <p className="text-[12px] text-[var(--faint)] py-2 pl-9">
                        该主账号池尚未归入任何账号，请在「管理 → 账号」中分配。
                      </p>
                    ) : (
                      <div className="pl-2 sm:pl-9 divide-y divide-[var(--separator)]/70">
                        {pool.accounts.map((acc) => (
                          <div
                            key={acc.id}
                            className="py-2 flex flex-wrap items-center justify-between gap-2 text-[12px]"
                          >
                            <div className="flex items-center gap-2 min-w-0 flex-wrap">
                              <span
                                className={`px-1.5 py-0.5 rounded text-[10.5px] font-medium shrink-0 ${
                                  acc.role === 'primary'
                                    ? 'bg-[var(--accent-soft)] text-[var(--accent)]'
                                    : 'bg-[var(--segment-track)] text-[var(--muted)]'
                                }`}
                              >
                                {accountRoleLabel(acc.role)}
                              </span>
                              <span className="font-medium text-[var(--fg)] truncate">{acc.display_name}</span>
                              {acc.email && acc.email !== acc.display_name && (
                                <span className="text-[11px] text-[var(--faint)] truncate">{acc.email}</span>
                              )}
                              {acc.detected_tier_name && (
                                <span
                                  className={`px-1.5 py-0.2 rounded text-[10px] shrink-0 ${
                                    acc.tier_mismatch
                                      ? 'bg-[var(--red-soft)] text-[var(--red)] font-medium'
                                      : 'bg-[var(--segment-track)] text-[var(--secondary)]'
                                  }`}
                                  title={
                                    acc.tier_mismatch
                                      ? `实测套餐（${acc.detected_tier_name}）与当前池档位（${planTypeLabel(pool.plan_type)}）不符`
                                      : `本机 GetUserStatus 实测套餐：${acc.detected_tier_name}`
                                  }
                                >
                                  {acc.detected_tier_name}
                                  {acc.tier_mismatch ? ' · 不符' : ''}
                                </span>
                              )}
                              <span className="text-[11px] text-[var(--faint)] shrink-0 tabular-nums">
                                · {acc.device_count} 台设备
                              </span>
                            </div>
                            <div className="flex items-center gap-3 tabular-nums text-[11.5px] shrink-0">
                              <span className="text-[var(--faint)]">5h {formatTokens(acc.tokens_5h, compact)}</span>
                              <span className="font-semibold text-[var(--fg)]">
                                {formatTokens(acc.usage.total_tokens, compact)}
                              </span>
                              <span className="text-[var(--muted)] w-11 text-right">
                                {formatPercent(acc.share)}
                              </span>
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>
            );
          })}

          {/* Unassigned Accounts Bucket (keeps pool view totals 100% conserved) */}
          {unassignedPool && (
            <div className="bg-[var(--amber-soft)]/25">
              <div className="px-5 py-3.5 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <div className="flex items-center gap-2.5 min-w-0">
                  <button
                    type="button"
                    onClick={() => setExpandUnassigned((v) => !v)}
                    className="h-6 w-6 rounded-md hover:bg-[var(--segment-track)] text-[var(--amber)] flex items-center justify-center cursor-pointer shrink-0"
                  >
                    {expandUnassigned ? <ChevronDown className="w-4 h-4" /> : <ChevronRight className="w-4 h-4" />}
                  </button>
                  <div className="min-w-0">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="text-[13.5px] font-semibold text-[var(--amber)]">
                        待归池 / 未识别账号
                      </span>
                      <span className="text-[11.5px] text-[var(--muted)] tabular-nums">
                        {unassignedPool.accounts.length} 项 · 5h {formatTokens(unassignedPool.tokens_5h, compact)} · 本周{' '}
                        {formatTokens(unassignedPool.tokens_week, compact)}
                      </span>
                    </div>
                    <p className="text-[11.5px] text-[var(--muted)]">
                      包含尚未归入订阅池的账号及未识别分账；独立付费订阅也可在后台一键新建独立池
                    </p>
                  </div>
                </div>
                <div className="flex items-center gap-3 shrink-0 tabular-nums">
                  <div className="text-right">
                    <div className="text-[14px] font-semibold text-[var(--fg)]">
                      {formatTokens(unassignedPool.usage.total_tokens, compact)}
                    </div>
                    <div className="text-[11px] text-[var(--muted)]">
                      占全组 {formatPercent(unassignedPool.share)}
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => onOpenAdminTab('accounts')}
                    className="h-7 px-2.5 rounded-md border border-[var(--amber)]/40 bg-[var(--card)] text-[11.5px] text-[var(--amber)] font-medium hover:bg-[var(--amber-soft)] cursor-pointer"
                  >
                    去归池
                  </button>
                </div>
              </div>

              {expandUnassigned && unassignedPool.accounts.length > 0 && (
                <div className="px-5 pb-3.5 pl-12 divide-y divide-[var(--separator)]/70">
                  {unassignedPool.accounts.map((acc) => (
                    <div
                      key={acc.id}
                      className="py-1.5 flex items-center justify-between gap-2 text-[12px]"
                    >
                      <div className="flex items-center gap-2 min-w-0">
                        <span className="font-medium text-[var(--fg)] truncate">{acc.display_name}</span>
                        {acc.email && acc.email !== acc.display_name && (
                          <span className="text-[11px] text-[var(--faint)] truncate">{acc.email}</span>
                        )}
                        {acc.detected_tier_name && (
                          <span className="px-1.5 py-0.2 rounded bg-[var(--segment-track)] text-[10.5px] text-[var(--muted)]">
                            {acc.detected_tier_name}
                          </span>
                        )}
                      </div>
                      <div className="flex items-center gap-3 tabular-nums text-[11.5px] shrink-0">
                        <span className="font-medium text-[var(--fg)]">
                          {formatTokens(acc.usage.total_tokens, compact)}
                        </span>
                        <span className="text-[var(--muted)] w-11 text-right">
                          {formatPercent(acc.share)}
                        </span>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
