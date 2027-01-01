import { useEffect, useState } from 'react';
import { AlertTriangle, Info, Laptop, Layers, Lock, Server, X } from 'lucide-react';
import { api, ApiError } from '../lib/api';
import type { RangeKey, SourceFilter, UserDetailResponse, UserPoolBadge } from '../types/api';
import {
  accountRoleLabel,
  detectModelFamily,
  familyColorVar,
  formatCurrency,
  formatExact,
  formatMultiCurrency,
  formatPercent,
  formatTokens,
  memberColorVar,
  memberInitial,
  planTypeLabel,
  relativeTime,
} from '../lib/format';
import { computeFairShareReference, formatQuotaPercent } from '../lib/quota';
import { TrendChart } from './TrendChart';
import { isMultiFamily } from '../lib/cycle';
import { FamilyMeter, hasQuotaTrack, remainingTone } from './ui/FamilyMeter';
import { computeQuotaBarSegments, QuotaBarLegend, QuotaShareBar } from './ui/QuotaShareBar';
import { OverlayShell } from './ui/OverlayShell';

interface MemberPoolsSectionProps {
  userColorToken: string;
  subscribedPoolCount: number;
  pools: UserPoolBadge[];
  compact: boolean;
  onSelectPool?: (poolId: number) => void;
}

export function MemberPoolsSection({
  userColorToken,
  subscribedPoolCount,
  pools,
  compact,
  onSelectPool,
}: MemberPoolsSectionProps) {
  if (pools.length === 0) return null;
  const userColor = memberColorVar(userColorToken);
  return (
    <div className="space-y-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="text-[12.5px] font-semibold text-[var(--secondary)] flex items-center gap-1.5">
          <Layers className="w-3.5 h-3.5 text-[var(--accent)]" />
          参与的订阅与额度占比（共 {subscribedPoolCount} 个订阅）
        </h4>
      </div>
      <div className="rounded-xl border border-[var(--separator)] divide-y divide-[var(--separator)]">
        {pools.map((p) => {
          const poolShare = p.pool_share ?? p.share;
          const pColor = memberColorVar(p.pool_color);
          const families = p.weekly_by_family ?? [];
          const multi = isMultiFamily(families);
          const hasWeeklyShare =
            !multi &&
            p.pool_id !== null &&
            p.weekly_quota_share != null &&
            families[0]?.cycle_state !== 'calendar_week';
          const fairShare =
            multi || (hasWeeklyShare && hasQuotaTrack(families[0]?.cycle_state))
              ? computeFairShareReference(p.pool_member_count)
              : null;
          const weeklySeg = hasWeeklyShare
            ? computeQuotaBarSegments(p.weekly_quota_share ?? 0, p.pool_weekly_used_fraction)
            : null;
          const multiHasOthers =
            multi &&
            families.some(
              (f) => hasQuotaTrack(f.cycle_state) && f.used_fraction - (f.user_share_of_quota ?? 0) > 0.0005
            );
          const showWeighted =
            p.cost_split_mode === 'weighted_usage' &&
            Math.abs((p.pool_cost_share ?? poolShare) - poolShare) > 0.005;
          return (
            <div key={p.pool_id ?? 'unassigned'} className="px-3.5 py-3 space-y-2.5 text-[12.5px]">
              <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
                <div className="flex items-center gap-2 min-w-0">
                  <span
                    className="w-2.5 h-2.5 rounded-full shrink-0"
                    style={{ backgroundColor: pColor }}
                  />
                  {p.pool_id !== null && onSelectPool ? (
                    <button
                      type="button"
                      onClick={() => onSelectPool(p.pool_id!)}
                      className="font-semibold text-[var(--fg)] hover:text-[var(--accent)] truncate cursor-pointer"
                    >
                      {p.pool_name}
                    </button>
                  ) : (
                    <span className="font-semibold text-[var(--fg)] truncate">{p.pool_name}</span>
                  )}
                  {p.plan_type && (
                    <span className="px-1.5 py-0.2 rounded bg-[var(--accent-soft)] text-[var(--accent)] text-[11px] font-medium uppercase shrink-0">
                      {planTypeLabel(p.plan_type)}
                    </span>
                  )}
                  {p.pool_member_count > 0 && (
                    <span className="text-[11px] text-[var(--faint)] shrink-0">
                      {p.pool_member_count}人拼
                    </span>
                  )}
                </div>
                <div className="flex flex-wrap items-baseline justify-end gap-x-2 gap-y-0.5 tabular-nums shrink-0">
                  {p.pool_id !== null ? (
                    <>
                      <span className="inline-flex items-baseline gap-1">
                        <span className="text-[11.5px] text-[var(--muted)]">占池已用</span>
                        <span className="text-[13.5px] font-semibold text-[var(--fg)]">
                          {formatPercent(poolShare, 1)}
                        </span>
                      </span>
                      <span
                        className="text-[11px] text-[var(--faint)]"
                        title={`本期本人 ${formatExact(p.usage.total_tokens)} / 全池已用 ${formatExact(p.pool_total_tokens)} Token`}
                      >
                        {formatTokens(p.usage.total_tokens, compact)} / {formatTokens(p.pool_total_tokens, compact)}
                      </span>
                    </>
                  ) : (
                    <>
                      <span className="text-[13px] font-semibold text-[var(--fg)]">待归池</span>
                      <span className="text-[11px] text-[var(--faint)]">
                        {formatTokens(p.usage.total_tokens, compact)}
                      </span>
                    </>
                  )}
                  {p.estimated_cost !== null && p.pool_monthly_cost !== null && p.pool_monthly_cost > 0 && (
                    <span className="text-[12px] font-medium text-[var(--accent)]">
                      {formatCurrency(p.estimated_cost, p.cost_currency)}
                    </span>
                  )}
                </div>
              </div>

              {p.pool_id !== null &&
                (multi ? (
                  <FamilyMeter items={families} color={userColor} fairShare={fairShare} drawer />
                ) : hasWeeklyShare && weeklySeg ? (
                  <QuotaShareBar
                    memberFraction={p.weekly_quota_share ?? 0}
                    poolUsedFraction={p.pool_weekly_used_fraction}
                    color={userColor}
                    fairShare={fairShare}
                    exhausted={families[0]?.cycle_state === 'exhausted'}
                    title={`本人占整周 ${formatQuotaPercent(p.weekly_quota_share)}${
                      weeklySeg.hasOthers ? ` · 同池他人 ${formatQuotaPercent(weeklySeg.others)}` : ''
                    } · 池周余 ${formatQuotaPercent(p.pool_weekly_remaining_fraction)}${
                      fairShare ? ` · ${fairShare.label}` : ''
                    }`}
                  />
                ) : (
                  <div
                    className="h-1.5 w-full rounded-full bg-[var(--segment-track)] overflow-hidden"
                    title={`占池已用 ${formatPercent(poolShare, 1)}（${formatExact(p.usage.total_tokens)} / ${formatExact(p.pool_total_tokens)} Token）`}
                  >
                    <div
                      className="h-full rounded-full fill-transition"
                      style={{
                        width: `${Math.min(Math.max(poolShare * 100, p.total_tokens > 0 ? 1.5 : 0), 100)}%`,
                        backgroundColor: userColor,
                      }}
                    />
                  </div>
                ))}

              {hasWeeklyShare && weeklySeg ? (
                <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-[11px] tabular-nums">
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                    <span className="inline-flex items-center gap-1.5 text-[var(--fg)] font-medium">
                      <span
                        aria-hidden="true"
                        className="w-2 h-2 rounded-full shrink-0"
                        style={{ backgroundColor: userColor }}
                      />
                      <span>本人占整周 {formatQuotaPercent(p.weekly_quota_share)}</span>
                    </span>
                    {weeklySeg.hasOthers && (
                      <span className="inline-flex items-center gap-1.5 text-[var(--muted)]">
                        <span
                          aria-hidden="true"
                          className="w-2 h-2 rounded-full shrink-0 bg-[var(--quota-others)]"
                        />
                        <span>同池他人 {formatQuotaPercent(weeklySeg.others)}</span>
                      </span>
                    )}
                    {fairShare && (
                      <span
                        className="inline-flex items-center gap-1.5 text-[var(--faint)]"
                        title={`${fairShare.participantCount} 人同拼 · 单人人均周额度参考 ${fairShare.pctText}`}
                      >
                        <svg
                          aria-hidden="true"
                          width="2"
                          height="10"
                          viewBox="0 0 2 10"
                          className="shrink-0 text-[var(--secondary)]/65"
                        >
                          <line
                            x1="1"
                            y1="0"
                            x2="1"
                            y2="10"
                            stroke="currentColor"
                            strokeWidth="1.5"
                            strokeDasharray="2.5 2"
                          />
                        </svg>
                        <span>{fairShare.label}</span>
                      </span>
                    )}
                  </div>
                  <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[var(--faint)]">
                    {p.pool_weekly_remaining_fraction != null && (
                      <span
                        className={
                          p.pool_weekly_remaining_fraction <= 0.4
                            ? remainingTone(p.pool_weekly_remaining_fraction * 100, false)
                            : 'text-[var(--muted)]'
                        }
                      >
                        池周余 {formatQuotaPercent(p.pool_weekly_remaining_fraction, 0)}
                      </span>
                    )}
                    {showWeighted && <span>加权 AA 占 {formatPercent(p.pool_cost_share)}</span>}
                    {p.pool_monthly_cost !== null && p.pool_monthly_cost > 0 && (
                      <span>池月费 {formatCurrency(p.pool_monthly_cost, p.cost_currency)}</span>
                    )}
                  </div>
                </div>
              ) : multi ? (
                <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-[11px] tabular-nums">
                  <QuotaBarLegend
                    memberLabel="本人占该类整周"
                    memberColor={userColor}
                    showOthers={multiHasOthers}
                    fairShare={fairShare}
                  />
                  {(showWeighted || (p.pool_monthly_cost !== null && p.pool_monthly_cost > 0)) && (
                    <div className="flex items-center gap-2 text-[var(--faint)]">
                      {showWeighted && <span>加权 AA 占 {formatPercent(p.pool_cost_share)}</span>}
                      {p.pool_monthly_cost !== null && p.pool_monthly_cost > 0 && (
                        <span>池月费 {formatCurrency(p.pool_monthly_cost, p.cost_currency)}</span>
                      )}
                    </div>
                  )}
                </div>
              ) : (
                (showWeighted || (p.pool_monthly_cost !== null && p.pool_monthly_cost > 0)) && (
                  <div className="flex flex-wrap items-center justify-end gap-2 text-[11px] text-[var(--faint)] tabular-nums">
                    {showWeighted && <span>加权 AA 占 {formatPercent(p.pool_cost_share)}</span>}
                    {p.pool_monthly_cost !== null && p.pool_monthly_cost > 0 && (
                      <span>池月费 {formatCurrency(p.pool_monthly_cost, p.cost_currency)}</span>
                    )}
                  </div>
                )
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

interface MemberDrawerProps {
  memberId: number | null;
  range: RangeKey;
  customFrom: string;
  customTo: string;
  source: SourceFilter;
  compact: boolean;
  nowMs: number;
  onClose: () => void;
  onSelectPool?: (poolId: number) => void;
}

export function MemberDrawer({
  memberId,
  range,
  customFrom,
  customTo,
  source,
  compact,
  nowMs,
  onClose,
  onSelectPool,
}: MemberDrawerProps) {
  const [detail, setDetail] = useState<UserDetailResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    // Keep the last detail while the drawer animates out; drop it when switching to someone else.
    if (memberId === null) return;
    setDetail((prev) => (prev && prev.user.id === memberId ? prev : null));
    let cancelled = false;
    setLoading(true);
    setError(null);
    api
      .getUserDetail(memberId, { range, source, from: customFrom, to: customTo })
      .then((res) => {
        if (!cancelled) setDetail(res);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof ApiError ? err.message : '加载使用人明细失败');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [memberId, range, source, customFrom, customTo]);



  const hasCosts =
    detail !== null && Object.keys(detail.user.estimated_costs_by_currency ?? {}).length > 0;

  return (
    <OverlayShell open={memberId !== null} onClose={onClose} widthClass="max-w-[580px]" ariaLabel="使用人详情">
        {/* Header */}
        <div className="px-5 py-4 border-b border-[var(--separator)] flex items-center justify-between gap-3 shrink-0">
          {detail ? (
            <div className="flex items-center gap-3 min-w-0">
              <div
                className="h-9 w-9 rounded-full flex items-center justify-center text-[13.5px] font-semibold text-white/95 dark:text-[#16161b] shrink-0"
                style={{ backgroundColor: memberColorVar(detail.user.color) }}
              >
                {memberInitial(detail.user.name)}
              </div>
              <div className="min-w-0">
                <div className="flex items-center gap-1.5">
                  <h3 className="text-[15px] font-semibold truncate">{detail.user.name}</h3>
                  {detail.user.subscribed_pool_count > 0 && (
                    <span className="px-1.5 py-0.5 rounded-md bg-[var(--accent-soft)] text-[var(--accent)] text-[11px] font-medium shrink-0">
                      拼了 {detail.user.subscribed_pool_count} 个订阅
                    </span>
                  )}
                </div>
                <p className="text-[12px] text-[var(--muted)] truncate">
                  {detail.devices.length} 台设备 · {detail.user.account_count} 个账号 · {detail.range.key === 'cycle' ? '本期' : `${detail.range.from} ~ ${detail.range.to}`}
                </p>
              </div>
            </div>
          ) : (
            <h3 className="text-[15px] font-semibold">使用人用量详情</h3>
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
            <div className="py-12 text-center text-[13px] text-[var(--muted)]">加载使用人明细中…</div>
          ) : error ? (
            <div className="p-4 rounded-xl bg-[var(--red-soft)] text-[var(--red)] text-[13px]">{error}</div>
          ) : detail ? (
            <>
              {/* Hero Totals */}
              <div className="rounded-xl border border-[var(--separator)] bg-[var(--bg)]/60 p-4 space-y-3">
                <div className="flex items-baseline justify-between gap-2 flex-wrap">
                  <span
                    className="text-[28px] font-semibold tracking-tight tabular-nums"
                    title={formatExact(detail.overall.total_tokens)}
                  >
                    {formatTokens(detail.overall.total_tokens, compact)}
                  </span>
                  <div className="flex items-center gap-3 tabular-nums text-[12px]">
                    {hasCosts && (
                      <span className="font-semibold text-[var(--accent)]">
                        预计 AA {formatMultiCurrency(detail.user.estimated_costs_by_currency)}
                      </span>
                    )}
                    <span className="text-[var(--muted)]">
                      缓存命中 {formatPercent(detail.overall.cache_share)}
                    </span>
                  </div>
                </div>
                <div className="flex flex-wrap gap-x-4 gap-y-1 text-[12px] text-[var(--muted)] tabular-nums">
                  <span>输入 {formatTokens(detail.overall.input_tokens, compact)}</span>
                  <span>输出 {formatTokens(detail.overall.output_tokens, compact)}</span>
                  <span>缓存 {formatTokens(detail.overall.cache_read_tokens, compact)}</span>
                  <span className="hidden sm:inline">·</span>
                  <span>{formatExact(detail.overall.responses)} 调用</span>
                  <span>{formatExact(detail.overall.tool_calls)} 工具</span>
                  <span>{formatExact(detail.overall.user_prompts)} 提问</span>
                </div>

                {(detail.user.daily_quota || detail.user.monthly_quota) && (
                  <div className="pt-2 border-t border-[var(--separator)] grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                    {detail.user.daily_quota && (
                      <div className="text-[12px] space-y-1">
                        <div className="flex justify-between tabular-nums">
                          <span className="text-[var(--muted)]">今日警戒</span>
                          <span
                            className={
                              detail.user.daily_quota.level === 'exceeded'
                                ? 'text-[var(--red)] font-medium'
                                : detail.user.daily_quota.level === 'warning'
                                ? 'text-[var(--amber)] font-medium'
                                : 'text-[var(--secondary)]'
                            }
                          >
                            {formatTokens(detail.user.daily_quota.used, compact)} /{' '}
                            {formatTokens(detail.user.daily_quota.limit, compact)}
                          </span>
                        </div>
                        <div className="h-1.5 rounded-full bg-[var(--segment-track)] overflow-hidden">
                          <div
                            className="h-full rounded-full"
                            style={{
                              width: `${Math.min(detail.user.daily_quota.ratio * 100, 100)}%`,
                              backgroundColor:
                                detail.user.daily_quota.level === 'exceeded'
                                  ? 'var(--red)'
                                  : detail.user.daily_quota.level === 'warning'
                                  ? 'var(--amber)'
                                  : 'var(--accent)',
                            }}
                          />
                        </div>
                      </div>
                    )}
                    {detail.user.monthly_quota && (
                      <div className="text-[12px] space-y-1">
                        <div className="flex justify-between tabular-nums">
                          <span className="text-[var(--muted)]">本月警戒</span>
                          <span
                            className={
                              detail.user.monthly_quota.level === 'exceeded'
                                ? 'text-[var(--red)] font-medium'
                                : detail.user.monthly_quota.level === 'warning'
                                ? 'text-[var(--amber)] font-medium'
                                : 'text-[var(--secondary)]'
                            }
                          >
                            {formatTokens(detail.user.monthly_quota.used, compact)} /{' '}
                            {formatTokens(detail.user.monthly_quota.limit, compact)}
                          </span>
                        </div>
                        <div className="h-1.5 rounded-full bg-[var(--segment-track)] overflow-hidden">
                          <div
                            className="h-full rounded-full"
                            style={{
                              width: `${Math.min(detail.user.monthly_quota.ratio * 100, 100)}%`,
                              backgroundColor:
                                detail.user.monthly_quota.level === 'exceeded'
                                  ? 'var(--red)'
                                  : detail.user.monthly_quota.level === 'warning'
                                  ? 'var(--amber)'
                                  : 'var(--accent)',
                            }}
                          />
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </div>

              {/* My Subscribed Pools & Share Inside Each Pool */}
              <MemberPoolsSection
                userColorToken={detail.user.color}
                subscribedPoolCount={detail.user.subscribed_pool_count}
                pools={detail.pools}
                compact={compact}
                onSelectPool={onSelectPool}
              />

              {/* Trend Chart */}
              <TrendChart
                series={detail.series}
                entities={detail.pools.map((p) => ({
                  key: p.pool_id !== null ? String(p.pool_id) : 'unassigned',
                  name: p.pool_name,
                  color: p.pool_color,
                }))}
                entityField="by_pool"
                entityStackLabel="按消耗池堆叠"
                compact={compact}
                allowEntityStack={detail.pools.length > 1}
                height={136}
              />

              {/* Accounts Used by this User */}
              {detail.accounts.length > 0 && (
                <div className="space-y-2.5">
                  <h4 className="text-[12.5px] font-semibold text-[var(--secondary)]">
                    使用过的账号（{detail.accounts.length} 个）
                  </h4>
                  <div className="rounded-xl border border-[var(--separator)] divide-y divide-[var(--separator)]">
                    {detail.accounts.map((acc) => (
                      <div
                        key={acc.account_id}
                        className="px-3.5 py-2 flex items-center justify-between gap-2 text-[12px]"
                      >
                        <div className="flex items-center gap-1.5 min-w-0 flex-wrap">
                          <span className="px-1.5 py-0.5 rounded bg-[var(--segment-track)] text-[11px] text-[var(--muted)] shrink-0">
                            {accountRoleLabel(acc.role)}
                          </span>
                          <span className="font-medium text-[var(--fg)] truncate">{acc.display_name}</span>
                          {acc.detected_tier_name && (
                            <span className="px-1.5 py-0.2 rounded bg-[var(--segment-track)] text-[11px] text-[var(--secondary)] shrink-0">
                              {acc.detected_tier_name}
                            </span>
                          )}
                          {acc.pool_name && (
                            <span className="text-[11px] text-[var(--faint)] truncate">· {acc.pool_name}</span>
                          )}
                        </div>
                        <div className="flex items-center gap-2 tabular-nums shrink-0">
                          <span className="font-medium">{formatTokens(acc.usage.total_tokens, compact)}</span>
                          <span className="text-[11px] text-[var(--muted)] w-11 text-right">
                            {formatPercent(acc.share)}
                          </span>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* User Devices */}
              <div className="space-y-2.5">
                <h4 className="text-[12.5px] font-semibold text-[var(--secondary)]">
                  名下设备（{detail.devices.length} 台）
                </h4>
                <div className="space-y-2">
                  {detail.devices.map((dev) => (
                    <div
                      key={dev.device_id}
                      className="rounded-xl border border-[var(--separator)] bg-[var(--bg)]/45 p-3.5 space-y-2"
                    >
                      <div className="flex items-start justify-between gap-2">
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
                              <span className="text-[13px] font-medium text-[var(--fg)] truncate">
                                {dev.display_name}
                              </span>
                              <span
                                className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[11px] ${
                                  dev.is_online
                                    ? 'bg-[var(--green-soft)] text-[var(--green)]'
                                    : 'bg-[var(--segment-track)] text-[var(--faint)]'
                                }`}
                              >
                                {dev.is_online ? '在线' : '离线'}
                              </span>
                            </div>
                            <p className="text-[11px] text-[var(--muted)] truncate flex items-center gap-1 mt-0.5">
                              {dev.is_manual_account && <Lock className="w-2.5 h-2.5 shrink-0 text-[var(--accent)]" />}
                              <span>{dev.account_email ?? '未识别账号'}</span>
                              {dev.pool_name && (
                                <span className="text-[var(--faint)]">· {dev.pool_name}</span>
                              )}
                            </p>
                            <p className="text-[11px] text-[var(--faint)] truncate">
                              {dev.hostname} · {dev.os_version} ({dev.arch}) · v{dev.client_version}
                            </p>
                          </div>
                        </div>
                        <div className="text-right tabular-nums shrink-0">
                          <div className="text-[13.5px] font-semibold">
                            {formatTokens(dev.usage.total_tokens, compact)}
                          </div>
                          <div className="text-[11px] text-[var(--faint)]">
                            {relativeTime(dev.last_received_at, nowMs)}
                          </div>
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--muted)] tabular-nums pt-1 border-t border-[var(--separator)]">
                        <span>
                          入 {formatTokens(dev.usage.input_tokens, compact)} · 出{' '}
                          {formatTokens(dev.usage.output_tokens, compact)} · 缓存{' '}
                          {formatPercent(dev.usage.cache_share)}
                        </span>
                        <span>
                          {formatExact(dev.usage.responses)} 调用 · {dev.file_count} 日志
                        </span>
                      </div>

                      {dev.read_failures > 0 && (
                        <div className="flex items-center gap-1.5 text-[11px] text-[var(--amber)]">
                          <AlertTriangle className="w-3.5 h-3.5" />
                          上次本地扫描有 {dev.read_failures} 个文件读取失败
                        </div>
                      )}
                      {dev.has_pre_window_history && dev.local_all_tokens !== null && (
                        <div className="flex items-center gap-1.5 text-[11px] text-[var(--faint)]">
                          <Info className="w-3.5 h-3.5" />
                          该设备本地累计历史为 {formatTokens(dev.local_all_tokens, compact)}（含接入前 90 天以上旧日志）
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </div>

              {/* Models */}
              {detail.models.length > 0 && (
                <div className="space-y-2.5">
                  <h4 className="text-[12.5px] font-semibold text-[var(--secondary)]">模型偏好</h4>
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
            </>
          ) : null}
        </div>
    </OverlayShell>
  );
}
