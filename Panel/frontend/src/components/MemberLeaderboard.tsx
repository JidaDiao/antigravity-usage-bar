import { AlertTriangle, ChevronRight, Layers, Plug, Sparkles, Users } from 'lucide-react';
import type {
  CostCurrency,
  QuotaStatus,
  UnassignedDevicesSummary,
  UserOverviewItem,
  ViewMode,
} from '../types/api';
import {
  detectModelFamily,
  familyColorVar,
  formatCurrency,
  formatExact,
  formatPercent,
  formatTokens,
  memberColorVar,
  memberInitial,
  relativeTime,
} from '../lib/format';

interface MemberLeaderboardProps {
  users: UserOverviewItem[];
  unassignedDevices: UnassignedDevicesSummary | null;
  poolCount: number;
  viewMode: ViewMode;
  compact: boolean;
  showCost: boolean;
  costCurrency: CostCurrency;
  nowMs: number;
  onViewModeChange: (mode: ViewMode) => void;
  onSelectUser: (userId: number) => void;
  onOpenSetup: () => void;
  onOpenAdminDevices: () => void;
}

function QuotaPill({ label, quota }: { label: string; quota: QuotaStatus | null }) {
  if (!quota || quota.level === 'ok') return null;
  const exceeded = quota.level === 'exceeded';
  return (
    <span
      className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded-md text-[10.5px] font-medium tabular-nums ${
        exceeded
          ? 'bg-[var(--red-soft)] text-[var(--red)]'
          : 'bg-[var(--amber-soft)] text-[var(--amber)]'
      }`}
    >
      <AlertTriangle className="w-2.5 h-2.5" />
      {label} {Math.round(quota.ratio * 100)}%
    </span>
  );
}

export function MemberLeaderboard({
  users,
  unassignedDevices,
  poolCount,
  viewMode,
  compact,
  showCost,
  costCurrency,
  nowMs,
  onViewModeChange,
  onSelectUser,
  onOpenSetup,
  onOpenAdminDevices,
}: MemberLeaderboardProps) {
  const isEmpty = users.length === 0 && !unassignedDevices;

  return (
    <section className="panel-card overflow-hidden">
      <div className="px-5 py-4 border-b border-[var(--separator)] flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-[14px] font-semibold tracking-tight">使用人用量排行</h2>
          <p className="text-[12px] text-[var(--muted)]">
            按设备归属人聚合（与登录账号彻底解耦），单人多机跨主/子账号自动汇总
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
            按使用人 ({users.length})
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
            按主账号池 ({poolCount})
          </button>
        </div>
      </div>

      {isEmpty ? (
        <div className="px-6 py-12 flex flex-col items-center text-center gap-3">
          <div className="h-11 w-11 rounded-2xl bg-[var(--accent-soft)] text-[var(--accent)] flex items-center justify-center">
            <Sparkles className="w-5 h-5" />
          </div>
          <div className="space-y-1 max-w-md">
            <h3 className="text-[14.5px] font-semibold">还没有收到任何设备的用量上报</h3>
            <p className="text-[12.5px] text-[var(--muted)]">
              在成员的 macOS Antigravity Usage Bar 或 Linux <code>agy-usage</code> 中导入本面板推送配置，设备上报后即可在管理后台认领归属人。
            </p>
          </div>
          <button
            type="button"
            onClick={onOpenSetup}
            className="mt-1 h-9 px-4 rounded-lg bg-[var(--accent)] text-[var(--accent-fg)] text-[13px] font-medium inline-flex items-center gap-1.5 hover:opacity-92 transition-opacity cursor-pointer"
          >
            <Plug className="w-3.5 h-3.5" />
            打开一键接入指引
          </button>
        </div>
      ) : (
        <div className="divide-y divide-[var(--separator)]">
          {users.map((user, index) => {
            const total = user.usage.total_tokens;
            const inpPct = total > 0 ? (user.usage.input_tokens / total) * 100 : 0;
            const outPct = total > 0 ? (user.usage.output_tokens / total) * 100 : 0;
            const cachePct = total > 0 ? (user.usage.cache_read_tokens / total) * 100 : 0;
            const topModel = user.top_models[0];
            const colorCss = memberColorVar(user.color);

            return (
              <button
                key={user.id}
                type="button"
                onClick={() => onSelectUser(user.id)}
                className="w-full text-left px-5 py-3.5 hover:bg-[var(--hover)] transition-colors cursor-pointer group"
              >
                <div className="flex flex-col md:flex-row md:items-center gap-3 md:gap-4">
                  {/* Rank + Avatar + Identity */}
                  <div className="flex items-center gap-3 min-w-0 md:w-[260px] shrink-0">
                    <span
                      className={`w-5 text-[12px] font-semibold tabular-nums shrink-0 ${
                        index === 0 ? 'text-[var(--accent)]' : 'text-[var(--faint)]'
                      }`}
                    >
                      #{index + 1}
                    </span>

                    <div className="relative shrink-0">
                      <div
                        className="h-9 w-9 rounded-full flex items-center justify-center text-[13px] font-semibold text-white/95 dark:text-[#16161b]"
                        style={{ backgroundColor: colorCss }}
                      >
                        {memberInitial(user.name)}
                      </div>
                      <span
                        className={`absolute -bottom-0.5 -right-0.5 w-3 h-3 rounded-full border-2 border-[var(--card)] ${
                          user.is_online ? 'bg-[var(--green)]' : 'bg-[var(--faint)]/60'
                        }`}
                        title={
                          user.is_online
                            ? `${user.online_device_count}/${user.device_count} 台设备在线`
                            : `离线 · 最近上报 ${relativeTime(user.last_seen_at, nowMs)}`
                        }
                      />
                    </div>

                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5 flex-wrap">
                        <span className="text-[13.5px] font-semibold text-[var(--fg)] truncate">
                          {user.name}
                        </span>
                        <QuotaPill label="日" quota={user.daily_quota} />
                        <QuotaPill label="月" quota={user.monthly_quota} />
                      </div>
                      <div className="flex items-center gap-1.5 text-[11.5px] text-[var(--muted)] flex-wrap mt-0.5">
                        <span className="tabular-nums shrink-0">
                          {user.online_device_count}/{user.device_count} 台设备
                        </span>
                        {user.account_count > 0 && (
                          <>
                            <span className="text-[var(--faint)]">·</span>
                            <span className="tabular-nums shrink-0">{user.account_count} 账号</span>
                          </>
                        )}
                        {user.pools.slice(0, 2).map((p) => (
                          <span
                            key={p.pool_id ?? 'unassigned'}
                            className="inline-flex items-center gap-1 px-1.5 py-0.2 rounded bg-[var(--segment-track)] text-[10.5px] text-[var(--secondary)] truncate max-w-[110px]"
                          >
                            <span
                              className="w-1.5 h-1.5 rounded-full shrink-0"
                              style={{ backgroundColor: memberColorVar(p.pool_color) }}
                            />
                            <span className="truncate">{p.pool_name}</span>
                          </span>
                        ))}
                      </div>
                    </div>
                  </div>

                  {/* Share Progress & Composition */}
                  <div className="flex-1 min-w-0 space-y-1.5">
                    <div className="flex items-center justify-between gap-2 text-[12px] tabular-nums">
                      <div className="flex items-center gap-2 min-w-0">
                        <span
                          className="text-[14.5px] font-semibold text-[var(--fg)]"
                          title={`精确总计：${formatExact(total)} Token`}
                        >
                          {formatTokens(total, compact)}
                        </span>
                        <span className="text-[11.5px] font-medium px-1.5 py-0.5 rounded bg-[var(--segment-track)] text-[var(--secondary)]">
                          占比 {formatPercent(user.share)}
                        </span>
                      </div>
                      <div className="flex items-center gap-2 text-[11.5px] text-[var(--muted)] shrink-0">
                        <span>缓存 {formatPercent(user.usage.cache_share)}</span>
                        <span className="hidden sm:inline text-[var(--faint)]">·</span>
                        <span className="hidden sm:inline">
                          {formatExact(user.usage.responses)} 调用 / {formatExact(user.usage.tool_calls)} 工具
                        </span>
                      </div>
                    </div>

                    <div className="h-2 w-full rounded-full bg-[var(--segment-track)] overflow-hidden">
                      <div
                        className="h-full rounded-full transition-all duration-300"
                        style={{
                          width: `${Math.max(user.share * 100, total > 0 ? 1.2 : 0)}%`,
                          backgroundColor: colorCss,
                        }}
                      />
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--faint)]">
                      <div className="flex items-center gap-2">
                        <div className="w-16 h-1 rounded-full bg-[var(--segment-track)] overflow-hidden flex">
                          {total > 0 && (
                            <>
                              <div style={{ width: `${inpPct}%`, backgroundColor: 'var(--tok-input)' }} />
                              <div style={{ width: `${outPct}%`, backgroundColor: 'var(--tok-output)' }} />
                              <div style={{ width: `${cachePct}%`, backgroundColor: 'var(--tok-cache)' }} />
                            </>
                          )}
                        </div>
                        <span className="tabular-nums">
                          入 {formatTokens(user.usage.input_tokens, compact)} · 出{' '}
                          {formatTokens(user.usage.output_tokens, compact)}
                        </span>
                      </div>

                      {topModel && (
                        <span className="inline-flex items-center gap-1.5 text-[var(--muted)] truncate max-w-[200px]">
                          <span
                            className="w-1.5 h-1.5 rounded-full shrink-0"
                            style={{
                              backgroundColor: familyColorVar(
                                detectModelFamily(topModel.model, topModel.display_name)
                              ),
                            }}
                          />
                          <span className="truncate">{topModel.display_name}</span>
                        </span>
                      )}
                    </div>
                  </div>

                  {/* Optional AA Cost Share + Chevron */}
                  <div className="flex items-center justify-between md:justify-end gap-3 md:w-[130px] shrink-0">
                    {showCost && user.estimated_cost !== null ? (
                      <div className="text-left md:text-right tabular-nums">
                        <div className="text-[14px] font-semibold text-[var(--fg)]">
                          {formatCurrency(user.estimated_cost, costCurrency)}
                        </div>
                        <div className="text-[11px] text-[var(--faint)]">
                          AA {formatPercent(user.cost_share)}
                        </div>
                      </div>
                    ) : (
                      <div className="text-left md:text-right text-[11.5px] text-[var(--faint)] tabular-nums">
                        {relativeTime(user.last_seen_at, nowMs)}
                      </div>
                    )}
                    <ChevronRight className="w-4 h-4 text-[var(--faint)] group-hover:text-[var(--fg)] group-hover:translate-x-0.5 transition-all shrink-0" />
                  </div>
                </div>
              </button>
            );
          })}

          {/* Unassigned Devices Summary Row */}
          {unassignedDevices && (
            <div className="px-5 py-3.5 bg-[var(--amber-soft)]/25 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <span className="w-2.5 h-2.5 rounded-full bg-[var(--amber)] shrink-0" />
                  <span className="text-[13.5px] font-semibold text-[var(--amber)]">
                    待分配设备（{unassignedDevices.device_count} 台）
                  </span>
                  <span className="text-[11.5px] text-[var(--muted)] tabular-nums">
                    {unassignedDevices.online_device_count} 在线
                  </span>
                </div>
                <p className="text-[11.5px] text-[var(--muted)] mt-0.5">
                  新接入设备默认进入待分配队列，避免按邮箱自动拆分成员；请认领给对应使用人
                </p>
              </div>
              <div className="flex items-center gap-3 shrink-0 tabular-nums">
                <div className="text-right">
                  <div className="text-[14px] font-semibold text-[var(--fg)]">
                    {formatTokens(unassignedDevices.usage.total_tokens, compact)}
                  </div>
                  <div className="text-[11px] text-[var(--muted)]">
                    占比 {formatPercent(unassignedDevices.share)}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={onOpenAdminDevices}
                  className="h-7 px-2.5 rounded-md border border-[var(--amber)]/40 bg-[var(--card)] text-[11.5px] text-[var(--amber)] font-medium hover:bg-[var(--amber-soft)] cursor-pointer"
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
