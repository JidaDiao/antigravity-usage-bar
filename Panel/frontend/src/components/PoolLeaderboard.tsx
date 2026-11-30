import { useState } from 'react';
import {
  AlertTriangle,
  ChevronDown,
  ChevronRight,
  Clock,
  Layers,
  ShieldAlert,
  Sparkles,
  Users,
} from 'lucide-react';
import type {
  LiveQuotaSnapshot,
  PoolOverviewItem,
  QuotaStatus,
  UnassignedPoolSummary,
  ViewMode,
} from '../types/api';
import {
  accountRoleLabel,
  formatCountdown,
  formatCurrency,
  formatExact,
  formatPercent,
  formatTokens,
  memberColorVar,
  planTypeLabel,
  quotaWindowLabel,
  relativeTime,
} from '../lib/format';

interface PoolLeaderboardProps {
  pools: PoolOverviewItem[];
  unassignedPool: UnassignedPoolSummary | null;
  userCount: number;
  viewMode: ViewMode;
  compact: boolean;
  nowMs: number;
  onViewModeChange: (mode: ViewMode) => void;
  onSelectPool: (poolId: number) => void;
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

function LiveQuotaBadges({
  snapshot,
  nowMs,
}: {
  snapshot: LiveQuotaSnapshot | null;
  nowMs: number;
}) {
  if (!snapshot || snapshot.buckets.length === 0) {
    return (
      <span className="text-[11px] text-[var(--faint)]">
        未观测到本机实时余量（纯日志统计）
      </span>
    );
  }

  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {snapshot.buckets.slice(0, 3).map((b, idx) => {
        const pct = Math.round(b.remaining_fraction * 100);
        const low = !b.is_expired && pct <= 20;
        const mid = !b.is_expired && pct > 20 && pct <= 50;
        const tone = b.is_expired
          ? 'bg-[var(--segment-track)] text-[var(--faint)]'
          : low
          ? 'bg-[var(--red-soft)] text-[var(--red)]'
          : mid
          ? 'bg-[var(--amber-soft)] text-[var(--amber)]'
          : 'bg-[var(--green-soft)] text-[var(--green)]';
        const winLabel = quotaWindowLabel(b.window);
        return (
          <span
            key={`${b.bucket_id}-${b.window}-${idx}`}
            className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[11px] font-medium tabular-nums ${tone}`}
            title={`来源账号：${snapshot.observed_from_email ?? '未知'} · 观测于 ${relativeTime(snapshot.observed_at, nowMs)}${b.reset_time ? ` · 重置时间 ${b.reset_time}` : ''}`}
          >
            <Clock className="w-2.5 h-2.5 shrink-0" />
            <span>
              {b.label} ({winLabel}) {b.is_expired ? '已重置' : `剩 ${pct}%`}
            </span>
            {!b.is_expired && b.reset_in_seconds !== null && (
              <span className="opacity-75 font-normal">· {formatCountdown(b.reset_in_seconds)}</span>
            )}
          </span>
        );
      })}
      {snapshot.mismatch_warning && (
        <span
          className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-md bg-[var(--amber-soft)] text-[var(--amber)] text-[10.5px]"
          title="同池内不同账号上报的实时剩余比例存在较大差异，请在管理后台核对账号是否归属到正确的主账号池"
        >
          <ShieldAlert className="w-3 h-3" />
          余量差异待核对
        </span>
      )}
      <span className="text-[10.5px] text-[var(--faint)] tabular-nums">
        {relativeTime(snapshot.observed_at, nowMs)}
      </span>
    </div>
  );
}

export function PoolLeaderboard({
  pools,
  unassignedPool,
  userCount,
  viewMode,
  compact,
  nowMs,
  onViewModeChange,
  onSelectPool,
  onOpenAdminTab,
}: PoolLeaderboardProps) {
  const [expandedPoolIds, setExpandedPoolIds] = useState<Record<number, boolean>>({});
  const [expandUnassigned, setExpandUnassigned] = useState(false);

  const toggleExpand = (poolId: number) => {
    setExpandedPoolIds((prev) => ({ ...prev, [poolId]: !prev[poolId] }));
  };

  return (
    <section className="panel-card overflow-hidden">
      {/* Shared Dual-View Header */}
      <div className="px-5 py-4 border-b border-[var(--separator)] flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-[14px] font-semibold tracking-tight">主账号订阅池归并</h2>
          <p className="text-[12px] text-[var(--muted)]">
            将 Ultra 主账号与家庭子账号按订阅池合并统计 5h / 周 / 月消耗与本机实时余量，点击查看池内明细与 AA
          </p>
        </div>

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

      {pools.length === 0 && !unassignedPool ? (
        <div className="px-6 py-12 flex flex-col items-center text-center gap-3">
          <div className="h-11 w-11 rounded-2xl bg-[var(--accent-soft)] text-[var(--accent)] flex items-center justify-center">
            <Sparkles className="w-5 h-5" />
          </div>
          <div className="space-y-1 max-w-md">
            <h3 className="text-[14.5px] font-semibold">还没有配置主账号订阅池</h3>
            <p className="text-[12.5px] text-[var(--muted)]">
              前往管理控制台创建 Ultra / Pro 主账号订阅池，并把对应的主账号与家庭子账号归入池中，即可按池归并统计 5h 与周用量。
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
          {pools.map((pool) => {
            const total = pool.usage.total_tokens;
            const colorCss = memberColorVar(pool.color);
            const isExpanded = Boolean(expandedPoolIds[pool.id]);
            const hasAlert =
              pool.quota_5h?.level === 'exceeded' ||
              pool.quota_weekly?.level === 'exceeded' ||
              pool.quota_monthly?.level === 'exceeded';

            return (
              <div key={pool.id} className="transition-colors">
                <div className="px-5 py-4 hover:bg-[var(--hover)] transition-colors space-y-3">
                  <div className="flex flex-col lg:flex-row lg:items-center gap-3 lg:gap-4">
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
                          <span className="px-1.5 py-0.5 rounded bg-[var(--accent-soft)] text-[var(--accent)] text-[10.5px] font-medium uppercase">
                            {planTypeLabel(pool.plan_type)}
                          </span>
                          {hasAlert && (
                            <AlertTriangle className="w-3.5 h-3.5 text-[var(--red)] shrink-0" />
                          )}
                        </div>
                        <p className="text-[11.5px] text-[var(--muted)] truncate mt-0.5">
                          {pool.primary_account_email ? `主号 ${pool.primary_account_email}` : '未指定主账号'}
                          {' · '}
                          {pool.account_count} 个账号 · {pool.online_device_count}/{pool.device_count} 设备在线
                        </p>
                      </div>
                    </div>

                    {/* Middle: Total + Share bar + 5h/Week pills */}
                    <div
                      className="flex-1 min-w-0 space-y-2 cursor-pointer"
                      onClick={() => onSelectPool(pool.id)}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] tabular-nums">
                        <div className="flex items-center gap-2">
                          <span
                            className="text-[15px] font-semibold text-[var(--fg)]"
                            title={`当前范围精确值：${formatExact(total)} Token`}
                          >
                            {formatTokens(total, compact)}
                          </span>
                          <span className="text-[11.5px] font-medium px-1.5 py-0.5 rounded bg-[var(--segment-track)] text-[var(--secondary)]">
                            占全组 {formatPercent(pool.share)}
                          </span>
                        </div>
                        <div className="flex flex-wrap items-center gap-1.5">
                          <WindowMetricPill label="近 5h" tokens={pool.tokens_5h} quota={pool.quota_5h} compact={compact} />
                          <WindowMetricPill label="本周" tokens={pool.tokens_week} quota={pool.quota_weekly} compact={compact} />
                        </div>
                      </div>

                      <div className="h-2 w-full rounded-full bg-[var(--segment-track)] overflow-hidden">
                        <div
                          className="h-full rounded-full transition-all duration-300"
                          style={{
                            width: `${Math.max(pool.share * 100, total > 0 ? 1.2 : 0)}%`,
                            backgroundColor: colorCss,
                          }}
                        />
                      </div>

                      {/* Live local GetUserStatus quota snapshot */}
                      <LiveQuotaBadges snapshot={pool.live_quota} nowMs={nowMs} />
                    </div>

                    {/* Right: Pool cost & drilldown trigger */}
                    <button
                      type="button"
                      onClick={() => onSelectPool(pool.id)}
                      className="flex items-center justify-between lg:justify-end gap-3 lg:w-[130px] shrink-0 cursor-pointer text-left lg:text-right"
                    >
                      <div className="tabular-nums">
                        {pool.monthly_cost !== null && pool.monthly_cost > 0 ? (
                          <>
                            <div className="text-[13.5px] font-semibold text-[var(--fg)]">
                              {formatCurrency(pool.monthly_cost, pool.cost_currency)}
                            </div>
                            <div className="text-[11px] text-[var(--faint)]">
                              {pool.user_breakdown.length} 人分摊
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
                        该主账号池尚未归入任何账号，请在「管理 → Google 账号」中分配。
                      </p>
                    ) : (
                      <div className="pl-2 sm:pl-9 divide-y divide-[var(--separator)]/70">
                        {pool.accounts.map((acc) => (
                          <div
                            key={acc.id}
                            className="py-2 flex flex-wrap items-center justify-between gap-2 text-[12px]"
                          >
                            <div className="flex items-center gap-2 min-w-0">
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
                      包含未归入共享订阅池的独立账号、待归池账号及未识别分账，保证总 Token 与使用人视角完全守恒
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
