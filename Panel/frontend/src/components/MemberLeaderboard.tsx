import { AlertTriangle, ChevronRight, Plug, Sparkles } from 'lucide-react';
import type { CostCurrency, MemberOverviewItem, QuotaStatus } from '../types/api';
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
  members: MemberOverviewItem[];
  compact: boolean;
  showCost: boolean;
  costCurrency: CostCurrency;
  nowMs: number;
  onSelectMember: (memberId: number) => void;
  onOpenSetup: () => void;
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
  members,
  compact,
  showCost,
  costCurrency,
  nowMs,
  onSelectMember,
  onOpenSetup,
}: MemberLeaderboardProps) {
  return (
    <section className="panel-card overflow-hidden">
      <div className="px-5 py-4 border-b border-[var(--separator)] flex items-center justify-between gap-3">
        <div>
          <h2 className="text-[14px] font-semibold tracking-tight">拼车成员用量排行</h2>
          <p className="text-[12px] text-[var(--muted)]">
            按登录邮箱自动合并同一车友的 Mac 与 Linux 多台设备，点击成员查看名下设备明细
          </p>
        </div>
        <span className="text-[12px] text-[var(--faint)] tabular-nums shrink-0">
          共 {members.length} 位成员
        </span>
      </div>

      {members.length === 0 ? (
        <div className="px-6 py-12 flex flex-col items-center text-center gap-3">
          <div className="h-11 w-11 rounded-2xl bg-[var(--accent-soft)] text-[var(--accent)] flex items-center justify-center">
            <Sparkles className="w-5 h-5" />
          </div>
          <div className="space-y-1 max-w-md">
            <h3 className="text-[14.5px] font-semibold">还没有收到任何设备的用量上报</h3>
            <p className="text-[12.5px] text-[var(--muted)]">
              在成员的 macOS Antigravity Usage Bar 或 Linux <code>agy-usage</code> 中填入本面板推送地址与密钥，几秒钟后排行榜就会亮起来。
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
          {members.map((member, index) => {
            const total = member.usage.total_tokens;
            const inpPct = total > 0 ? (member.usage.input_tokens / total) * 100 : 0;
            const outPct = total > 0 ? (member.usage.output_tokens / total) * 100 : 0;
            const cachePct = total > 0 ? (member.usage.cache_read_tokens / total) * 100 : 0;
            const topModel = member.top_models[0];
            const colorCss = memberColorVar(member.color);

            return (
              <button
                key={member.id}
                type="button"
                onClick={() => onSelectMember(member.id)}
                className="w-full text-left px-5 py-3.5 hover:bg-[var(--hover)] transition-colors cursor-pointer group"
              >
                <div className="flex flex-col md:flex-row md:items-center gap-3 md:gap-4">
                  {/* Rank + Avatar + Identity */}
                  <div className="flex items-center gap-3 min-w-0 md:w-[250px] shrink-0">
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
                        {memberInitial(member.name)}
                      </div>
                      <span
                        className={`absolute -bottom-0.5 -right-0.5 w-3 h-3 rounded-full border-2 border-[var(--card)] ${
                          member.is_online ? 'bg-[var(--green)]' : 'bg-[var(--faint)]/60'
                        }`}
                        title={
                          member.is_online
                            ? `${member.online_device_count}/${member.device_count} 台设备在线`
                            : `离线 · 最近上报 ${relativeTime(member.last_seen_at, nowMs)}`
                        }
                      />
                    </div>

                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5 flex-wrap">
                        <span className="text-[13.5px] font-semibold text-[var(--fg)] truncate">
                          {member.name}
                        </span>
                        <QuotaPill label="日" quota={member.daily_quota} />
                        <QuotaPill label="月" quota={member.monthly_quota} />
                      </div>
                      <div className="flex items-center gap-1.5 text-[11.5px] text-[var(--muted)] truncate">
                        {member.email ? (
                          <span className="truncate">{member.email}</span>
                        ) : (
                          <span className="text-[var(--faint)]">未绑定邮箱</span>
                        )}
                        <span className="text-[var(--faint)]">·</span>
                        <span className="tabular-nums shrink-0">
                          {member.online_device_count}/{member.device_count} 在线
                        </span>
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
                          占比 {formatPercent(member.share)}
                        </span>
                      </div>
                      <div className="flex items-center gap-2 text-[11.5px] text-[var(--muted)] shrink-0">
                        <span>缓存 {formatPercent(member.usage.cache_share)}</span>
                        <span className="hidden sm:inline text-[var(--faint)]">·</span>
                        <span className="hidden sm:inline">
                          {formatExact(member.usage.responses)} 调用 / {formatExact(member.usage.tool_calls)} 工具
                        </span>
                      </div>
                    </div>

                    {/* Member Group Share Bar */}
                    <div className="h-2 w-full rounded-full bg-[var(--segment-track)] overflow-hidden">
                      <div
                        className="h-full rounded-full transition-all duration-300"
                        style={{
                          width: `${Math.max(member.share * 100, total > 0 ? 1.2 : 0)}%`,
                          backgroundColor: colorCss,
                        }}
                      />
                    </div>

                    {/* Mini Input/Output/Cache strip + Top Model */}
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
                          入 {formatTokens(member.usage.input_tokens, compact)} · 出{' '}
                          {formatTokens(member.usage.output_tokens, compact)}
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
                    {showCost ? (
                      <div className="text-left md:text-right tabular-nums">
                        <div className="text-[14px] font-semibold text-[var(--fg)]">
                          {formatCurrency(member.estimated_cost, costCurrency)}
                        </div>
                        <div className="text-[11px] text-[var(--faint)]">
                          AA {formatPercent(member.cost_share)}
                        </div>
                      </div>
                    ) : (
                      <div className="text-left md:text-right text-[11.5px] text-[var(--faint)] tabular-nums">
                        {relativeTime(member.last_seen_at, nowMs)}
                      </div>
                    )}
                    <ChevronRight className="w-4 h-4 text-[var(--faint)] group-hover:text-[var(--fg)] group-hover:translate-x-0.5 transition-all shrink-0" />
                  </div>
                </div>
              </button>
            );
          })}
        </div>
      )}
    </section>
  );
}
