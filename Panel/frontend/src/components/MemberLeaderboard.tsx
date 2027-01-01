import { useRef } from 'react';
import { AlertTriangle, ChevronRight, Layers, Plug, Sparkles, Users } from 'lucide-react';
import type {
  CostCurrency,
  QuotaStatus,
  RangeKey,
  UnassignedDevicesSummary,
  UserOverviewItem,
  ViewMode,
} from '../types/api';
import {
  detectModelFamily,
  familyColorVar,
  formatCurrency,
  formatExact,
  formatMultiCurrency,
  formatPercent,
  formatTokens,
  memberColorVar,
  memberInitial,
  relativeTime,
} from '../lib/format';
import { computeFairShareReference, formatQuotaPercent } from '../lib/quota';
import { isMultiFamily } from '../lib/cycle';
import { FamilyMeter, hasQuotaTrack } from './ui/FamilyMeter';
import { FamilyShareDots } from './ui/FamilyShareDots';
import { useFlip } from '../lib/motion';
import { computeQuotaBarSegments, QuotaBarLegend, QuotaShareBar } from './ui/QuotaShareBar';
import { SegmentedControl } from './ui/SegmentedControl';

interface MemberLeaderboardProps {
  users: UserOverviewItem[];
  unassignedDevices: UnassignedDevicesSummary | null;
  poolCount: number;
  viewMode: ViewMode;
  range: RangeKey;
  compact: boolean;
  showCost: boolean;
  costCurrency: CostCurrency;
  nowMs: number;
  onViewModeChange: (mode: ViewMode) => void;
  onSelectUser: (userId: number) => void;
  onSelectPool: (poolId: number) => void;
  onOpenSetup: () => void;
  onOpenAdminDevices: () => void;
}

function QuotaPill({ label, quota }: { label: string; quota: QuotaStatus | null }) {
  if (!quota || quota.level === 'ok') return null;
  const exceeded = quota.level === 'exceeded';
  return (
    <span
      className={`inline-flex items-center gap-1 px-1.5 py-[1px] rounded-md text-[11px] font-semibold tabular-nums ${
        exceeded ? 'bg-[var(--red-soft)] text-[var(--red)]' : 'bg-[var(--amber-soft)] text-[var(--amber)]'
      }`}
      title={`${label}警戒线已用 ${formatExact(quota.used)} / ${formatExact(quota.limit)}`}
    >
      <AlertTriangle className="w-3 h-3" />
      {label} {Math.round(quota.ratio * 100)}%
    </span>
  );
}

export function ViewModeToggle({
  viewMode,
  userCount,
  poolCount,
  onChange,
}: {
  viewMode: ViewMode;
  userCount: number;
  poolCount: number;
  onChange: (mode: ViewMode) => void;
}) {
  return (
    <SegmentedControl
      ariaLabel="统计视角"
      size="sm"
      value={viewMode}
      onChange={onChange}
      options={[
        { key: 'users', label: `按使用人 ${userCount}`, icon: <Users className="w-3.5 h-3.5" />, title: '快捷键 V' },
        { key: 'pools', label: `按订阅池 ${poolCount}`, icon: <Layers className="w-3.5 h-3.5" />, title: '快捷键 V' },
      ]}
    />
  );
}

export function MemberLeaderboard({
  users,
  unassignedDevices,
  poolCount,
  viewMode,
  range,
  compact,
  showCost,
  costCurrency,
  nowMs,
  onViewModeChange,
  onSelectUser,
  onSelectPool,
  onOpenSetup,
  onOpenAdminDevices,
}: MemberLeaderboardProps) {
  const isEmpty = users.length === 0 && !unassignedDevices;
  const listRef = useRef<HTMLDivElement>(null);
  useFlip(listRef, users.map((u) => u.id).join(','));
  const maxTotal = users.reduce((m, u) => Math.max(m, u.usage.total_tokens), 0);
  const weeklyRows = users.map((user) => {
    if (range !== 'week' && range !== 'cycle') return null;
    const assigned = user.pools.filter((p) => p.pool_id !== null);
    if (assigned.length !== 1 || user.pools.some((p) => p.pool_id === null && p.total_tokens > 0)) return null;
    const pool = assigned[0];
    const families = pool.weekly_by_family ?? [];
    const multi = isMultiFamily(families);
    if (!multi && (pool.weekly_quota_share == null || families[0]?.cycle_state === 'calendar_week')) return null;
    const hasTick = families.length === 0 || families.some((f) => f.user_share_of_quota != null && hasQuotaTrack(f.cycle_state));
    return { pool, multi, families, fairShare: hasTick ? computeFairShareReference(pool.pool_member_count) : null };
  });
  const hasWeeklyQuotaBar = weeklyRows.some((row) => row !== null);
  const hasFairShareBar = weeklyRows.some((row) => row?.fairShare);
  const hasOthersSegment = weeklyRows.some((row) => {
    if (!row) return false;
    if (row.multi) {
      return row.families.some(
        (f) => hasQuotaTrack(f.cycle_state) && f.used_fraction - (f.user_share_of_quota ?? 0) > 0.0005
      );
    }
    return computeQuotaBarSegments(row.pool.weekly_quota_share ?? 0, row.pool.pool_weekly_used_fraction).hasOthers;
  });

  return (
    <section className="panel-card overflow-hidden anim-rise" style={{ ['--i' as string]: 3 }}>
      <div className="px-5 pt-4 pb-3 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="section-title">谁用了多少</h2>
          <p className="text-[12px] text-[var(--faint)] mt-0.5">
            按本期 Token 排序 · 百分比为占全组本期总用量，点一行看个人明细
          </p>
          {hasWeeklyQuotaBar && (
            <div className="mt-1.5">
              <QuotaBarLegend
                memberLabel="彩色 = 本人占整周"
                showOthers={hasOthersSegment}
                genericFairShareLabel={hasFairShareBar ? '虚线为人均周额度参考' : undefined}
              />
            </div>
          )}
        </div>
        <ViewModeToggle viewMode={viewMode} userCount={users.length} poolCount={poolCount} onChange={onViewModeChange} />
      </div>

      {isEmpty ? (
        <div className="px-6 py-14 flex flex-col items-center text-center gap-3 border-t border-[var(--separator)]">
          <div className="h-12 w-12 rounded-[16px] bg-[var(--accent-soft)] text-[var(--accent)] flex items-center justify-center">
            <Sparkles className="w-5 h-5" />
          </div>
          <div className="space-y-1 max-w-md">
            <h3 className="text-[15px] font-semibold">还没有设备上报用量</h3>
            <p className="text-[13px] text-[var(--muted)] leading-relaxed">
              在成员的 macOS Antigravity Usage Bar 或 Linux <code>agy-usage</code> 里导入本面板的推送配置，设备上报后就能在管理里认领给对应的人。
            </p>
          </div>
          <button
            type="button"
            onClick={onOpenSetup}
            className="press mt-1 h-10 px-4 rounded-[12px] bg-[var(--fg)] text-[var(--bg)] text-[13px] font-semibold inline-flex items-center gap-1.5 cursor-pointer"
          >
            <Plug className="w-4 h-4" />
            打开一键接入指引
          </button>
        </div>
      ) : (
        <div ref={listRef} className="border-t border-[var(--separator)] divide-y divide-[var(--separator)]">
          {users.map((user, index) => {
            const total = user.usage.total_tokens;
            const topModel = user.top_models[0];
            const colorCss = memberColorVar(user.color);
            const hasMultiCurrCost = Object.keys(user.estimated_costs_by_currency ?? {}).length > 0;
            const formattedUserCost = hasMultiCurrCost
              ? formatMultiCurrency(user.estimated_costs_by_currency)
              : showCost && user.estimated_cost !== null
              ? formatCurrency(user.estimated_cost, costCurrency)
              : null;
            const relWidth = maxTotal > 0 ? (total / maxTotal) * 100 : 0;
            const weekly = weeklyRows[index];
            const singleWeeklyPool = weekly && !weekly.multi ? weekly.pool : null;
            const fairShare = weekly?.fairShare ?? null;

            return (
              <div
                key={user.id}
                data-flip-key={user.id}
                role="button"
                tabIndex={0}
                onClick={() => onSelectUser(user.id)}
                onKeyDown={(e) => {
                  if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) {
                    e.preventDefault();
                    onSelectUser(user.id);
                  }
                }}
                className="group relative px-5 py-4 cursor-pointer transition-colors duration-200 hover:bg-[var(--hover)] focus-visible:bg-[var(--hover)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[var(--accent)] bg-[var(--card)]"
              >
                <div className="flex items-start gap-3.5">
                  <span
                    className={`hidden sm:block w-5 pt-2.5 text-[12px] font-semibold tabular-nums text-right shrink-0 ${
                      index === 0 ? 'text-[var(--fg)]' : 'text-[var(--faint)]'
                    }`}
                  >
                    {index + 1}
                  </span>

                  <div className="relative shrink-0">
                    <div
                      className="h-10 w-10 rounded-full flex items-center justify-center text-[14px] font-semibold text-white dark:text-[#17161a]"
                      style={{ backgroundColor: colorCss }}
                    >
                      {memberInitial(user.name)}
                    </div>
                    <span
                      className={`absolute -bottom-0.5 -right-0.5 w-3 h-3 rounded-full ring-2 ring-[var(--card)] ${
                        user.is_online ? 'bg-[var(--green)] online-dot' : 'bg-[var(--faint)]/60'
                      }`}
                      title={
                        user.is_online
                          ? `${user.online_device_count}/${user.device_count} 台设备在线`
                          : `离线 · 最近上报 ${relativeTime(user.last_seen_at, nowMs)}`
                      }
                    />
                  </div>

                  <div className="flex-1 min-w-0 space-y-2.5">
                    {/* Identity + totals */}
                    <div className="flex items-start justify-between gap-3">
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5 flex-wrap">
                          <span className="text-[14.5px] font-semibold text-[var(--fg)] truncate">{user.name}</span>
                          <QuotaPill label="日" quota={user.daily_quota} />
                          <QuotaPill label="月" quota={user.monthly_quota} />
                        </div>
                        <div className="mt-0.5 flex items-center gap-1.5 text-[12px] text-[var(--muted)] flex-wrap">
                          <span className="tabular-nums">
                            {user.is_online
                              ? `${user.online_device_count}/${user.device_count} 台在线`
                              : `${relativeTime(user.last_seen_at, nowMs)}活跃`}
                          </span>
                          {user.account_count > 0 && (
                            <>
                              <span className="text-[var(--faint)]">·</span>
                              <span className="tabular-nums">{user.account_count} 个账号</span>
                            </>
                          )}
                          {topModel && (
                            <>
                              <span className="text-[var(--faint)]">·</span>
                              <span className="inline-flex items-center gap-1 min-w-0">
                                <span
                                  className="w-1.5 h-1.5 rounded-full shrink-0"
                                  style={{
                                    backgroundColor: familyColorVar(detectModelFamily(topModel.model, topModel.display_name)),
                                  }}
                                />
                                <span className="truncate max-w-[150px]">常用 {topModel.display_name}</span>
                              </span>
                            </>
                          )}
                        </div>
                      </div>

                      <div className="text-right tabular-nums shrink-0 max-w-[60%] sm:max-w-none flex items-start gap-1.5">
                        <div>
                          <div
                            className="text-[16px] font-semibold text-[var(--fg)] leading-tight"
                            title={`精确值：${formatExact(total)} Token`}
                          >
                            {formatTokens(total, compact)}
                          </div>
                          <div className="text-[12px] text-[var(--muted)] mt-0.5">
                            <span className="font-semibold text-[var(--fg)]">占总用量 {formatPercent(user.share, 1)}</span>
                            {formattedUserCost && (
                              <span className="ml-1.5 text-[var(--accent)]" title="各订阅池预计 AA 合计">
                                · {formattedUserCost}
                              </span>
                            )}
                            {range === 'cycle' && singleWeeklyPool && (
                              <span className="ml-1.5 text-[var(--muted)]">
                                · 占整周 {formatQuotaPercent(singleWeeklyPool.weekly_quota_share, 0)}
                              </span>
                            )}
                          </div>
                        </div>
                        <ChevronRight className="w-4 h-4 mt-1 text-[var(--faint)] transition-transform duration-200 group-hover:translate-x-0.5 group-hover:text-[var(--fg)]" />
                      </div>
                    </div>

                    {/* Full weekly quota bar (when user maps cleanly to one weekly pool) or trackless rank comparison bar */}
                    {weekly?.multi ? (
                      <FamilyMeter items={weekly.families} color={colorCss} fairShare={fairShare} />
                    ) : range === 'cycle' && !singleWeeklyPool ? (
                      <div
                        className="h-1.5 w-full rounded-full bg-[var(--segment-track)] overflow-hidden"
                        title={`占总用量 ${formatPercent(user.share, 1)} · ${formatExact(total)} Token`}
                      >
                        <div
                          className="h-full rounded-full fill-transition"
                          style={{ width: `${Math.max(user.share * 100, total > 0 ? 1.5 : 0)}%`, backgroundColor: colorCss }}
                        />
                      </div>
                    ) : singleWeeklyPool !== null ? (
                      (() => {
                        const userQuotaShare = singleWeeklyPool.weekly_quota_share!;
                        const seg = computeQuotaBarSegments(
                          userQuotaShare,
                          singleWeeklyPool.pool_weekly_used_fraction
                        );
                        return (
                          <QuotaShareBar
                            memberFraction={userQuotaShare}
                            poolUsedFraction={singleWeeklyPool.pool_weekly_used_fraction}
                            color={colorCss}
                            fairShare={fairShare}
                            exhausted={singleWeeklyPool.weekly_by_family?.[0]?.cycle_state === 'exhausted'}
                            title={`本人占整周 ${formatQuotaPercent(userQuotaShare)}${
                              seg.hasOthers ? ` · 同池他人 ${formatQuotaPercent(seg.others)}` : ''
                            } · 池周余 ${formatQuotaPercent(singleWeeklyPool.pool_weekly_remaining_fraction)}${
                              fairShare ? ` · ${fairShare.label}` : ''
                            }`}
                          />
                        );
                      })()
                    ) : (
                      <div
                        className="h-1.5 w-full overflow-hidden"
                        title="按本期消耗量相对排名对比（非配额上限）"
                      >
                        <div
                          className="h-full rounded-full fill-transition"
                          style={{ width: `${Math.max(relWidth, total > 0 ? 1.5 : 0)}%`, backgroundColor: colorCss }}
                        />
                      </div>
                    )}

                    {/* Per-pool share chips */}
                    {user.pools.length > 0 && (
                      <div className="flex flex-wrap gap-1.5">
                        {user.pools.map((p) => {
                          const poolShare = p.pool_share ?? p.share;
                          const chipFairShare = computeFairShareReference(p.pool_member_count);
                          const multi = isMultiFamily(p.weekly_by_family);
                          const hasWeeklyShare = !multi && p.pool_id !== null && p.weekly_quota_share != null
                            && p.weekly_by_family?.[0]?.cycle_state !== 'calendar_week';
                          const showWeightedHint =
                            p.cost_split_mode === 'weighted_usage' &&
                            Math.abs((p.pool_cost_share ?? poolShare) - poolShare) > 0.005;
                          const title =
                            p.pool_id !== null
                              ? hasWeeklyShare
                                ? `${p.pool_name}：池内 ${formatPercent(poolShare, 1)} · 占整周额度 ${formatQuotaPercent(p.weekly_quota_share)}（全池周已用 ${formatQuotaPercent(p.pool_weekly_used_fraction)}，余 ${formatQuotaPercent(p.pool_weekly_remaining_fraction)}${chipFairShare ? `，${chipFairShare.label}` : ''}）· ${formatExact(p.total_tokens)} Token${showWeightedHint ? ` · 加权 AA 占 ${formatPercent(p.pool_cost_share)}` : ''}`
                                : `${p.pool_name}：池内 ${formatPercent(poolShare, 1)} · ${formatExact(p.total_tokens)} Token${showWeightedHint ? ` · 加权 AA 占 ${formatPercent(p.pool_cost_share)}` : ''}`
                              : `待归池账号消耗 ${formatExact(p.total_tokens)} Token`;
                          const cost =
                            p.estimated_cost !== null && p.pool_monthly_cost !== null && p.pool_monthly_cost > 0
                              ? formatCurrency(p.estimated_cost, p.cost_currency)
                              : null;
                          const content = (
                            <>
                              <span
                                className="w-2 h-2 rounded-full shrink-0"
                                style={{ backgroundColor: p.pool_id !== null ? memberColorVar(p.pool_color) : 'var(--amber)' }}
                              />
                              <span className="truncate max-w-[140px]">{p.pool_id !== null ? p.pool_name : '待归池账号'}</span>
                              {p.pool_id !== null ? (
                                multi && p.weekly_by_family && (range === 'week' || range === 'cycle') ? (
                                  <>
                                    <span className="font-semibold text-[var(--fg)]">池内 {formatPercent(poolShare, 1)}</span>
                                    <FamilyShareDots source={p.weekly_by_family} />
                                  </>
                                ) : hasWeeklyShare ? (
                                  range === 'week' || range === 'cycle' ? (
                                    <>
                                      <span className="font-semibold text-[var(--fg)]">池内 {formatPercent(poolShare, 1)}</span>
                                      <span className="text-[var(--muted)]">· 占整周 {formatQuotaPercent(p.weekly_quota_share, 0)}</span>
                                    </>
                                  ) : (
                                    <>
                                      <span className="font-semibold text-[var(--fg)]">
                                        {formatTokens(p.total_tokens, compact)}
                                      </span>
                                      <span className="text-[var(--muted)]">
                                        · 池内 {formatPercent(poolShare, 1)}
                                      </span>
                                    </>
                                  )
                                ) : (
                                  <>
                                    <span className="font-semibold text-[var(--fg)]">
                                      {formatTokens(p.total_tokens, compact)}
                                    </span>
                                    <span className="text-[var(--muted)]">
                                      池内 {formatPercent(poolShare, 1)}
                                    </span>
                                  </>
                                )
                              ) : (
                                <span className="font-semibold text-[var(--fg)]">
                                  {formatTokens(p.total_tokens, compact)}
                                </span>
                              )}
                              {cost && <span className="text-[var(--accent)] font-medium">{cost}</span>}
                            </>
                          );
                          return p.pool_id !== null ? (
                            <button
                              key={p.pool_id}
                              type="button"
                              title={title}
                              onClick={(e) => {
                                e.stopPropagation();
                                onSelectPool(p.pool_id!);
                              }}
                              className="press inline-flex whitespace-nowrap items-center gap-1.5 h-7 px-2.5 rounded-full bg-[var(--bg-tint)] text-[12px] text-[var(--secondary)] tabular-nums hover:bg-[var(--segment-track)] cursor-pointer max-w-full"
                            >
                              {content}
                            </button>
                          ) : (
                            <span
                              key="unassigned"
                              title={title}
                              className="inline-flex items-center gap-1.5 h-7 px-2.5 rounded-full bg-[var(--amber-soft)] text-[12px] text-[var(--amber)] tabular-nums max-w-full"
                            >
                              {content}
                            </span>
                          );
                        })}
                      </div>
                    )}
                  </div>
                </div>
              </div>
            );
          })}

          {unassignedDevices && (
            <div className="px-5 py-4 bg-[var(--amber-soft)]/40 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <span className="w-2.5 h-2.5 rounded-full bg-[var(--amber)] shrink-0" />
                  <span className="text-[14px] font-semibold text-[var(--amber)]">
                    {unassignedDevices.device_count} 台设备还没认领
                  </span>
                  <span className="text-[12px] text-[var(--muted)] tabular-nums">
                    {unassignedDevices.online_device_count} 台在线
                  </span>
                </div>
                <p className="text-[12.5px] text-[var(--muted)] mt-1 leading-relaxed">
                  新设备会先放在这里；认领给使用人后，它的用量就算到那个人头上。
                </p>
              </div>
              <div className="flex items-center gap-3 shrink-0 tabular-nums">
                <div className="text-right">
                  <div className="text-[15px] font-semibold text-[var(--fg)]">
                    {formatTokens(unassignedDevices.usage.total_tokens, compact)}
                  </div>
                  <div className="text-[12px] text-[var(--muted)]">占总用量 {formatPercent(unassignedDevices.share, 1)}</div>
                </div>
                <button
                  type="button"
                  onClick={onOpenAdminDevices}
                  className="press h-8 px-3 rounded-[10px] bg-[var(--fg)] text-[var(--bg)] text-[12.5px] font-semibold cursor-pointer"
                >
                  去认领
                </button>
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
