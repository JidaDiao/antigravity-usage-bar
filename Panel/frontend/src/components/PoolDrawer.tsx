import { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  Laptop,
  Layers,
  Lock,
  Server,
  ShieldAlert,
  X,
} from 'lucide-react';
import { api, ApiError } from '../lib/api';
import type {
  PoolDetailResponse,
  QuotaStatus,
  RangeKey,
  SourceFilter,
  WeeklyQuotaParticipant,
} from '../types/api';
import {
  accountRoleLabel,
  detectModelFamily,
  familyColorVar,
  formatCurrency,
  formatExact,
  formatPercent,
  formatTokens,
  memberColorVar,
  planTypeLabel,
  relativeTime,
} from '../lib/format';
import { computeFairShareReference, formatQuotaPercent } from '../lib/quota';
import { TrendChart, type StackEntityMeta } from './TrendChart';
import { LiveQuotaCard } from './LiveQuotaPanel';
import { WeeklyQuotaDistribution } from './WeeklyQuotaDistribution';
import { FairShareLegendBadge, FairShareTick } from './ui/FairShareTick';
import { OverlayShell } from './ui/OverlayShell';
import { formatCycleDateShanghai, resolveBucketCycleState } from '../lib/cycle';
import { hasQuotaTrack } from './ui/FamilyMeter';

interface PoolDrawerProps {
  poolId: number | null;
  range: RangeKey;
  customFrom: string;
  customTo: string;
  source: SourceFilter;
  compact: boolean;
  nowMs: number;
  onClose: () => void;
  onSelectUser?: (userId: number) => void;
}

function QuotaProgressCard({
  title,
  tokens,
  quota,
  compact,
}: {
  title: string;
  tokens: number;
  quota: QuotaStatus | null;
  compact: boolean;
}) {
  return (
    <div className="rounded-lg border border-[var(--separator)] bg-[var(--card)] p-2.5 space-y-1.5">
      <div className="flex items-center justify-between text-[11px] text-[var(--muted)]">
        <span>{title}</span>
        {quota && (
          <span
            className={`tabular-nums font-medium ${
              quota.level === 'exceeded'
                ? 'text-[var(--red)]'
                : quota.level === 'warning'
                ? 'text-[var(--amber)]'
                : 'text-[var(--secondary)]'
            }`}
          >
            {Math.round(quota.ratio * 100)}%
          </span>
        )}
      </div>
      <div className="text-[14px] font-semibold tabular-nums text-[var(--fg)]" title={formatExact(tokens)}>
        {formatTokens(tokens, compact)}
        {quota && (
          <span className="text-[11px] font-normal text-[var(--faint)]">
            {' '}
            / {formatTokens(quota.limit, compact)}
          </span>
        )}
      </div>
      {quota && (
        <div className="h-1.5 rounded-full bg-[var(--segment-track)] overflow-hidden">
          <div
            className="h-full rounded-full"
            style={{
              width: `${Math.min(quota.ratio * 100, 100)}%`,
              backgroundColor:
                quota.level === 'exceeded'
                  ? 'var(--red)'
                  : quota.level === 'warning'
                  ? 'var(--amber)'
                  : 'var(--accent)',
            }}
          />
        </div>
      )}
    </div>
  );
}

export function PoolDrawer({
  poolId,
  range,
  customFrom,
  customTo,
  source,
  compact,
  nowMs,
  onClose,
  onSelectUser,
}: PoolDrawerProps) {
  const [detail, setDetail] = useState<PoolDetailResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [stackBy, setStackBy] = useState<'by_user' | 'by_account'>('by_user');

  useEffect(() => {
    // Keep the last detail while the drawer animates out; drop it when switching to another pool.
    if (poolId === null) return;
    setDetail((prev) => (prev && prev.pool.id === poolId ? prev : null));
    let cancelled = false;
    setLoading(true);
    setError(null);
    api
      .getPoolDetail(poolId, { range, source, from: customFrom, to: customTo })
      .then((res) => {
        if (!cancelled) setDetail(res);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof ApiError ? err.message : '加载订阅池明细失败');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [poolId, range, source, customFrom, customTo]);


  const chartEntities = useMemo<StackEntityMeta[]>(() => {
    if (!detail) return [];
    if (stackBy === 'by_user') {
      return detail.user_breakdown.map((u) => ({
        key: u.user_id !== null ? String(u.user_id) : 'unassigned',
        name: u.user_name,
        color: u.user_color,
      }));
    }
    const palette = ['indigo', 'sky', 'emerald', 'coral', 'amber', 'violet', 'rose', 'teal'];
    return detail.accounts.map((a, idx) => ({
      key: String(a.id),
      name: a.display_name,
      color: palette[idx % palette.length],
    }));
  }, [detail, stackBy]);


  return (
    <OverlayShell open={poolId !== null} onClose={onClose} widthClass="max-w-[600px]" ariaLabel="订阅池详情">
        {/* Header */}
        <div className="px-5 py-4 border-b border-[var(--separator)] flex items-center justify-between gap-3 shrink-0">
          {detail ? (
            <div className="flex items-center gap-3 min-w-0">
              <div
                className="h-9 w-9 rounded-xl flex items-center justify-center text-white/95 dark:text-[#16161b] shrink-0"
                style={{ backgroundColor: memberColorVar(detail.pool.color) }}
              >
                <Layers className="w-4 h-4" />
              </div>
              <div className="min-w-0">
                <div className="flex items-center gap-1.5 flex-wrap">
                  <h3 className="text-[15px] font-semibold truncate">{detail.pool.name}</h3>
                  <span className="px-1.5 py-0.5 rounded bg-[var(--accent-soft)] text-[var(--accent)] text-[11px] font-medium">
                    {planTypeLabel(detail.pool.plan_type)}
                  </span>
                </div>
                <p className="text-[12px] text-[var(--muted)] truncate">
                  {detail.pool.primary_account_email ? `主号 ${detail.pool.primary_account_email}` : '未指定主账号'}
                  {' · '}
                  {range === 'cycle'
                    ? `${formatCycleDateShanghai(detail.range.from) ?? detail.range.from} ~ ${formatCycleDateShanghai(detail.range.to) ?? detail.range.to}`
                    : `${detail.range.from} ~ ${detail.range.to}`}
                </p>
              </div>
            </div>
          ) : (
            <h3 className="text-[15px] font-semibold">主账号订阅池详情</h3>
          )}
          <button
            type="button"
            onClick={onClose}
            className="h-8 w-8 rounded-lg hover:bg-[var(--hover)] text-[var(--muted)] hover:text-[var(--fg)] flex items-center justify-center cursor-pointer"
            aria-label="关闭"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-5 space-y-5">
          {loading && !detail ? (
            <div className="py-12 text-center text-[13px] text-[var(--muted)]">加载订阅池明细中…</div>
          ) : error ? (
            <div className="p-4 rounded-xl bg-[var(--red-soft)] text-[var(--red)] text-[13px]">{error}</div>
          ) : detail ? (
            <>
              {detail.pool.tier_mismatch_count > 0 && (
                <div className="flex items-center gap-2 text-[12px] text-[var(--red)] bg-[var(--red-soft)] border border-[var(--red)]/30 rounded-xl px-3.5 py-2.5">
                  <ShieldAlert className="w-4 h-4 shrink-0" />
                  <span>
                    池内有 <strong>{detail.pool.tier_mismatch_count}</strong> 个账号的实测套餐与当前池档位（
                    {planTypeLabel(detail.pool.plan_type)}）不符，请核对下方账号列表。
                  </span>
                </div>
              )}

              {/* Hero Totals + 5h / Week / Month Cards */}
              <div className="rounded-xl border border-[var(--separator)] bg-[var(--bg)]/60 p-4 space-y-3.5">
                <div className="flex items-baseline justify-between gap-2">
                  <span
                    className="text-[28px] font-semibold tracking-tight tabular-nums"
                    title={formatExact(detail.overall.total_tokens)}
                  >
                    {formatTokens(detail.overall.total_tokens, compact)}
                  </span>
                  <span className="text-[12px] text-[var(--muted)] tabular-nums">
                    缓存命中 {formatPercent(detail.overall.cache_share)}
                  </span>
                </div>
                <div className="flex flex-wrap gap-x-4 gap-y-1 text-[12px] text-[var(--muted)] tabular-nums">
                  <span>输入 {formatTokens(detail.overall.input_tokens, compact)}</span>
                  <span>输出 {formatTokens(detail.overall.output_tokens, compact)}</span>
                  <span>缓存 {formatTokens(detail.overall.cache_read_tokens, compact)}</span>
                  <span>·</span>
                  <span>{formatExact(detail.overall.responses)} 调用</span>
                  <span>{formatExact(detail.overall.user_prompts)} 提问</span>
                </div>

                <div className="grid grid-cols-3 gap-2 pt-1">
                  <QuotaProgressCard
                    title="近 5h 消耗"
                    tokens={detail.pool.tokens_5h}
                    quota={detail.pool.quota_5h}
                    compact={compact}
                  />
                  <QuotaProgressCard
                    title="本周消耗"
                    tokens={detail.pool.tokens_week}
                    quota={detail.pool.quota_weekly}
                    compact={compact}
                  />
                  <QuotaProgressCard
                    title="本月消耗"
                    tokens={detail.pool.tokens_month}
                    quota={detail.pool.quota_monthly}
                    compact={compact}
                  />
                </div>
              </div>

              {/* Weekly Quota Colored-By-User Distribution & Full-Week Estimates (5h collapsible) */}
              {(() => {
                const showWeeklyWidget = Boolean(
                  detail.pool.weekly_quota &&
                    (detail.pool.weekly_quota.has_weekly_quota ||
                      detail.pool.weekly_quota.five_hour_buckets.length > 0)
                );
                if (showWeeklyWidget && detail.pool.weekly_quota) {
                  return (
                    <div className="rounded-xl border border-[var(--separator)] bg-[var(--bg)]/40 p-4">
                      <WeeklyQuotaDistribution
                        weeklyQuota={detail.pool.weekly_quota}
                        liveQuota={detail.pool.live_quota}
                        monthlyCost={detail.pool.monthly_cost}
                        costCurrency={detail.pool.cost_currency}
                        compact={compact}
                        nowMs={nowMs}
                        participantCount={Math.max(
                          detail.pool.participant_count,
                          detail.pool.weekly_quota.participants.length
                        )}
                        showSourceEmail
                        onSelectUser={onSelectUser}
                      />
                    </div>
                  );
                }
                if (detail.pool.live_quota && detail.pool.live_quota.buckets.length > 0) {
                  return (
                    <LiveQuotaCard
                      snapshot={detail.pool.live_quota}
                      nowMs={nowMs}
                      title="本机实时余量快照（参考）"
                      showSourceEmail
                    />
                  );
                }
                return null;
              })()}

              {/* Pool Trend Chart */}
              <div className="space-y-2">
                <div className="flex items-center justify-end">
                  <div className="inline-flex p-0.5 rounded-lg bg-[var(--segment-track)] border border-[var(--line)] text-[11px]">
                    <button
                      type="button"
                      onClick={() => setStackBy('by_user')}
                      className={`px-2 py-0.5 rounded cursor-pointer ${
                        stackBy === 'by_user' ? 'bg-[var(--segment-thumb)] text-[var(--fg)] font-medium' : 'text-[var(--muted)]'
                      }`}
                    >
                      按使用人
                    </button>
                    <button
                      type="button"
                      onClick={() => setStackBy('by_account')}
                      className={`px-2 py-0.5 rounded cursor-pointer ${
                        stackBy === 'by_account' ? 'bg-[var(--segment-thumb)] text-[var(--fg)] font-medium' : 'text-[var(--muted)]'
                      }`}
                    >
                      按主/子账号
                    </button>
                  </div>
                </div>
                <TrendChart
                  series={detail.series}
                  entities={chartEntities}
                  entityField={stackBy}
                  entityStackLabel={stackBy === 'by_user' ? '按使用人堆叠' : '按账号堆叠'}
                  compact={compact}
                  allowEntityStack
                  height={136}
                />
              </div>

              {/* Per-User Consumption & Pool AA Split */}
              {(() => {
                const wq = detail.pool.weekly_quota ?? null;
                const single = wq?.buckets.length === 1 ? wq.buckets[0] : null;
                const useWeeklyContext =
                  (range === 'week' || range === 'cycle') && wq?.has_weekly_quota && wq.overall_used_fraction != null &&
                  single != null && hasQuotaTrack(resolveBucketCycleState(single, nowMs));
                const wkParticipantById = new Map<number | null, WeeklyQuotaParticipant>();
                for (const wp of wq?.participants ?? []) {
                  wkParticipantById.set(wp.user_id, wp);
                }
                const fairShare = computeFairShareReference(
                  Math.max(detail.pool.participant_count, wq?.participants.length ?? 0)
                );
                const overallUsedPct =
                  useWeeklyContext && wq?.overall_used_fraction != null
                    ? Math.min(Math.max(wq.overall_used_fraction * 100, 0), 100)
                    : null;

                return (
                  <div className="space-y-2.5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <h4 className="text-[12.5px] font-semibold text-[var(--secondary)]">
                          池内使用人消耗{detail.pool.monthly_cost ? '与本池 AA 分摊' : ''}
                        </h4>
                        {!useWeeklyContext && (
                          <span className="text-[11px] text-[var(--faint)]">
                            所选区间已消耗构成（非额度上限）
                          </span>
                        )}
                      </div>
                      <div className="flex items-center gap-3">
                        {useWeeklyContext && <FairShareLegendBadge fairShare={fairShare} />}
                        {detail.pool.monthly_cost !== null && detail.pool.monthly_cost > 0 && (
                          <span className="text-[12px] text-[var(--muted)] tabular-nums">
                            本池月费 {formatCurrency(detail.pool.monthly_cost, detail.pool.cost_currency)}
                          </span>
                        )}
                      </div>
                    </div>
                    {detail.user_breakdown.length === 0 ? (
                      <div className="text-[12px] text-[var(--faint)] py-3">当前范围内无使用记录</div>
                    ) : (
                      <div className="rounded-xl border border-[var(--separator)] divide-y divide-[var(--separator)]">
                        {detail.user_breakdown.map((u) => {
                          const wkP = wkParticipantById.get(u.user_id ?? null);
                          const hasWeeklyQuotaShare = useWeeklyContext && wkP?.share_of_weekly_quota != null;
                          const showWeighted =
                            detail.pool.cost_split_mode === 'weighted_usage' &&
                            u.cost_share !== undefined &&
                            Math.abs(u.cost_share - u.share) > 0.005;
                          return (
                            <div
                              key={u.user_id ?? 'unassigned'}
                              className="px-3.5 py-2.5 space-y-1.5 text-[12.5px]"
                            >
                              <div className="flex flex-wrap items-center justify-between gap-2">
                                <div className="flex items-center gap-2 min-w-0">
                                  <span
                                    className="w-2.5 h-2.5 rounded-full shrink-0"
                                    style={{ backgroundColor: memberColorVar(u.user_color) }}
                                  />
                                  {u.user_id !== null && onSelectUser ? (
                                    <button
                                      type="button"
                                      onClick={() => onSelectUser(u.user_id!)}
                                      className="font-medium text-[var(--fg)] hover:text-[var(--accent)] truncate cursor-pointer"
                                    >
                                      {u.user_name}
                                    </button>
                                  ) : (
                                    <span className="font-medium text-[var(--fg)] truncate">{u.user_name}</span>
                                  )}
                                </div>
                                <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5 tabular-nums shrink-0">
                                  <span className="font-semibold">{formatTokens(u.usage.total_tokens, compact)}</span>
                                  {hasWeeklyQuotaShare && wkP ? (
                                    <>
                                      <span className="text-[12px] font-semibold text-[var(--fg)]">
                                        占总用量 {formatPercent(u.share, 1)}
                                      </span>
                                      <span className="text-[11px] text-[var(--muted)]">
                                        · 占整周 {formatQuotaPercent(wkP.share_of_weekly_quota)}
                                      </span>
                                    </>
                                  ) : (
                                    <span className="text-[12px] font-semibold text-[var(--fg)]">
                                      占总用量 {formatPercent(u.share, 1)}
                                    </span>
                                  )}
                                  {u.estimated_cost !== null && (
                                    <span className="text-[12px] font-medium text-[var(--accent)]">
                                      {formatCurrency(u.estimated_cost, detail.pool.cost_currency)}
                                    </span>
                                  )}
                                </div>
                              </div>
                              {hasWeeklyQuotaShare && wkP ? (
                                <div
                                  className="relative py-[2px]"
                                  title={`${u.user_name}：占总用量 ${formatPercent(u.share, 1)} · 占整周额度 ${formatQuotaPercent(wkP.share_of_weekly_quota)}${fairShare ? ` · ${fairShare.label}` : ''}`}
                                >
                                  <div className="h-2 w-full rounded-full bg-[var(--segment-track)] overflow-hidden relative">
                                    {overallUsedPct !== null && overallUsedPct > 0 && (
                                      <div
                                        className="absolute inset-y-0 left-0 rounded-full bg-[var(--fg)]/10"
                                        style={{ width: `${overallUsedPct}%` }}
                                      />
                                    )}
                                    <div
                                      className="h-full rounded-full relative"
                                      style={{
                                        width: `${Math.min(
                                          Math.max(
                                            (wkP.share_of_weekly_quota ?? 0) * 100,
                                            (wkP.share_of_weekly_quota ?? 0) > 0 ? 0.8 : 0
                                          ),
                                          100
                                        )}%`,
                                        backgroundColor: memberColorVar(u.user_color),
                                      }}
                                    />
                                  </div>
                                  <FairShareTick fairShare={fairShare} />
                                </div>
                              ) : (
                                <div className="h-1.5 w-full overflow-hidden" title="所选区间已消耗占比（非额度上限）">
                                  <div
                                    className="h-full rounded-full"
                                    style={{
                                      width: `${Math.min(Math.max(u.share * 100, u.usage.total_tokens > 0 ? 1.5 : 0), 100)}%`,
                                      backgroundColor: memberColorVar(u.user_color),
                                    }}
                                  />
                                </div>
                              )}
                              {showWeighted && (
                                <div className="text-[11px] text-[var(--faint)] text-right tabular-nums">
                                  加权分摊占比 {formatPercent(u.cost_share)}
                                </div>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>
                );
              })()}

              {/* Primary + Family Sub-Accounts */}
              <div className="space-y-2.5">
                <h4 className="text-[12.5px] font-semibold text-[var(--secondary)]">
                  池内主/子账号（{detail.accounts.length} 个）
                </h4>
                <div className="rounded-xl border border-[var(--separator)] divide-y divide-[var(--separator)]">
                  {detail.accounts.map((acc) => (
                    <div key={acc.id} className="px-3.5 py-2.5 space-y-1 text-[12px]">
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5 min-w-0 flex-wrap">
                          <span
                            className={`px-1.5 py-0.5 rounded text-[11px] font-medium shrink-0 ${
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
                              className={`px-1.5 py-0.2 rounded text-[11px] shrink-0 ${
                                acc.tier_mismatch
                                  ? 'bg-[var(--red-soft)] text-[var(--red)] font-medium'
                                  : 'bg-[var(--segment-track)] text-[var(--secondary)]'
                              }`}
                            >
                              {acc.detected_tier_name}
                              {acc.tier_mismatch ? ' · 与池档位不符' : ''}
                            </span>
                          )}
                        </div>
                        <div className="flex items-center gap-2 tabular-nums shrink-0">
                          <span className="font-semibold">{formatTokens(acc.usage.total_tokens, compact)}</span>
                          <span className="text-[11px] text-[var(--muted)] w-11 text-right">
                            {formatPercent(acc.share)}
                          </span>
                        </div>
                      </div>
                      <div className="flex items-center justify-between text-[11px] text-[var(--faint)] tabular-nums">
                        <span>
                          5h {formatTokens(acc.tokens_5h, compact)} · 本周 {formatTokens(acc.tokens_week, compact)}
                        </span>
                        <span>
                          {acc.online_device_count}/{acc.device_count} 台设备在线
                        </span>
                      </div>
                    </div>
                  ))}
                </div>
              </div>

              {/* Related Devices */}
              {detail.devices.length > 0 && (
                <div className="space-y-2.5">
                  <h4 className="text-[12.5px] font-semibold text-[var(--secondary)]">
                    关联设备（{detail.devices.length} 台）
                  </h4>
                  <div className="space-y-2">
                    {detail.devices.map((dev) => (
                      <div
                        key={dev.device_id}
                        className="rounded-xl border border-[var(--separator)] bg-[var(--bg)]/45 p-3 flex items-center justify-between gap-2 text-[12px]"
                      >
                        <div className="flex items-center gap-2.5 min-w-0">
                          <div className="h-7 w-7 rounded-lg bg-[var(--segment-track)] text-[var(--secondary)] flex items-center justify-center shrink-0">
                            {dev.platform === 'macos' ? (
                              <Laptop className="w-3.5 h-3.5" />
                            ) : (
                              <Server className="w-3.5 h-3.5" />
                            )}
                          </div>
                          <div className="min-w-0">
                            <div className="flex items-center gap-1.5">
                              <span className="font-medium text-[var(--fg)] truncate">{dev.display_name}</span>
                              <span className="px-1.5 py-0.2 rounded bg-[var(--segment-track)] text-[11px] text-[var(--secondary)]">
                                {dev.user_name}
                              </span>
                            </div>
                            <p className="text-[11px] text-[var(--faint)] truncate flex items-center gap-1">
                              {dev.is_manual_account && <Lock className="w-2.5 h-2.5 shrink-0" />}
                              <span>{dev.account_email ?? '未识别账号'}</span>
                            </p>
                          </div>
                        </div>
                        <div className="text-right tabular-nums shrink-0">
                          <div className="font-semibold">{formatTokens(dev.usage.total_tokens, compact)}</div>
                          <div className="text-[11px] text-[var(--faint)]">
                            {relativeTime(dev.last_received_at, nowMs)}
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Pool Models */}
              {detail.models.length > 0 && (
                <div className="space-y-2.5">
                  <h4 className="text-[12.5px] font-semibold text-[var(--secondary)]">本池模型消耗</h4>
                  <div className="rounded-xl border border-[var(--separator)] divide-y divide-[var(--separator)]">
                    {detail.models.map((m) => (
                      <div
                        key={`${m.model ?? '__null__'}-${m.display_name}`}
                        className="px-3.5 py-2.5 flex items-center justify-between gap-2 text-[12.5px]"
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
                        <div className="flex items-center gap-2 tabular-nums shrink-0">
                          <span className="font-medium">{formatTokens(m.total_tokens, compact)}</span>
                          <span className="text-[11px] text-[var(--muted)] w-11 text-right">
                            {formatPercent(m.share)}
                          </span>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {detail.pool.note && (
                <div className="flex items-start gap-1.5 text-[12px] text-[var(--muted)] pt-1">
                  <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5 text-[var(--faint)]" />
                  <span>备注：{detail.pool.note}</span>
                </div>
              )}
            </>
          ) : null}
        </div>
    </OverlayShell>
  );
}
