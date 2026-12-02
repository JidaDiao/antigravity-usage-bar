import { useMemo, useRef, useState } from 'react';
import { AlertTriangle, ChevronRight, ShieldAlert, Sparkles } from 'lucide-react';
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
import { useFlip } from '../lib/motion';
import { SegmentedControl } from './ui/SegmentedControl';
import { ViewModeToggle } from './MemberLeaderboard';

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
      : 'border-[var(--line)] text-[var(--secondary)]';

  return (
    <span
      className={`inline-flex items-center gap-1.5 h-6 px-2 rounded-full border text-[12px] tabular-nums ${tone}`}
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

  const listRef = useRef<HTMLDivElement>(null);
  useFlip(listRef, displayedPools.map((p) => p.id).join(','));

  return (
    <section className="panel-card overflow-hidden anim-rise" style={{ ['--i' as string]: 3 }}>
      <div className="px-5 pt-4 pb-3 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="section-title">各订阅池用了多少</h2>
            <p className="text-[12px] text-[var(--faint)] mt-0.5">本期消耗与池内分摊，点一行看池明细</p>
          </div>
          <ViewModeToggle viewMode={viewMode} userCount={userCount} poolCount={pools.length} onChange={onViewModeChange} />
        </div>

        {pools.length >= 2 && (
          <div className="flex flex-wrap items-center justify-between gap-2">
            {planCounts.length >= 2 ? (
              <SegmentedControl
                size="sm"
                ariaLabel="套餐筛选"
                value={effectivePlanFilter}
                onChange={(key) => setPlanFilter(key)}
                options={[
                  { key: 'all' as const, label: `全部 ${pools.length}` },
                  ...planCounts.map(({ planType, count }) => ({
                    key: planType,
                    label: `${planTypeLabel(planType)} ${count}`,
                  })),
                ]}
              />
            ) : (
              <span />
            )}
            <SegmentedControl
              size="sm"
              ariaLabel="排序方式"
              value={sortBy}
              onChange={setSortBy}
              options={[
                { key: 'tokens', label: '按消耗' },
                { key: 'remaining', label: '余量最多' },
                { key: 'tokens_5h', label: '5h 用量' },
              ]}
            />
          </div>
        )}
      </div>

      {pools.length === 0 && !unassignedPool ? (
        <div className="px-6 py-14 flex flex-col items-center text-center gap-3 border-t border-[var(--separator)]">
          <div className="h-12 w-12 rounded-[16px] bg-[var(--accent-soft)] text-[var(--accent)] flex items-center justify-center">
            <Sparkles className="w-5 h-5" />
          </div>
          <div className="space-y-1 max-w-md">
            <h3 className="text-[15px] font-semibold">还没有订阅池</h3>
            <p className="text-[13px] text-[var(--muted)] leading-relaxed">
              在管理里为每个 Ultra 20x / Ultra 5x / Pro 订阅建一个池，把主号和家庭子账号归进去，就能按池看拼车占比和实时余量。
            </p>
          </div>
          <button
            type="button"
            onClick={() => onOpenAdminTab('pools')}
            className="press mt-1 h-10 px-4 rounded-[12px] bg-[var(--fg)] text-[var(--bg)] text-[13px] font-semibold cursor-pointer"
          >
            去建订阅池
          </button>
        </div>
      ) : (
        <div ref={listRef} className="border-t border-[var(--separator)] divide-y divide-[var(--separator)]">
          {displayedPools.map((pool) => {
            const total = pool.usage.total_tokens;
            const colorCss = memberColorVar(pool.color);
            const isExpanded = Boolean(expandedPoolIds[pool.id]);
            const hasAlert =
              pool.quota_5h?.level === 'exceeded' ||
              pool.quota_weekly?.level === 'exceeded' ||
              pool.quota_monthly?.level === 'exceeded';
            const members = pool.user_breakdown.filter((u) => u.usage.total_tokens > 0);
            const hasCost = pool.monthly_cost !== null && pool.monthly_cost > 0;

            return (
              <div key={pool.id} data-flip-key={pool.id} className="bg-[var(--card)]">
                <div
                  role="button"
                  tabIndex={0}
                  onClick={() => onSelectPool(pool.id)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      onSelectPool(pool.id);
                    }
                  }}
                  className="group px-5 py-4 cursor-pointer transition-colors duration-200 hover:bg-[var(--hover)] focus-visible:bg-[var(--hover)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[var(--accent)]"
                >
                  <div className="flex items-start gap-3">
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        toggleExpand(pool.id);
                      }}
                      aria-expanded={isExpanded}
                      className="press mt-0.5 h-7 w-7 rounded-[9px] hover:bg-[var(--segment-track)] text-[var(--muted)] flex items-center justify-center cursor-pointer shrink-0"
                      title={isExpanded ? '收起账号明细' : '展开账号明细'}
                    >
                      <ChevronRight
                        className="w-4 h-4 transition-transform duration-300"
                        style={{ transform: isExpanded ? 'rotate(90deg)' : 'none' }}
                      />
                    </button>

                    <div className="flex-1 min-w-0 space-y-2.5">
                      <div className="flex items-start justify-between gap-3">
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5 flex-wrap">
                            <span className="w-2.5 h-2.5 rounded-full shrink-0" style={{ backgroundColor: colorCss }} />
                            <span className="text-[14.5px] font-semibold text-[var(--fg)]">{pool.name}</span>
                            <span className="px-1.5 py-[1px] rounded-md bg-[var(--segment-track)] text-[11px] font-semibold text-[var(--secondary)]">
                              {planTypeLabel(pool.plan_type)}
                            </span>
                            {hasAlert && <AlertTriangle className="w-3.5 h-3.5 text-[var(--red)] shrink-0" />}
                            {pool.tier_mismatch_count > 0 && (
                              <span
                                className="inline-flex items-center gap-1 px-1.5 py-[1px] rounded-md bg-[var(--red-soft)] text-[var(--red)] text-[11px] font-semibold"
                                title={`池内有 ${pool.tier_mismatch_count} 个账号实测套餐与当前池档位（${planTypeLabel(pool.plan_type)}）不符，展开核对`}
                              >
                                <ShieldAlert className="w-3 h-3" />
                                套餐不符 {pool.tier_mismatch_count}
                              </span>
                            )}
                          </div>
                          <p className="mt-0.5 text-[12px] text-[var(--muted)] tabular-nums break-all">
                            {pool.primary_account_email ? `主号 ${pool.primary_account_email}` : '未指定主账号'}
                            <span className="text-[var(--faint)]"> · </span>
                            {pool.participant_count} 人拼 · {pool.account_count} 个号 · {pool.online_device_count}/{pool.device_count} 台在线
                          </p>
                        </div>

                        <div className="text-right tabular-nums shrink-0 flex items-start gap-1.5">
                          <div>
                            <div className="text-[16px] font-semibold text-[var(--fg)] leading-tight" title={`精确值：${formatExact(total)} Token`}>
                              {formatTokens(total, compact)}
                            </div>
                            <div className="text-[12px] text-[var(--muted)] mt-0.5">
                              {hasCost
                                ? `${formatCurrency(pool.monthly_cost, pool.cost_currency)}/月 · ${
                                    pool.active_participant_count > 0 ? `${pool.active_participant_count} 人分摊` : '当期闲置'
                                  }`
                                : `占全组 ${formatPercent(pool.share)}`}
                            </div>
                          </div>
                          <ChevronRight className="w-4 h-4 mt-1 text-[var(--faint)] transition-transform duration-200 group-hover:translate-x-0.5 group-hover:text-[var(--fg)]" />
                        </div>
                      </div>

                      {/* Who drew from this pool in the selected range */}
                      <div
                        className="h-2.5 w-full rounded-full bg-[var(--segment-track)] overflow-hidden flex gap-[2px]"
                        title="池内各使用人在所选时间范围的消耗占比"
                      >
                        {members.length > 0
                          ? members.map((u) => (
                              <div
                                key={u.user_id ?? 'unassigned'}
                                className="h-full first:rounded-l-full last:rounded-r-full fill-transition"
                                style={{ width: `${u.share * 100}%`, backgroundColor: memberColorVar(u.user_color) }}
                                title={`${u.user_name}：${formatPercent(u.share)}（${formatExact(u.usage.total_tokens)} Token）`}
                              />
                            ))
                          : total > 0 && <div className="h-full w-full rounded-full" style={{ backgroundColor: colorCss }} />}
                      </div>

                      <div className="flex flex-wrap items-center gap-1.5">
                        {pool.user_breakdown.map((u) => {
                          const content = (
                            <>
                              <span className="w-2 h-2 rounded-full shrink-0" style={{ backgroundColor: memberColorVar(u.user_color) }} />
                              <span>{u.user_name}</span>
                              <span className={u.usage.total_tokens > 0 ? 'font-semibold text-[var(--fg)]' : 'text-[var(--faint)]'}>
                                {formatPercent(u.share, 0)}
                              </span>
                              {u.estimated_cost !== null && hasCost && (
                                <span className="text-[var(--accent)] font-medium">{formatCurrency(u.estimated_cost, pool.cost_currency)}</span>
                              )}
                            </>
                          );
                          return u.user_id !== null && onSelectUser ? (
                            <button
                              key={u.user_id}
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                onSelectUser(u.user_id!);
                              }}
                              className="press inline-flex items-center gap-1.5 h-7 px-2.5 rounded-full bg-[var(--bg-tint)] text-[12px] text-[var(--secondary)] tabular-nums hover:bg-[var(--segment-track)] cursor-pointer"
                            >
                              {content}
                            </button>
                          ) : (
                            <span
                              key={u.user_id ?? 'unassigned'}
                              className="inline-flex items-center gap-1.5 h-7 px-2.5 rounded-full bg-[var(--bg-tint)] text-[12px] text-[var(--secondary)] tabular-nums"
                            >
                              {content}
                            </span>
                          );
                        })}
                        <span className="flex-1" />
                        <WindowMetricPill label="近 5h" tokens={pool.tokens_5h} quota={pool.quota_5h} compact={compact} />
                        <WindowMetricPill label="本周" tokens={pool.tokens_week} quota={pool.quota_weekly} compact={compact} />
                      </div>
                    </div>
                  </div>
                </div>

                {/* Expandable primary + family sub-accounts */}
                <div className="collapse-grid" data-open={isExpanded}>
                  <div>
                    <div className="px-5 pb-4 pt-1 bg-[var(--bg-tint)]/60 border-t border-[var(--separator)]">
                      {pool.accounts.length === 0 ? (
                        <p className="text-[12.5px] text-[var(--muted)] py-2.5 pl-10">
                          这个池还没有归入账号，可以在「管理 → 账号」里分配。
                        </p>
                      ) : (
                        <div className="pl-0 sm:pl-10 divide-y divide-[var(--separator)]">
                          {pool.accounts.map((acc) => (
                            <div key={acc.id} className="py-2.5 flex flex-wrap items-center justify-between gap-2 text-[12.5px]">
                              <div className="flex items-center gap-2 min-w-0 flex-wrap">
                                <span
                                  className={`px-1.5 py-[1px] rounded-md text-[11px] font-semibold shrink-0 ${
                                    acc.role === 'primary'
                                      ? 'bg-[var(--accent-soft)] text-[var(--accent)]'
                                      : 'bg-[var(--segment-track)] text-[var(--muted)]'
                                  }`}
                                >
                                  {accountRoleLabel(acc.role)}
                                </span>
                                <span className="font-medium text-[var(--fg)] truncate">{acc.display_name}</span>
                                {acc.email && acc.email !== acc.display_name && (
                                  <span className="text-[12px] text-[var(--faint)] truncate">{acc.email}</span>
                                )}
                                {acc.detected_tier_name && (
                                  <span
                                    className={`px-1.5 py-[1px] rounded-md text-[11px] shrink-0 ${
                                      acc.tier_mismatch
                                        ? 'bg-[var(--red-soft)] text-[var(--red)] font-semibold'
                                        : 'bg-[var(--segment-track)] text-[var(--secondary)]'
                                    }`}
                                    title={
                                      acc.tier_mismatch
                                        ? `实测套餐（${acc.detected_tier_name}）与当前池档位（${planTypeLabel(pool.plan_type)}）不符`
                                        : `本机实测套餐：${acc.detected_tier_name}`
                                    }
                                  >
                                    {acc.detected_tier_name}
                                    {acc.tier_mismatch ? ' · 不符' : ''}
                                  </span>
                                )}
                                <span className="text-[12px] text-[var(--faint)] shrink-0 tabular-nums">· {acc.device_count} 台设备</span>
                              </div>
                              <div className="flex items-center gap-3 tabular-nums text-[12px] shrink-0">
                                <span className="text-[var(--faint)]">5h {formatTokens(acc.tokens_5h, compact)}</span>
                                <span className="font-semibold text-[var(--fg)]">{formatTokens(acc.usage.total_tokens, compact)}</span>
                                <span className="text-[var(--muted)] w-11 text-right">{formatPercent(acc.share)}</span>
                              </div>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              </div>
            );
          })}

          {unassignedPool && (
            <div className="bg-[var(--amber-soft)]/40">
              <div className="px-5 py-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <div className="flex items-start gap-3 min-w-0">
                  <button
                    type="button"
                    onClick={() => setExpandUnassigned((v) => !v)}
                    aria-expanded={expandUnassigned}
                    className="press mt-0.5 h-7 w-7 rounded-[9px] hover:bg-[var(--amber-soft)] text-[var(--amber)] flex items-center justify-center cursor-pointer shrink-0"
                  >
                    <ChevronRight
                      className="w-4 h-4 transition-transform duration-300"
                      style={{ transform: expandUnassigned ? 'rotate(90deg)' : 'none' }}
                    />
                  </button>
                  <div className="min-w-0">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="text-[14px] font-semibold text-[var(--amber)]">
                        {unassignedPool.accounts.length} 个账号还没归池
                      </span>
                      <span className="text-[12px] text-[var(--muted)] tabular-nums">
                        5h {formatTokens(unassignedPool.tokens_5h, compact)} · 本周 {formatTokens(unassignedPool.tokens_week, compact)}
                      </span>
                    </div>
                    <p className="text-[12.5px] text-[var(--muted)] mt-1 leading-relaxed">
                      归入订阅池后才能算进拼车占比；独立付费的号也可以在管理里一键建成独立池。
                    </p>
                  </div>
                </div>
                <div className="flex items-center gap-3 shrink-0 tabular-nums">
                  <div className="text-right">
                    <div className="text-[15px] font-semibold text-[var(--fg)]">
                      {formatTokens(unassignedPool.usage.total_tokens, compact)}
                    </div>
                    <div className="text-[12px] text-[var(--muted)]">占全组 {formatPercent(unassignedPool.share)}</div>
                  </div>
                  <button
                    type="button"
                    onClick={() => onOpenAdminTab('accounts')}
                    className="press h-8 px-3 rounded-[10px] bg-[var(--fg)] text-[var(--bg)] text-[12.5px] font-semibold cursor-pointer"
                  >
                    去归池
                  </button>
                </div>
              </div>

              <div className="collapse-grid" data-open={expandUnassigned && unassignedPool.accounts.length > 0}>
                <div>
                  <div className="px-5 pb-4 pl-[3.75rem] divide-y divide-[var(--separator)]">
                    {unassignedPool.accounts.map((acc) => (
                      <div key={acc.id} className="py-2 flex items-center justify-between gap-2 text-[12.5px]">
                        <div className="flex items-center gap-2 min-w-0">
                          <span className="font-medium text-[var(--fg)] truncate">{acc.display_name}</span>
                          {acc.email && acc.email !== acc.display_name && (
                            <span className="text-[12px] text-[var(--faint)] truncate">{acc.email}</span>
                          )}
                          {acc.detected_tier_name && (
                            <span className="px-1.5 py-[1px] rounded-md bg-[var(--segment-track)] text-[11px] text-[var(--muted)]">
                              {acc.detected_tier_name}
                            </span>
                          )}
                        </div>
                        <div className="flex items-center gap-3 tabular-nums text-[12px] shrink-0">
                          <span className="font-semibold text-[var(--fg)]">{formatTokens(acc.usage.total_tokens, compact)}</span>
                          <span className="text-[var(--muted)] w-11 text-right">{formatPercent(acc.share)}</span>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
